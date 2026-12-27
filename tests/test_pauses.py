import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

# Only the audio layers need numpy, so a set-up without it can still run the rest.
np = pytest.importorskip("numpy")

from whisperkey.pauses import PauseCutter  # noqa: E402

SR = 16000


def _tone(seconds: float, amp: float = 0.1, freq: float = 220.0):
    n = round(seconds * SR)
    t = np.arange(n, dtype=np.float64) / SR
    return (amp * np.sin(2.0 * np.pi * freq * t)).astype(np.float32)


def _noise(seconds: float, amp: float, seed: int):
    rng = np.random.default_rng(seed)
    return rng.normal(0.0, amp, round(seconds * SR)).astype(np.float32)


def _silence(seconds: float):
    return np.zeros(round(seconds * SR), dtype=np.float32)


def _cut(audio, block_size: int, *, column: bool = False, **kwargs):
    cutter = PauseCutter(samplerate=SR, **kwargs)
    parts = []
    for start in range(0, len(audio), block_size):
        block = audio[start : start + block_size]
        if column:
            block = block[:, None]
        parts.extend(cutter.feed(block))
    tail = cutter.finish()
    if tail is not None:
        parts.append(tail)
    return parts


def test_short_recording_is_one_part():
    audio = np.concatenate([_tone(5.0), _silence(1.0), _tone(5.0)])
    parts = _cut(audio, 480)
    assert len(parts) == 1
    assert parts[0].dtype == np.float32
    assert np.array_equal(parts[0], audio)


def test_cuts_in_middle_of_first_long_enough_pause_after_min_part():
    audio = np.concatenate([_tone(21.0), _silence(0.6), _tone(5.0)])
    parts = _cut(audio, 480)
    assert len(parts) == 2
    assert len(parts[0]) == round(21.3 * SR)
    assert np.array_equal(np.concatenate(parts), audio)


def test_ignores_pause_before_min_part_and_cuts_at_next_real_pause():
    audio = np.concatenate([_tone(10.0), _silence(1.0), _tone(11.0), _silence(0.8), _tone(5.0)])
    parts = _cut(audio, 480)
    assert len(parts) == 2
    assert round(22.0 * SR) < len(parts[0]) < round(22.8 * SR)
    assert len(parts[0]) == 357120
    assert np.array_equal(np.concatenate(parts), audio)


def test_pause_shorter_than_min_pause_is_not_a_cut():
    audio = np.concatenate([_tone(21.0), _silence(0.5), _tone(5.0)])
    parts = _cut(audio, 480)
    assert len(parts) == 1
    assert np.array_equal(parts[0], audio)


def test_no_pause_gives_one_part():
    audio = _tone(45.0)
    parts = _cut(audio, 480)
    assert len(parts) == 1
    assert np.array_equal(parts[0], audio)


def test_steady_noise_louder_than_limit_gives_one_part():
    steady = _noise(45.0, amp=0.05, seed=1)
    parts = _cut(steady, 480)
    assert len(parts) == 1
    assert np.array_equal(parts[0], steady)

    loud_room = np.concatenate([_tone(21.0, amp=0.3), _noise(1.0, amp=0.02, seed=2), _tone(5.0, amp=0.3)])
    parts = _cut(loud_room, 480)
    assert len(parts) == 1
    assert np.array_equal(parts[0], loud_room)


def test_quiet_voice_cuts_at_pause_and_stays_whole_without_one():
    audio = np.concatenate([_tone(21.0, amp=0.005), _noise(0.8, amp=0.0002, seed=3), _tone(5.0, amp=0.005)])
    parts = _cut(audio, 480)
    assert len(parts) == 2
    assert len(parts[0]) == round(21.3 * SR)
    assert np.array_equal(np.concatenate(parts), audio)

    continuous = _tone(45.0, amp=0.005)
    assert len(_cut(continuous, 480)) == 1


def test_silence_only_gives_one_part():
    zeros = _silence(65.0)
    parts = _cut(zeros, 480)
    assert len(parts) == 1
    assert np.array_equal(parts[0], zeros)

    faint = np.concatenate([_noise(21.0, amp=0.0002, seed=4), _silence(1.0), _noise(25.0, amp=0.0002, seed=5)])
    parts = _cut(faint, 480)
    assert len(parts) == 1
    assert np.array_equal(parts[0], faint)


def test_several_cuts_in_one_long_recording():
    audio = np.concatenate([
        _tone(21.0), _silence(0.9),
        _tone(22.0), _silence(0.9),
        _tone(23.0), _silence(0.9),
        _tone(5.0),
    ])
    parts = _cut(audio, 480)
    assert len(parts) == 4
    assert all(len(part) >= 20 * SR for part in parts[:-1])
    cut1 = len(parts[0])
    cut2 = cut1 + len(parts[1])
    cut3 = cut2 + len(parts[2])
    assert round(21.0 * SR) < cut1 < round(21.9 * SR)
    assert round(43.9 * SR) < cut2 < round(44.8 * SR)
    assert round(67.8 * SR) < cut3 < round(68.7 * SR)
    assert np.array_equal(np.concatenate(parts), audio)


def test_pause_spanning_min_part_cuts_once_midpoint_reaches_min_part():
    audio = np.concatenate([_tone(19.6), _silence(1.0), _tone(5.0)])
    parts = _cut(audio, 480)
    assert len(parts) == 2
    assert len(parts[0]) >= 20 * SR
    assert len(parts[0]) < round(20.6 * SR)
    assert np.array_equal(np.concatenate(parts), audio)

    too_early = np.concatenate([_tone(19.4), _silence(0.8), _tone(5.0)])
    assert len(_cut(too_early, 480)) == 1


def test_equal_parts_and_exact_reassembly_across_block_sizes():
    audio = np.concatenate([
        _noise(2.14, amp=0.08, seed=1),
        _silence(0.77),
        _noise(2.41, amp=0.08, seed=2),
        _silence(0.83),
        _noise(1.27, amp=0.08, seed=3),
    ])
    reference = _cut(audio, len(audio), min_part=2.0)
    assert len(reference) == 3
    assert np.array_equal(np.concatenate(reference), audio)

    for block_size in (1, 480, 1600, 4000, len(audio)):
        parts = _cut(audio, block_size, min_part=2.0)
        assert len(parts) == len(reference)
        for got, expected in zip(parts, reference, strict=True):
            assert np.array_equal(got, expected)

    column_parts = _cut(audio, 480, column=True, min_part=2.0)
    assert len(column_parts) == len(reference)
    for got, expected in zip(column_parts, reference, strict=True):
        assert np.array_equal(got, expected)


def test_finish_resets_for_next_recording():
    cutter = PauseCutter(samplerate=SR)
    assert cutter.finish() is None
    assert cutter.feed(np.zeros(0, dtype=np.float32)) == []
    assert cutter.feed(np.zeros((0, 1), dtype=np.float32)) == []
    assert cutter.finish() is None

    first = np.concatenate([_tone(21.0, amp=0.3), _silence(0.8), _tone(2.0, amp=0.3), _tone(0.1)[:123]])
    parts1 = cutter.feed(first)
    tail1 = cutter.finish()
    assert tail1 is not None
    assert np.array_equal(np.concatenate([*parts1, tail1]), first)
    assert cutter.finish() is None

    short_second = np.concatenate([_tone(5.0, amp=0.005), _silence(0.8), _tone(5.0, amp=0.005)])
    assert cutter.feed(short_second) == []
    tail2 = cutter.finish()
    assert tail2 is not None
    assert np.array_equal(tail2, short_second)

    quiet_second = np.concatenate([_tone(21.0, amp=0.005), _silence(0.6), _tone(2.0, amp=0.005)])
    expected = _cut(quiet_second, 480)
    parts3 = cutter.feed(quiet_second)
    tail3 = cutter.finish()
    assert tail3 is not None
    got = [*parts3, tail3]
    assert len(got) == 2
    for part, ref in zip(got, expected, strict=True):
        assert np.array_equal(part, ref)
