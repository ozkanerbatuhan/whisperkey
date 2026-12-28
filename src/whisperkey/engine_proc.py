"""Runs the engine in a separate process.

Why: measured, `Engine.unload()` gives the VRAM back but not the RAM - the
process stays at ~670 MB (the allocator does not return its arena to the OS).
The only reliable way to actually give the memory back is to end the process.

The split: the parent holds the interface and the hotkeys (61 MB, always on);
the engine is born when you speak and dies when it goes idle. The process is
fired the moment recording starts, so model loading overlaps with speech.
"""

from __future__ import annotations

import multiprocessing as mp
import threading
import time
from dataclasses import asdict

from .config import Config
from .engine import Result
from .model_download import DownloadError


def _worker(conn, cfg_dict: dict) -> None:
    """Child process: load the model, wait for work. Exits when the pipe closes."""
    from .engine import Engine

    cfg = Config()
    for key, value in cfg_dict.items():
        if not key.startswith("_"):
            setattr(cfg, key, value)
    cfg.idle_unload_sec = 0  # unloading is handled by killing the process

    try:
        engine = Engine(cfg, on_state=lambda kind, text: conn.send(("state", kind, text)),
                        on_fallback=lambda warning: conn.send(("fallback", warning)))
        engine.load()
        conn.send(("ready", engine.backend))
    except DownloadError as exc:
        conn.send(("download_error", str(exc), str(exc.__cause__)))
        return
    except Exception as exc:
        conn.send(("fail", f"{exc}"))
        return

    while True:
        try:
            message = conn.recv()
        except (EOFError, OSError):
            return
        if message[0] == "quit":
            return
        if message[0] != "job":
            continue
        _, audio, language, task, initial_prompt = message
        backend = engine.backend
        try:
            result = engine.transcribe(audio, language, task=task, initial_prompt=initial_prompt)
            reply = ("ok", result.text, result.language, result.audio_sec, result.elapsed,
                     result.segments)
        except Exception as exc:
            reply = ("fail", f"{exc}")
        if engine.backend != backend:
            conn.send(("backend", engine.backend))
        conn.send(reply)


def _join_worker(proc) -> None:
    proc.join(timeout=2.0)
    if proc.is_alive():
        proc.terminate()
        proc.join(timeout=2.0)


class EngineProxy:
    """Manages the child process: starts it on demand, ends it when idle."""

    def __init__(self, cfg: Config, on_state=None, is_recording=None):
        self.cfg = cfg
        self.on_state = on_state or (lambda *a: None)
        # True while a recording is really receiving audio. A long recording is
        # use, so the idle timer must not unload the engine under the speaker.
        self.is_recording = is_recording or (lambda: False)
        self._proc: mp.Process | None = None
        self._conn = None
        self._backend = "idle"
        self._cpu_fallback = False
        self._lock = threading.RLock()
        self._last_use = 0.0
        self._stop = threading.Event()
        # Bumped when quit or unload abandons a child that is still loading.
        # start() compares it so a cancelled load does not become an error or
        # a CPU fallback.
        self._generation = 0
        self._starting = None
        threading.Thread(target=self._idle_watch, daemon=True).start()

    # -- state

    @property
    def loaded(self) -> bool:
        return self._proc is not None and self._proc.is_alive()

    @property
    def backend(self) -> str:
        return self._backend if self.loaded else "idle"

    # -- lifecycle

    def start(self) -> None:
        """Start the process and wait for the model. No-op if it is already up."""
        with self._lock:
            if self._stop.is_set():
                return
            if self.loaded:
                self._last_use = time.time()
                return
            generation = self._generation
            fallback_before = self._cpu_fallback
            self._teardown()
            parent, child = mp.Pipe()
            cfg_dict = asdict(self.cfg)
            if self._cpu_fallback:
                cfg_dict.update(device="cpu", compute_type="int8")
            proc = mp.Process(
                target=_worker, args=(child, cfg_dict),
                name="whisperkey-engine", daemon=True,
            )
            proc.start()
            child.close()
            # Published before the wait so quit can end this child without
            # taking the lock start() holds until the model answers.
            self._starting = proc
            if self._abandoned(generation):
                # Quit or unload landed after the child started but before it
                # was published, so _abandon_start() could not see it to end it.
                self._finish_starting(proc)
                parent.close()
                if proc.is_alive():
                    proc.terminate()
                _join_worker(proc)
                self._cpu_fallback = fallback_before
                return
            try:
                reply = self._receive(parent, starting_proc=proc)
            except (EOFError, OSError) as exc:
                self._finish_starting(proc)
                parent.close()
                _join_worker(proc)
                if self._abandoned(generation):
                    self._cpu_fallback = fallback_before
                    return
                raise RuntimeError(
                    f"the engine process died while loading the model (exit code {proc.exitcode})"
                ) from exc
            self._finish_starting(proc)
            if self._abandoned(generation):
                self._cpu_fallback = fallback_before
                parent.close()
                _join_worker(proc)
                return
            kind, payload = reply[:2]
            if kind != "ready":
                parent.close()
                proc.terminate()
                if kind == "download_error":
                    print(f"[error] {payload}: {reply[2]}")
                    raise DownloadError(payload)
                raise RuntimeError(payload)
            self._proc, self._conn, self._backend = proc, parent, payload
            self._last_use = time.time()
            # the child's own output never reaches the parent console; report the
            # backend here or a fallback to the CPU passes unnoticed
            print(f"[whisperkey] engine up: {payload} (pid {proc.pid})")

    def _receive(self, conn, *, starting_proc=None):
        while True:
            # On Windows the startup pipe can stay open even after the child exits.
            while starting_proc is not None and not conn.poll(0.1):
                if not starting_proc.is_alive():
                    # The child may have sent an error just before it exited.
                    if not conn.poll():
                        raise EOFError("engine exited before sending a reply")
                    break
            reply = conn.recv()
            if reply[0] == "state":
                _, kind, message = reply
                print(f"[whisperkey] {message}", flush=True)
                self.on_state(kind, message)
                continue
            if reply[0] == "backend":
                self._backend = reply[1]
                continue
            if reply[0] != "fallback":
                return reply
            # Keep the fallback across idle process restarts.
            self._cpu_fallback = True
            self._backend = "cpu/int8"
            print(reply[1])

    def start_async(self) -> None:
        """Called when recording starts, so loading overlaps with speech."""
        if self.loaded:
            self._last_use = time.time()
            return
        threading.Thread(target=self._start_quiet, daemon=True).start()

    def _start_quiet(self) -> None:
        try:
            self.start()
        except DownloadError as exc:
            self.on_state("download_error", str(exc))
        except Exception as exc:
            print(f"[warning] could not start the engine: {exc}")

    def _teardown(self) -> None:
        if self._conn is not None:
            try:
                self._conn.send(("quit",))
            except Exception:
                pass
            try:
                self._conn.close()
            except Exception:
                pass
            self._conn = None
        if self._proc is not None:
            _join_worker(self._proc)
            self._proc = None
        self._backend = "idle"

    def _abandoned(self, generation: int) -> bool:
        return generation != self._generation or self._stop.is_set()

    def _finish_starting(self, proc) -> None:
        if self._starting is proc:
            self._starting = None

    def _abandon_start(self) -> None:
        # start() holds _lock until the child answers. Waiting for that lock
        # would wait out the download, which is what quit has to avoid.
        self._generation += 1
        proc = self._starting
        if proc is not None and proc.is_alive():
            proc.terminate()

    def unload(self) -> None:
        self._abandon_start()
        with self._lock:
            if self._proc is None:
                return
            self._teardown()
        print("[whisperkey] engine process closed (memory returned)")

    def _idle_watch(self) -> None:
        while not self._stop.wait(5.0):
            self._check_idle()

    def _check_idle(self, now: float | None = None) -> None:
        if self.cfg.keep_warm or self.cfg.idle_unload_sec <= 0:
            return
        now = time.time() if now is None else now
        with self._lock:
            if not self.loaded:
                return
            # While audio is arriving, the engine is in use: refresh the timer.
            # When the recording is cancelled or the microphone goes quiet,
            # is_recording() turns false and the normal idle limit applies.
            if self.is_recording():
                self._last_use = now
            idle = now - self._last_use > self.cfg.idle_unload_sec
        if idle:
            self.unload()

    def close(self) -> None:
        self._stop.set()
        self.unload()

    # -- work

    def transcribe(self, audio, language: str | None = None, *,
                   task: str = "transcribe", initial_prompt: str | None = None) -> Result:
        lang = language if language is not None else self.cfg.language
        audio_sec = len(audio) / self.cfg.samplerate
        with self._lock:
            while True:
                self.start()
                if self._conn is not None:
                    break
                # start() returns quietly when quit or unload abandoned the
                # load. Quitting ends the dictation; unloading only drops the
                # model, so load it again instead of losing the dictation.
                if self._stop.is_set():
                    raise RuntimeError(
                        "WhisperKey closed while the engine was loading the model"
                    )
            try:
                self._conn.send(("job", audio, lang, task, initial_prompt))
                reply = self._receive(self._conn)
            except (EOFError, OSError) as exc:
                self._teardown()
                raise RuntimeError(f"the engine process died: {exc}") from exc
            self._last_use = time.time()
        if reply[0] != "ok":
            raise RuntimeError(reply[1])
        _, text, detected, _, elapsed, segments = reply
        return Result(text=text, language=detected, audio_sec=audio_sec,
                      elapsed=elapsed, segments=segments)
