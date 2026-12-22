import importlib.util
import sys
import threading
from pathlib import Path
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))


@pytest.fixture
def speaker(monkeypatch):
    # CI has no audio device, numpy or piper: stand them in before loading speaker.py.
    # The voice file is missing, so PiperVoice.load fails the way the real one does.
    def load(path):
        raise FileNotFoundError(f"voice not found: {path}")

    fake_piper = Mock()
    fake_piper.PiperVoice.load.side_effect = load
    monkeypatch.setitem(sys.modules, "numpy", Mock())
    monkeypatch.setitem(sys.modules, "sounddevice", Mock())
    monkeypatch.setitem(sys.modules, "piper", fake_piper)
    path = Path(__file__).resolve().parents[1] / "src/whisperkey/speaker.py"
    spec = importlib.util.spec_from_file_location("whisperkey._test_speaker", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_missing_voice_leaves_reader_idle_and_reports(speaker, tmp_path):
    source = tmp_path / "answer.md"
    source.write_text("Hello there. A second sentence.", encoding="utf-8")
    messages = []
    sp = speaker.Speaker(str(tmp_path / "missing.onnx"), str(source))
    sp.on_error = messages.append

    assert sp.toggle() == "idle"        # no exception, and not stuck on "playing"
    assert sp.toggle() == "idle"        # the next press tries again instead of pausing
    assert messages and set(messages) == {"voice not found"}


def test_render_error_while_the_stream_opens_leaves_reader_idle(speaker, tmp_path):
    source = tmp_path / "answer.md"
    source.write_text("Hello there. A second sentence.", encoding="utf-8")
    load = sys.modules["piper"].PiperVoice.load
    load.side_effect = None
    # The voice loads (first call), then rendering the text fails.
    load.return_value.synthesize.side_effect = [[], RuntimeError("render failed")]
    failed = threading.Event()
    speaker.sd.OutputStream.return_value.start.side_effect = lambda: failed.wait(5)
    messages = []
    sp = speaker.Speaker("voice.onnx", str(source))
    sp.on_error = lambda message: (messages.append(message), failed.set())

    assert sp.toggle() == "idle"
    assert messages == ["read aloud failed"]
