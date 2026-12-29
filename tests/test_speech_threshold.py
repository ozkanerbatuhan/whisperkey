import math
import random
import sys
from pathlib import Path
from statistics import fmean

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from whisperkey.speech_threshold import NoiseEstimator, has_signal  # noqa: E402


def test_quiet_room_keeps_existing_ema():
    estimator = NoiseEstimator()
    expected = 100.0
    pattern = [45.0, 52.0, 60.0, 48.0, 55.0]

    for i in range(500):
        rms = pattern[i % len(pattern)]
        expected = 0.995 * expected + 0.005 * rms
        assert estimator.update(rms) == pytest.approx(expected)

    assert estimator.noise == pytest.approx(expected)


def test_steady_loud_startup_adapts_after_three_seconds_to_lower_bound():
    estimator = NoiseEstimator()
    pattern = [320.0, 340.0, 360.0, 380.0, 350.0]

    for i in range(299):
        assert estimator.update(pattern[i % len(pattern)]) == pytest.approx(100.0)

    assert estimator.update(pattern[299 % len(pattern)]) == pytest.approx(
        math.sqrt(fmean(rms * rms for rms in pattern))
    )

    # Normal EMA resumes once the noise estimate catches up to the room.
    for i in range(200):
        estimator.update(pattern[i % len(pattern)])
    assert 320.0 < estimator.noise < 380.0
    assert max(pattern) < 3.0 * estimator.noise


def test_later_noise_step_adapts_after_three_seconds():
    estimator = NoiseEstimator()
    for _ in range(1000):
        estimator.update(40.0)
    quiet_floor = estimator.noise
    assert quiet_floor < 45.0

    step_pattern = [220.0, 235.0, 250.0, 240.0, 230.0]
    for i in range(299):
        assert estimator.update(step_pattern[i % len(step_pattern)]) == pytest.approx(quiet_floor)

    assert estimator.update(step_pattern[299 % len(step_pattern)]) == pytest.approx(
        math.sqrt(fmean(rms * rms for rms in step_pattern))
    )

    for i in range(100):
        estimator.update(step_pattern[i % len(step_pattern)])
    assert 220.0 < estimator.noise < 250.0


def test_speech_with_quiet_pauses_never_treated_as_noise():
    estimator = NoiseEstimator()
    expected_quiet_only = 100.0

    # Repeated 2 s speech bursts separated by 0.5 s quiet pauses.
    for _ in range(10):
        for _ in range(200):
            estimator.update(700.0)
        for _ in range(50):
            estimator.update(60.0)
            expected_quiet_only = 0.995 * expected_quiet_only + 0.005 * 60.0

    assert estimator.noise == pytest.approx(expected_quiet_only)
    assert estimator.noise < 100.0

    # Continuous dynamic speech without quiet pauses also resets and never raises noise.
    before_dynamic = estimator.noise
    dynamic_pattern = [260.0, 850.0, 400.0, 1100.0, 300.0, 950.0]
    for i in range(600):
        estimator.update(dynamic_pattern[i % len(dynamic_pattern)])

    assert estimator.noise == pytest.approx(before_dynamic)


@pytest.fixture(scope="module")
def pink_noise_frames():
    # Sum octave bands refreshed at different rates (Voss–McCartney).
    rng = random.Random(223)
    bands = [rng.gauss(0.0, 1.0) for _ in range(10)]
    total = sum(bands)
    index = 0
    powers = []
    for _ in range(6000):
        power = 0.0
        for _ in range(160):
            index += 1
            band = (index & -index).bit_length() - 1
            if band < len(bands):
                previous = bands[band]
                bands[band] = rng.gauss(0.0, 1.0)
                total += bands[band] - previous
            sample = total + rng.gauss(0.0, 1.0)
            power += sample * sample
        powers.append(power / 160)
    mean_power = fmean(powers)
    return [math.sqrt(power / mean_power) for power in powers]


@pytest.mark.parametrize("room_rms", [320.0, 450.0, 800.0])
def test_pink_noise_adapts_despite_frame_level_variation(pink_noise_frames, room_rms):
    frames = [rms * room_rms for rms in pink_noise_frames]
    assert max(frames[:300]) / min(frames[:300]) > 1.5

    estimator = NoiseEstimator()
    speech = [rms > 3 * estimator.update(rms) for rms in frames]

    assert estimator.noise == pytest.approx(room_rms, rel=0.08)
    assert not any(speech[-1000:])


def test_short_quiet_pause_restarts_the_steady_window():
    estimator = NoiseEstimator()
    for _ in range(299):
        estimator.update(700.0)
    estimator.update(60.0)
    quiet_floor = estimator.noise
    for _ in range(299):
        assert estimator.update(350.0) == pytest.approx(quiet_floor)
    assert estimator.update(350.0) == pytest.approx(350.0)


@pytest.mark.parametrize(
    ("samples", "expected"),
    [
        ([0.0] * 16000, False),                 # exact zeros: muted
        ([0.0001] * 16000, False),              # constant driver value: muted
        ([], False),
        ([1e-6, -1e-6] * 8000, True),           # very quiet noise still varies
        ([0.0] * 8000 + [0.01, -0.02], True),   # zeros, then speech
    ],
)
def test_has_signal_uses_variation_not_loudness(samples, expected):
    assert has_signal(samples) is expected
