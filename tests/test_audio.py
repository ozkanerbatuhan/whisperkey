import importlib
import importlib.util
import sys
import threading
from pathlib import Path
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))


@pytest.fixture
def audio(monkeypatch):
    # CI has no audio device or numpy: stand them in before loading audio.py.
    importlib.import_module("whisperkey")
    monkeypatch.setitem(sys.modules, "numpy", Mock())
    monkeypatch.setitem(sys.modules, "sounddevice", Mock())
    path = Path(__file__).resolve().parents[1] / "src/whisperkey/audio.py"
    spec = importlib.util.spec_from_file_location("whisperkey._test_audio", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


DEVICES = [
    (0, "Headset Microphone (USB)", 1),
    (2, "Microphone (USB)", 2),
    (5, "Microphone Array (Realtek(R) Audio)", 2),
]


def test_exact_match_wins_over_earlier_substring_match(audio, monkeypatch):
    list_devices = Mock(return_value=DEVICES)
    monkeypatch.setattr(audio, "list_devices", list_devices)

    assert audio.resolve_device("Microphone (USB)") == 2
    list_devices.assert_called_once_with()


@pytest.mark.parametrize("name", ["microphone (usb)", "MICROPHONE (USB)", "MiCrOpHoNe (uSb)"])
def test_exact_match_ignores_case(audio, monkeypatch, name):
    monkeypatch.setattr(audio, "list_devices", lambda: DEVICES)

    assert audio.resolve_device(name) == 2


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("usb", 0),
        ("USB", 0),
        ("Microphone Array (Realtek(R) Au", 5),
    ],
)
def test_partial_name_falls_back_to_contains(audio, monkeypatch, name, expected):
    monkeypatch.setattr(audio, "list_devices", lambda: DEVICES)

    assert audio.resolve_device(name) == expected


def test_no_match_returns_none(audio, monkeypatch):
    monkeypatch.setattr(audio, "list_devices", lambda: DEVICES)

    assert audio.resolve_device("Studio Condenser") is None


def test_empty_setting_returns_none_without_listing_devices(audio, monkeypatch):
    list_devices = Mock(return_value=DEVICES)
    monkeypatch.setattr(audio, "list_devices", list_devices)

    assert audio.resolve_device("") is None
    list_devices.assert_not_called()


def test_lost_stream_does_not_block_or_feed_the_next_recording(audio, monkeypatch):
    now = 100.0
    monkeypatch.setattr(audio, "time", Mock(monotonic=lambda: now))
    streams = Mock()
    monkeypatch.setattr(audio, "streams", streams)
    first, second = object(), object()
    streams.record.side_effect = [(first, False), (second, False)]
    audio.np.sqrt.return_value = 0.1
    audio.np.log10.return_value = -1.0
    closing, release = threading.Event(), threading.Event()
    close_threads = []

    def slow_close(stream):
        close_threads.append(threading.current_thread())
        closing.set()
        release.wait(2)
        raise OSError("device gone")

    streams.close.side_effect = slow_close
    recorder = audio.Recorder()
    recorder.start()
    callback = streams.record.call_args.kwargs["callback"]
    callback([1], 1, None, None)
    assert recorder.level > 0
    now += 1.0
    assert recorder.active and not recorder.receiving
    assert recorder.level == 0.0
    now += 0.5
    try:
        assert recorder.stop() is audio.np.concatenate.return_value.flatten.return_value
        assert closing.wait(2)
        assert close_threads[0] is not threading.current_thread()
        streams.close.assert_called_once_with(first)
        audio.np.concatenate.assert_called_once_with([[1]], axis=0)
        recorder.start()
        callback([2], 1, None, None)
        assert not recorder.receiving and recorder.level == 0
        streams.record.call_args.kwargs["callback"]([3], 1, None, None)
        assert recorder.receiving
    finally:
        release.set()
    close_threads[0].join(2)
    assert not close_threads[0].is_alive()
    streams.close.side_effect = None
    recorder.stop()
    streams.close.assert_called_with(second)
    audio.np.concatenate.assert_called_with([[3]], axis=0)
