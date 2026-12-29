"""Coordinate device discovery with recording, voice commands and playback."""

import threading
import time

_MISSING_REFRESH_COOLDOWN_S = 30.0


class Streams:
    def __init__(self):
        self.lock = threading.RLock()
        self._open = set()
        self._pausable = None           # live listener stream entry, at most one
        self._refreshed_missing = None
        self._refresh_after = 0.0

    def start(self, factory, **options):
        with self.lock:
            stream = factory(**options)
            self._open.add(stream)
            try:
                stream.start()
            except Exception:
                self.close(stream)
                raise
            return stream

    def close(self, stream):
        with self.lock:
            if stream not in self._open:
                return              # closing a PortAudio stream twice is not safe
            try:
                stream.stop()
            finally:
                stream.close()
                self._open.discard(stream)
                if self._pausable is not None and self._pausable["stream"] is stream:
                    self._pausable["stream"] = None

    def start_pausable(self, owner, factory, *, is_running=None,
                       on_reopen_error=None, **options):
        """Open a single live pausable stream (the always-on voice listener)."""
        with self.lock:
            if is_running is not None and not is_running():
                return None
            if self._pausable is not None:
                self._close_pausable_locked()
            self._refreshed_missing = None
            stream = self.start(factory, **options)
            if is_running is not None and not is_running():
                try:
                    self.close(stream)
                except Exception:
                    pass
                return None
            self._pausable = {
                "owner": owner,
                "stream": stream,
                "factory": factory,
                "options": options,
                "is_running": is_running,
                "on_reopen_error": on_reopen_error,
            }
            return stream

    def close_pausable(self, owner):
        """Close the pausable stream if `owner` is still its owner."""
        with self.lock:
            if self._pausable is not None and self._pausable["owner"] is owner:
                self._close_pausable_locked()
                self._refreshed_missing = None

    def _close_pausable_locked(self):
        entry = self._pausable
        if entry is None:
            return
        self._pausable = None
        stream = entry["stream"]
        entry["stream"] = None
        if stream is not None:
            try:
                self.close(stream)
            except Exception:
                pass

    def _close_inactive_locked(self):
        entry = self._pausable
        if entry is not None:
            is_running = entry["is_running"]
            if is_running is not None and not is_running():
                self._close_pausable_locked()
                self._refreshed_missing = None
        pausable_stream = self._pausable["stream"] if self._pausable is not None else None
        # Read aloud leaves its stream open when the text ends by itself.
        for stream in [s for s in self._open if s is not pausable_stream and not s.active]:
            self.close(stream)

    def _only_pausable_open_locked(self) -> bool:
        entry = self._pausable
        if entry is None:
            return False
        stream = entry["stream"]
        return stream is not None and self._open == {stream}

    def _refresh_with_pausable_locked(self, backend, key: str, reopen_errors: list):
        entry = self._pausable
        if entry is None:
            return
        try:
            # A failed close leaves the stream registered and forbids refreshing PortAudio.
            if (stream := entry["stream"]) is not None:
                self.close(stream)
            is_running = entry["is_running"]
            if is_running is None or is_running():
                self._refreshed_missing = key
                self._refresh_after = time.monotonic() + _MISSING_REFRESH_COOLDOWN_S
            backend._terminate()
            backend._initialize()
        finally:
            if entry["stream"] is None:
                reopen_error = self._reopen_pausable_locked(entry)
                if reopen_error is not None:
                    reopen_errors.append(reopen_error)

    def _reopen_pausable_locked(self, entry):
        if self._pausable is not entry:
            return None
        is_running = entry["is_running"]
        if is_running is not None and not is_running():
            self._pausable = None
            self._refreshed_missing = None
            return None
        try:
            stream = self.start(entry["factory"], **entry["options"])
        except Exception as exc:
            self._pausable = None
            self._refreshed_missing = None
            on_error = entry["on_reopen_error"]
            return (on_error, exc) if on_error is not None else None
        if is_running is not None and not is_running():
            self._pausable = None
            self._refreshed_missing = None
            try:
                self.close(stream)
            except Exception:
                pass
            return None
        entry["stream"] = stream
        return None

    def record(self, backend, resolve, name, *, allow_refresh: bool = True, **options):
        # PortAudio caches the device list. Never invalidate another stream,
        # even one that is paused or still starting.
        reopen_errors = []
        try:
            with self.lock:
                key = name.lower() if name else None
                # Retrying on every recording would interrupt the listener each time.
                if self._refreshed_missing != key or time.monotonic() >= self._refresh_after:
                    self._refreshed_missing = None

                device = resolve(name)
                if device is not None or not name:
                    try:
                        stream = self.start(backend.InputStream, device=device, **options)
                    except backend.PortAudioError:
                        if not allow_refresh:
                            raise
                        self._close_inactive_locked()
                        if not name:
                            if self._open:
                                raise
                        elif self._open and not (
                            self._only_pausable_open_locked() and self._refreshed_missing != key
                        ):
                            raise
                    else:
                        if name:
                            self._refreshed_missing = None
                        return stream, False

                if allow_refresh:
                    self._close_inactive_locked()
                    if not self._open:
                        self._refreshed_missing = None
                        backend._terminate()
                        backend._initialize()
                        device = resolve(name)
                    elif (
                        name
                        and self._only_pausable_open_locked()
                        and self._refreshed_missing != key
                    ):
                        self._refresh_with_pausable_locked(backend, key, reopen_errors)
                        device = resolve(name)

                stream = self.start(backend.InputStream, device=device, **options)
                if name and device is not None:
                    self._refreshed_missing = None
                return stream, bool(name and device is None)
        finally:
            for on_error, exc in reopen_errors:
                on_error(exc)


streams = Streams()
