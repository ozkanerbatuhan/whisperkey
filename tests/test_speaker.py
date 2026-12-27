import importlib.util
import os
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


def test_missing_and_empty_files_are_reported(speaker, tmp_path):
    missing = []
    gone = speaker.Speaker("voice.onnx", str(tmp_path / "missing.txt"))
    gone.on_error = missing.append
    assert gone.toggle() == "idle"
    assert missing == ["file not found"]

    empty_path = tmp_path / "empty.txt"
    empty_path.write_text("", encoding="utf-8")
    empty = []
    blank = speaker.Speaker("voice.onnx", str(empty_path))
    blank.on_error = empty.append
    assert blank.toggle() == "idle"
    assert empty == ["nothing to read"]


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


@pytest.fixture
def saved_reading(speaker, tmp_path, monkeypatch):
    monkeypatch.setattr(speaker.Speaker, "_synth_loop", lambda self: None)
    messages = []
    sp = speaker.Speaker("voice.onnx", str(tmp_path / "answer.md"), on_error=messages.append)
    sp._parts = ["First sentence.", "Second sentence."]
    sp._audio = [None, None]
    sp._idx = 1
    return sp, messages


def restart_reading(sp, operation):
    if operation == "resume":
        sp.state = "paused"
        sp.toggle()
    else:
        sp.state = "idle"
        sp.seek(0.0)


@pytest.mark.parametrize("operation", ["resume", "seek"])
def test_restart_stream_error_leaves_reader_idle(saved_reading, monkeypatch, operation):
    sp, messages = saved_reading
    open_stream = Mock(side_effect=OSError("output device missing"))
    monkeypatch.setattr(sp, "_open_stream", open_stream)

    restart_reading(sp, operation)

    assert sp.state == "idle"
    assert messages == ["read aloud failed"]
    open_stream.assert_called_once_with()
    assert sp._stream is None


@pytest.mark.parametrize(("operation", "before"), [("resume", "paused"), ("seek", "idle")])
def test_restart_sets_playing_only_after_stream_opens(saved_reading, monkeypatch, operation, before):
    sp, messages = saved_reading
    states = []
    monkeypatch.setattr(sp, "_open_stream", lambda: states.append(sp.state))

    restart_reading(sp, operation)

    assert states == [before]
    assert sp.state == "playing"
    assert messages == []
    assert sp._idx == (1 if operation == "resume" else 0)


@pytest.mark.parametrize("operation", ["resume", "seek"])
def test_restart_does_not_revive_a_finished_reading(saved_reading, monkeypatch, operation):
    sp, messages = saved_reading

    def open_stream():
        sp._idx = len(sp._parts)
        sp.state = "idle"

    monkeypatch.setattr(sp, "_open_stream", open_stream)

    restart_reading(sp, operation)

    assert sp.state == "idle"
    assert messages == []


def test_changed_missing_source_never_resumes_old_text(saved_reading, tmp_path, monkeypatch):
    sp, messages = saved_reading
    monkeypatch.setattr(sp, "_open_stream", Mock())
    sp.state = "paused"
    sp.configure(str(tmp_path / "missing.md"), 1.5)

    assert sp.toggle() == "paused"
    assert messages == ["file not found"]


def test_unchanged_deleted_source_resumes_saved_position(saved_reading, monkeypatch):
    sp, messages = saved_reading
    monkeypatch.setattr(sp, "_open_stream", Mock())
    sp.source.write_text("First sentence. Second sentence.", encoding="utf-8")
    sp._mtime = sp.source.stat().st_mtime
    sp.state = "paused"
    sp.source.unlink()
    sp.configure(str(sp.source), 1.5)

    assert sp.toggle() == "playing"
    assert sp._idx == 1
    assert messages == []


def test_configure_switches_source_and_forces_the_next_press_to_restart(speaker, tmp_path, monkeypatch):
    old = tmp_path / "old.txt"
    old.write_text("Old text.", encoding="utf-8")
    new = tmp_path / "new.txt"
    new.write_text("New text.", encoding="utf-8")
    # The new file is older than the last reading, as a copied file often is.
    older = old.stat().st_mtime - 3600
    os.utime(new, (older, older))
    sp = speaker.Speaker("voice.onnx", str(old), speed=1.5)
    sp._mtime = old.stat().st_mtime
    sp.state = "paused"
    start = Mock()
    monkeypatch.setattr(sp, "start", start)

    sp.configure(str(new), 2.0)

    assert sp.source == new
    assert sp.speed == 2.0
    sp.toggle()
    start.assert_called_once_with()

def _voice(rate=100):
    return type("V", (), {"config": type("C", (), {"sample_rate": rate})()})()


def test_seek_uses_sample_offset_inside_rendered_sentence(speaker, monkeypatch):
    monkeypatch.setattr(speaker.Speaker, "_synth_loop", lambda self: None)
    sp = speaker.Speaker("voice.onnx", "x.txt")
    sp._parts = ["first", "second sentence"]
    sp._audio = [range(100), range(200)]  # 1s + 2s at 100 Hz
    sp._voice = _voice(100)

    sp.seek((1.0 + 1.0) / 3.0)  # 1s into 3s total = middle of second sentence

    assert sp._idx == 1
    assert sp._pos == 100
    assert sp._pos_ratio is None


def test_seek_into_unrendered_sentence_keeps_relative_position(speaker, monkeypatch):
    monkeypatch.setattr(speaker.Speaker, "_synth_loop", lambda self: None)
    sp = speaker.Speaker("voice.onnx", "x.txt")
    sp._parts = ["aaaaa", "bbbbb"]  # equal length => equal estimated duration
    sp._audio = [None, None]
    sp._voice = _voice(100)

    sp.seek(0.75)  # middle of second sentence

    assert sp._idx == 1
    assert sp._pos == 0
    assert abs(sp._pos_ratio - 0.5) < 1e-6
    # progress uses the estimated offset, not the sentence start
    elapsed, total = sp.progress()
    expected_total = (5 * speaker.SECONDS_PER_CHAR / 1.5) * 2
    assert abs(total - expected_total) < 1e-6
    assert abs(elapsed - total * 0.75) < 1e-6

    # when the real audio arrives, the saved ratio becomes a sample offset
    audio = list(range(200))
    with sp._lock:
        sp._audio[1] = audio
        if sp._idx == 1 and sp._pos_ratio is not None:
            sp._pos = int(sp._pos_ratio * len(audio))
            sp._pos = min(sp._pos, max(0, len(audio) - 1))
            sp._pos_ratio = None
    assert sp._pos == 100
    assert sp._pos_ratio is None

