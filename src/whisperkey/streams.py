"""Coordinate device discovery with recording, voice commands and playback."""

import threading


class Streams:
    def __init__(self):
        self.lock = threading.RLock()
        self._open = set()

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
            try:
                stream.stop()
            finally:
                stream.close()
                self._open.discard(stream)

    def record(self, backend, resolve, name, **options):
        # PortAudio caches the device list. Never invalidate another stream,
        # even one that is paused or still starting.
        with self.lock:
            device = resolve(name)
            if device is not None or not name:
                try:
                    return self.start(backend.InputStream, device=device, **options), False
                except backend.PortAudioError:
                    if self._open:
                        raise
            if not self._open:
                backend._terminate()
                backend._initialize()
                device = resolve(name)
            stream = self.start(backend.InputStream, device=device, **options)
            return stream, bool(name and device is None)


streams = Streams()
