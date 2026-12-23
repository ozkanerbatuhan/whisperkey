"""Audio-independent RMS noise floor estimator for speech detection."""

EMA_ALPHA = 0.005
QUIET_RATIO = 2.0
STEADY_FRAMES = 300             # ~3 s at 100 frames/s before adapting upward
MAX_VARIATION_RATIO = 1.5       # max/min bound for steady room noise


class NoiseEstimator:
    """Estimate room RMS noise without pinning in a steadily louder room.

    Normal quiet frames (``rms < noise * 2``) keep the existing exponential
    moving average. Sustained elevated frames only raise the estimate after
    about 3 seconds of steady RMS with bounded variation, adopting the window's
    lower bound and resetting on quiet or dynamic frames.
    """

    def __init__(self) -> None:
        self.noise = 100.0
        self._elevated_frames = 0
        self._elevated_min = 0.0
        self._elevated_max = 0.0

    def _reset_elevated(self) -> None:
        self._elevated_frames = 0
        self._elevated_min = 0.0
        self._elevated_max = 0.0

    def update(self, rms: float) -> float:
        """Feed one 10 ms frame RMS and return the updated noise estimate."""
        if rms < self.noise * QUIET_RATIO:
            self.noise = (1.0 - EMA_ALPHA) * self.noise + EMA_ALPHA * rms
            self._reset_elevated()
            return self.noise

        if self._elevated_frames == 0:
            self._elevated_frames = 1
            self._elevated_min = rms
            self._elevated_max = rms
        else:
            low = min(self._elevated_min, rms)
            high = max(self._elevated_max, rms)
            if high > low * MAX_VARIATION_RATIO:
                self._reset_elevated()
                return self.noise
            self._elevated_min = low
            self._elevated_max = high
            self._elevated_frames += 1

        if self._elevated_frames >= STEADY_FRAMES:
            self.noise = self._elevated_min
            self._reset_elevated()
        return self.noise
