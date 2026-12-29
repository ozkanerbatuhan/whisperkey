"""Audio-independent signal checks and RMS noise floor estimation."""

import math
from collections import deque

EMA_ALPHA = 0.005
QUIET_RATIO = 2.0
STEADY_FRAMES = 300             # ~3 s at 100 frames/s before adapting upward
SMOOTHING_FRAMES = 30           # 300 ms RMS window for judging steady elevated input
MAX_VARIATION_RATIO = 1.5       # max/min bound for steady smoothed room noise
MAX_WINDOW_CV = 0.45            # std/mean bound within 30-frame window to reject dynamic speech


class NoiseEstimator:
    """Estimate room RMS noise without pinning in a steadily louder room.

    Normal quiet frames (``rms < noise * 2``) keep the existing exponential
    moving average. Sustained elevated frames are evaluated through a 30-frame
    RMS window (``sqrt(mean(rms**2))``) and only raise the estimate after
    about 3 seconds of steady RMS with bounded variation, adopting the smoothed
    window's lower bound and resetting on quiet or dynamic frames.
    """

    def __init__(self) -> None:
        self.noise = 100.0
        self._elevated_frames = 0
        self._elevated_min = 0.0
        self._elevated_max = 0.0
        self._rms_window: deque[float] = deque(maxlen=SMOOTHING_FRAMES)

    def _reset_elevated(self) -> None:
        self._elevated_frames = 0
        self._elevated_min = 0.0
        self._elevated_max = 0.0
        self._rms_window.clear()

    def update(self, rms: float) -> float:
        """Feed one 10 ms frame RMS and return the updated noise estimate."""
        if rms < self.noise * QUIET_RATIO:
            self.noise = (1.0 - EMA_ALPHA) * self.noise + EMA_ALPHA * rms
            self._reset_elevated()
            return self.noise

        self._rms_window.append(rms)
        self._elevated_frames += 1
        if len(self._rms_window) < SMOOTHING_FRAMES:
            return self.noise

        mean_rms = sum(self._rms_window) / SMOOTHING_FRAMES
        mean_sq = sum(value * value for value in self._rms_window) / SMOOTHING_FRAMES
        if mean_sq > mean_rms * mean_rms * (1.0 + MAX_WINDOW_CV * MAX_WINDOW_CV):
            self._reset_elevated()
            return self.noise

        smoothed = math.sqrt(mean_sq)
        if self._elevated_frames == SMOOTHING_FRAMES:
            self._elevated_min = smoothed
            self._elevated_max = smoothed
        else:
            low = min(self._elevated_min, smoothed)
            high = max(self._elevated_max, smoothed)
            if high > low * MAX_VARIATION_RATIO:
                self._reset_elevated()
                return self.noise
            self._elevated_min = low
            self._elevated_max = high

        if self._elevated_frames >= STEADY_FRAMES:
            self.noise = self._elevated_min
            self._reset_elevated()
        return self.noise


def has_signal(samples) -> bool:
    """True if samples vary at all.

    A muted microphone often delivers exact zeros, and some drivers send a
    tiny constant value instead. Either way nothing varies. A quiet room
    still varies, however small the samples are, so variation -- not a
    loudness threshold -- is what separates "muted" from "quiet".
    """
    iterator = iter(samples)
    try:
        first = next(iterator)
    except StopIteration:
        return False
    return any(sample != first for sample in iterator)
