import importlib.util
import json
import os
import sys
import threading
from pathlib import Path
from types import SimpleNamespace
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
    load.return_value.config.sample_rate = 22050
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


def test_switching_voice_keeps_active_reading_rate(speaker, tmp_path, monkeypatch):
    monkeypatch.setattr(speaker.Speaker, "_synth_loop", lambda self: None)
    source = tmp_path / "answer.txt"
    source.write_text("Hello there.", encoding="utf-8")
    voices = {
        name: SimpleNamespace(config=SimpleNamespace(sample_rate=rate), synthesize=lambda _: [])
        for name, rate in [("old.onnx", 16_000), ("new.onnx", 22_050)]
    }
    sys.modules["piper"].PiperVoice.load.side_effect = voices.__getitem__
    sp = speaker.Speaker("old.onnx", str(source))

    sp.start()
    sp.configure(str(source), sp.speed, "new.onnx")
    assert sp._voice_ready() is voices["new.onnx"]
    assert sp.rate == 16_000
    sp.start()
    assert sp.rate == 22_050
    assert speaker.sd.OutputStream.call_args.kwargs["samplerate"] == 22_050


def test_failed_voice_selection_rejects_path_and_keeps_loaded_voice(speaker, tmp_path):
    old = SimpleNamespace(config=SimpleNamespace(sample_rate=16_000), synthesize=lambda _: [])

    def load(path):
        if path == "old.onnx":
            return old
        raise FileNotFoundError(path)

    sys.modules["piper"].PiperVoice.load.side_effect = load
    rejected = []
    finished = threading.Event()
    sp = speaker.Speaker(
        "old.onnx", str(tmp_path / "answer.txt"),
        on_voice_rejected=lambda *paths: (rejected.append(paths), finished.set()),
    )
    assert sp._voice_ready() is old
    sp.configure(str(sp.source), sp.speed, "missing.onnx")
    assert finished.wait(3)
    assert rejected == [("missing.onnx", "old.onnx")]
    assert sp._voice_ready() is old


def test_slow_old_selection_cannot_replace_newer_voice(speaker, tmp_path, monkeypatch):
    first = Mock()
    last = Mock()
    started, release, finished = (threading.Event() for _ in range(3))

    def load(path):
        if path == "slow.onnx":
            started.set()
            if not release.wait(3):
                raise TimeoutError("test did not release the first selection")
            return first
        return last

    first.synthesize.return_value = last.synthesize.return_value = []
    sys.modules["piper"].PiperVoice.load.side_effect = load
    sp = speaker.Speaker("initial.onnx", str(tmp_path / "answer.txt"))
    worker = sp._load_voice_worker

    def load_voice(seq, path, report_error):
        try:
            worker(seq, path, report_error)
        finally:
            if path == "slow.onnx":
                finished.set()

    monkeypatch.setattr(sp, "_load_voice_worker", load_voice)
    sp.configure(str(sp.source), sp.speed, "slow.onnx")
    try:
        assert started.wait(3)
        sp.configure(str(sp.source), sp.speed, "latest.onnx")
        assert sp._voice_ready() is last
    finally:
        release.set()
    assert finished.wait(3)
    assert sp._voice_ready() is last


def test_seek_during_a_speed_change_keeps_its_place(speaker, monkeypatch):
    monkeypatch.setattr(speaker.Speaker, "_synth_loop", lambda self: None)
    sp = speaker.Speaker("voice.onnx", "x.txt", speed=1.0)
    sp._parts = ["first", "second"]
    sp._audio = [range(1000), range(1000)]
    sp._voice = _voice(100)

    def render(*_args):
        sp.seek(0.95)               # the bar is clicked while the new speed is rendered
        return range(400)

    monkeypatch.setattr(sp, "_render", render)
    sp.set_speed(2.5)

    # 900 of 1000 old samples must not become an offset into 400 new ones
    assert sp._idx == 1
    assert sp._pos == 0
    assert abs(sp._pos_ratio - 0.9) < 1e-6


def test_custom_loader_passes_speed_without_piper(speaker, tmp_path, monkeypatch):
    monkeypatch.setattr(speaker.Speaker, "_synth_loop", lambda self: None)
    monkeypatch.setitem(sys.modules, "piper", None)
    source = tmp_path / "answer.txt"
    source.write_text("Hello.", encoding="utf-8")
    loaded = []
    calls = []

    def synthesize(text, speed=1.0):
        calls.append((text, speed))
        yield SimpleNamespace(audio_int16_array=speaker.np.zeros(4))

    voice = SimpleNamespace(config=SimpleNamespace(sample_rate=24_000), synthesize=synthesize)

    def loader(path):
        loaded.append(path)
        return voice

    sp = speaker.Speaker("kokoro-v1.0.onnx", str(source), speed=1.4, loader=loader)
    sp.start()
    sp._render("Hello.", 1.4)

    assert loaded == ["kokoro-v1.0.onnx"]
    assert calls == [("ready", 1.0), ("Hello.", 1.4)]
    assert sp.rate == 24_000
    assert speaker.sd.OutputStream.call_args.kwargs["samplerate"] == 24_000


def test_kokoro_speed_is_capped_at_two_while_piper_keeps_full_range(speaker, monkeypatch):
    monkeypatch.setattr(speaker.Speaker, "_synth_loop", lambda self: None)
    sp = speaker.Speaker("kokoro.onnx", "text.txt", speed=2.5, engine="kokoro")
    assert sp.speed == 2.0
    assert sp.faster() == 2.0
    assert sp.slower() == 1.9
    sp.configure("text.txt", 2.4)
    assert sp.speed == 2.0

    piper = speaker.Speaker("voice.onnx", "text.txt", speed=2.5)
    assert piper.speed == 2.5
    assert piper.faster() == 2.5


def test_kokoro_adapter_clips_floats_at_24khz():
    np = pytest.importorskip("numpy")
    from whisperkey.kokoro import KokoroVoice

    calls = []

    class FakeKokoro:
        def create(self, text, *, voice, speed, lang):
            calls.append((text, voice, speed, lang))
            return np.array([1.5, 0.5, 0.0, -0.5, -1.5], dtype=np.float32), 24_000

    adapter = KokoroVoice(FakeKokoro(), voice="af_heart", lang="en-us")
    assert adapter.config.sample_rate == 24_000
    chunks = list(adapter.synthesize("Hello.", speed=1.25))

    assert calls == [("Hello.", "af_heart", 1.25, "en-us")]
    assert len(chunks) == 1
    assert chunks[0].audio_int16_array.dtype == np.int16
    assert chunks[0].audio_int16_array.tolist() == [32767, 16383, 0, -16383, -32767]


def test_load_kokoro_voice_checks_local_assets_and_dependency(monkeypatch, tmp_path):
    from whisperkey.kokoro import KokoroVoice, load_kokoro_voice

    model = tmp_path / "kokoro-v1.0.onnx"
    voices = tmp_path / "voices-v1.0.bin"

    with pytest.raises(FileNotFoundError, match="Kokoro model not found"):
        load_kokoro_voice(model, voices, "af_heart")

    model.touch()
    with pytest.raises(FileNotFoundError, match="Kokoro voices file not found"):
        load_kokoro_voice(model, voices, "af_heart")

    voices.touch()
    with pytest.raises(ValueError, match="voice name"):
        load_kokoro_voice(model, voices, "   ")

    monkeypatch.setitem(sys.modules, "kokoro_onnx", None)
    with pytest.raises(RuntimeError, match="Kokoro text-to-speech dependency"):
        load_kokoro_voice(model, voices, "af_heart")

    seen = []

    class FakeKokoro:
        def __init__(self, model_path, voices_path):
            seen.append((model_path, voices_path))

    monkeypatch.setitem(sys.modules, "kokoro_onnx", SimpleNamespace(Kokoro=FakeKokoro))
    loaded = load_kokoro_voice(model, voices, "af_heart", "en-gb")
    assert isinstance(loaded, KokoroVoice)
    assert loaded.config.sample_rate == 24_000
    assert seen == [(str(model), str(voices))]


def test_config_validates_tts_engine(tmp_path):
    from whisperkey.config import Config

    path = tmp_path / "config.json"
    path.write_text(json.dumps({
        "tts_engine": "KOKORO",
        "tts_kokoro_model": "voices/custom.onnx",
        "tts_kokoro_voices": "voices/custom.bin",
        "tts_kokoro_voice": "bm_george",
        "tts_kokoro_lang": "en-gb",
    }), encoding="utf-8")
    cfg = Config.load(path)
    assert cfg.tts_engine == "kokoro"
    assert cfg.tts_kokoro_model == "voices/custom.onnx"
    assert cfg.tts_kokoro_voices == "voices/custom.bin"
    assert cfg.tts_kokoro_voice == "bm_george"
    assert cfg.tts_kokoro_lang == "en-gb"

    path.write_text(json.dumps({"tts_engine": "other"}), encoding="utf-8")
    assert Config.load(path).tts_engine == "piper"


class _OutBuf:
    def __init__(self, frames):
        self.data = [0] * frames

    def fill(self, value):
        self.data[:] = [value] * len(self.data)

    def __setitem__(self, key, value):
        self.data[key[0]] = list(value)


def test_long_reading_bounds_audio_window_and_preserves_durations(speaker, tmp_path, monkeypatch):
    monkeypatch.setattr(speaker.np, "concatenate", lambda seqs: [x for s in seqs for x in s])
    monkeypatch.setattr(speaker.np, "zeros", lambda n, *_a, **_k: [0] * int(n))
    monkeypatch.setattr(speaker, "chapters", lambda raw: [("", raw)])
    monkeypatch.setattr(speaker, "sentences", lambda body: body.splitlines())
    parts = ["A" * 40] + [f"B{i:04d}xxxxx" for i in range(1, 5000)]
    source = tmp_path / "long.txt"
    source.write_text("\n".join(parts), encoding="utf-8")

    rendered = []

    def synthesize(text, speed=1.0):
        if text != "ready":
            rendered.append(text)
        yield SimpleNamespace(audio_int16_array=[1] * 40)

    voice = SimpleNamespace(config=SimpleNamespace(sample_rate=10), synthesize=synthesize)
    sp = speaker.Speaker("fake.onnx", str(source), loader=lambda _p: voice)
    # Synchronize with the real worker without sleeps or audio hardware.
    idle = threading.Event()
    next_missing = sp._next_missing

    def watched_next():
        todo = next_missing()
        if todo is None:
            idle.set()
        return todo

    def settle(action):
        with sp._lock:
            idle.clear()
        action()
        assert idle.wait(5)

    with sp._wake:
        monkeypatch.setattr(sp, "_next_missing", watched_next)
        sp._wake.notify()
    assert idle.wait(5)
    settle(sp.start)
    assert 2 <= len(rendered) <= 16
    assert sp._durations()[0] == 4

    buf = _OutBuf(40)
    for step in range(1, 11):
        settle(lambda: sp._callback(buf, 40, None, None))
        assert sp._idx == step and buf.data == [1] * 40
    assert sp._audio[0] is None and sp._audio[8] is not None
    assert sp._durations()[0] == 4  # the first sentence is unusually long on paper

    settle(lambda: sp.seek(1.0))
    assert sp._idx == 4999 and sp._pos == 39 and sp._audio[10] is None
    sp.pause()
    before = len(rendered)
    settle(lambda: sp.seek(0.0))
    assert sp._idx == 0 and sp._audio[-1] is None and parts[0] in rendered[before:]
    settle(lambda: sp.set_speed(1.8))
    assert sp.state == "paused"
    sp.resume()
    assert sp.state == "playing"

    # Each sentence lasts four seconds. Allow one minute ahead and two behind.
    # Offset by half a sentence so each callback crosses a boundary.
    half = _OutBuf(20)
    sp._callback(half, 20, None, None)
    assert half.data == [1] * 20
    for _ in range(4999):
        assert len(parts) - sp._audio.count(None) <= 18
        settle(lambda: sp._callback(buf, 40, None, None))
        assert buf.data == [1] * 40
    assert sp._idx == 4999 and sp._audio[0] is None
    monkeypatch.setattr(speaker.sd, "CallbackStop", StopIteration)
    with pytest.raises(StopIteration):
        sp._callback(half, 20, None, None)
    assert half.data == [1] * 20 and sp.state == "idle"
