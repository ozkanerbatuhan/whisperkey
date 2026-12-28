"""Microphone recording and live level metering."""

from __future__ import annotations

import threading
import time

import numpy as np
import sounddevice as sd

from .streams import streams


class MicError(RuntimeError):
    pass


def list_devices() -> list[tuple[int, str, int]]:
    out = []
    with streams.lock:
        devices = sd.query_devices()
    for idx, dev in enumerate(devices):
        if dev["max_input_channels"] > 0:
            out.append((idx, dev["name"], dev["max_input_channels"]))
    return out


def resolve_device(name: str):
    """Find the input device matching a name. Empty = system default."""
    if not name:
        return None
    target = name.lower()
    devices = list_devices()
    # Prefer an exact name so a shorter device is not shadowed by an earlier
    # device whose name contains it (e.g. "Headset Microphone (USB)").
    for idx, dev_name, _ in devices:
        if dev_name.lower() == target:
            return idx
    for idx, dev_name, _ in devices:
        if target in dev_name.lower():
            return idx
    return None


class Recorder:
    """Collects audio block by block. `level` feeds the overlay meter."""

    def __init__(self, samplerate: int = 16000, device: str = ""):
        self.samplerate = samplerate
        self.device = device
        self.using_default = False
        self._stream = None
        self._frames: list[np.ndarray] = []
        self._level = 0.0
        self._lock = threading.Lock()
        self._active = False
        self._last_block = 0.0
        self.started_at = 0.0

    @property
    def active(self) -> bool:
        return self._active

    @property
    def receiving(self) -> bool:
        """True while audio blocks keep arriving. A cancelled recording or a lost
        microphone stops the blocks, so this turns false within a second."""
        return self._active and time.monotonic() - self._last_block < 1.0

    @property
    def level(self) -> float:
        """Current level, roughly normalized to 0..1."""
        return self._level

    def _callback(self, indata, frames, time_info, status) -> None:
        # an xrun status is not worth aborting the recording over; the audio
        # is copied either way
        block = indata.copy()
        self._last_block = time.monotonic()
        with self._lock:
            self._frames.append(block)
        rms = float(np.sqrt(np.mean(np.square(block))))
        # log scale: speech typically lands in the 0.01-0.3 RMS range
        self._level = min(1.0, max(0.0, (np.log10(rms + 1e-6) + 2.6) / 2.0))

    def start(self, *, allow_refresh: bool = True) -> None:
        if self._active:
            return
        with self._lock:
            self._frames = []
        self._last_block = 0.0
        try:
            self._stream, self.using_default = streams.record(
                sd, resolve_device, self.device,
                allow_refresh=allow_refresh,
                samplerate=self.samplerate,
                channels=1,
                dtype="float32",
                callback=self._callback,
            )
            if self.using_default:
                print(f"[warning] microphone '{self.device}' not found; using the default")
            self.started_at = time.monotonic()
        except Exception as exc:
            self._stream = None
            raise MicError(str(exc)) from exc
        self._active = True

    def _close(self) -> None:
        self._active = False
        self._level = 0.0
        if self._stream is not None:
            try:
                streams.close(self._stream)
            finally:
                self._stream = None

    def stop(self) -> np.ndarray | None:
        """End the recording and return what was captured."""
        if not self._active:
            return None
        self._close()
        with self._lock:
            frames, self._frames = self._frames, []
        if not frames:
            return None
        return np.concatenate(frames, axis=0).flatten()

    def cancel(self) -> None:
        self._close()
        with self._lock:
            self._frames = []
