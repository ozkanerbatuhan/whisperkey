import importlib
import importlib.util
import sys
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
