"""Cut a recording into parts at pauses, while it is still being made.

Meant for transcribing the finished parts of a long dictation while the user is
still speaking. Not connected to the app yet.
"""

from __future__ import annotations

from bisect import insort

import numpy as np

FRAME_SEC = 0.03
# A frame is quiet when it is far below the loud frames of the same part. The
# soft sounds inside a word stay above that.
QUIET_FRACTION = 0.15
# Never call anything louder than this quiet: in a noisy room it is better to
# keep one long part than to cut inside a word.
MAX_QUIET_RMS = 0.008
# Below this the part holds no speech, and there is nothing to cut.
MIN_SPEECH_RMS = 0.001


class PauseCutter:
    """Takes the recorder's blocks and hands back a part whenever one is ready.

    The parts put together are exactly the recording, and they do not depend on
    how it was split into blocks.
    """

    def __init__(self, samplerate: int = 16000, min_part: float = 20.0, min_pause: float = 0.6):
        self._frame = round(samplerate * FRAME_SEC)
        self._min_part = round(samplerate * min_part)
        self._pause_frames = -(-round(samplerate * min_pause) // self._frame)
        self._reset()

    def _reset(self) -> None:
        self._rest = np.empty(0, dtype=np.float32)
        self._start_part([])

    def _start_part(self, frames: list[np.ndarray]) -> None:
        self._frames = frames
        self._levels: list[float] = []  # sorted
        self._quiet = 0  # quiet frames in a row, up to now

    def feed(self, block: np.ndarray) -> list[np.ndarray]:
        """Add a mono float32 block, `(n,)` or `(n, 1)`. Returns the parts it completed."""
        audio = np.concatenate([self._rest, np.asarray(block, dtype=np.float32).reshape(-1)])
        whole = len(audio) - len(audio) % self._frame
        self._rest = audio[whole:]
        frames = audio[:whole].reshape(-1, self._frame)
        levels = np.sqrt(np.mean(np.square(frames, dtype=np.float64), axis=1))
        parts = []
        for frame, level in zip(frames, levels, strict=True):
            self._frames.append(frame)
            cut = self._cut_after(float(level))
            if cut:
                parts.append(np.concatenate(self._frames[:cut]))
                self._start_part(self._frames[cut:])
        return parts

    def finish(self) -> np.ndarray | None:
        """Return what is left, or None, and get ready for the next recording."""
        rest = np.concatenate([*self._frames, self._rest])
        self._reset()
        return rest if len(rest) else None

    def _cut_after(self, level: float) -> int:
        """How many frames to cut off now that a frame this loud was added. 0 = none."""
        insort(self._levels, level)
        # The 90th percentile, so that a click or a cough does not set the measure.
        loud = self._levels[-1 - len(self._levels) // 10]
        if loud < MIN_SPEECH_RMS or level > min(loud * QUIET_FRACTION, MAX_QUIET_RMS):
            self._quiet = 0
            return 0
        self._quiet += 1
        if self._quiet < self._pause_frames:
            return 0
        # In the middle, so neither side loses the start or the end of a word.
        cut = len(self._frames) - self._quiet // 2
        return cut if cut * self._frame >= self._min_part else 0
