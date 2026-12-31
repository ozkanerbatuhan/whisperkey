import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from whisperkey import commands  # noqa: E402


@pytest.fixture
def voice(monkeypatch, tmp_path):
    # CI has neither an audio device nor the audio dependencies.
    monkeypatch.setitem(sys.modules, "numpy", Mock())
    monkeypatch.setitem(sys.modules, "sounddevice", Mock())
    path = Path(__file__).resolve().parents[1] / "src/whisperkey/listener.py"
    spec = importlib.util.spec_from_file_location("whisperkey._test_listener", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    clock = SimpleNamespace(now=0.0)
    monkeypatch.setattr(module, "time", SimpleNamespace(
        monotonic=lambda: clock.now, strftime=lambda fmt: "test time"))
    monkeypatch.setattr(module, "threading", SimpleNamespace(
        Lock=module.threading.Lock, Event=module.threading.Event,
        Thread=lambda target, **kwargs: SimpleNamespace(start=target)))
    monkeypatch.setattr(commands, "WAKE", {"computer listen": "dictate",
                                         "computer read": "read"})
    callback = Mock(return_value=True)
    log = tmp_path / "voice-log.jsonl"
    listener = module.Listener("", callback, log_path=log, command_model="base")
    whisper = listener._whisper
    listener._whisper = Mock(return_value="computer listen")
    free = Mock()
    free.PartialResult.return_value = '{"partial": ""}'

    def trigger(phrase="computer listen"):
        listener._second_stage(b"fake audio", {"text": phrase}, "idle", free)

    def count(action):
        return sum(call.args[0] == action for call in callback.call_args_list)

    def warnings():
        return [row["phrase"] for line in log.read_text().splitlines()
                if (row := json.loads(line))["kind"] == "rate_limit"]

    return SimpleNamespace(listener=listener, clock=clock, callback=callback,
                           trigger=trigger, count=count, warnings=warnings,
                           module=module, threading=module.threading, whisper=whisper, free=free)


def test_start_limit_rolls_and_warns_once(voice):
    voice.trigger()
    voice.clock.now = 100
    voice.trigger()
    voice.trigger()
    for _ in range(5):
        voice.trigger()
    assert voice.count("dictate") == 3
    assert voice.count("rate_limit") == 1
    assert voice.warnings() == ["start"]
    assert voice.listener._whisper.call_count == 3

    voice.clock.now = 599
    voice.trigger()
    assert voice.count("dictate") == 3
    voice.clock.now = 600
    voice.trigger()
    voice.trigger()
    assert voice.count("dictate") == 4
    assert voice.count("rate_limit") == 2
    assert voice.warnings() == ["start", "start"]


def test_rejection_limit_blocks_capture_and_verification(voice):
    voice.listener._whisper.return_value = "unrelated words"
    for _ in range(12):
        voice.trigger()
    voice.listener._start_capture({"text": "computer listen"})
    assert voice.count("wake") == 0
    for _ in range(5):
        voice.trigger()
    assert voice.listener._whisper.call_count == 12
    assert voice.count("unheard") == 12
    assert voice.count("rate_limit") == 1
    assert voice.warnings() == ["rejection"]
    voice.clock.now = 600
    for _ in range(12):
        voice.trigger()
    assert voice.count("unheard") == 24
    assert voice.count("rate_limit") == 2
    assert voice.warnings() == ["rejection", "rejection"]


def test_failed_recording_does_not_consume_start_limit(voice):
    voice.callback.return_value = False
    for _ in range(5):
        voice.trigger()
    voice.callback.return_value = True
    for _ in range(4):
        voice.trigger()
    assert voice.count("dictate") == 8
    assert voice.warnings() == ["start"]


@pytest.mark.parametrize("limit", ["start", "rejection", "window"])
def test_limits_can_be_disabled(voice, limit):
    if limit == "window":
        voice.listener._limit_window = 0
    else:
        voice.listener._limits[limit] = 0
    if limit == "rejection":
        voice.listener._whisper.return_value = "unrelated words"
    for _ in range(15):
        voice.trigger()
    assert voice.listener._whisper.call_count == 15
    assert voice.count("rate_limit") == 0


def test_grammar_only_starts_are_limited(voice):
    free = Mock()
    free.PartialResult.return_value = '{"partial": "computer listen"}'
    for _ in range(5):
        voice.listener._decide({"text": "computer listen"}, free)
    assert voice.count("dictate") == 3
    assert voice.warnings() == ["start"]


def test_custom_window_and_limit(voice):
    voice.listener._limits["start"] = 1
    voice.listener._limit_window = 5
    voice.trigger()
    voice.listener._start_capture({"text": "computer listen"})
    assert voice.count("wake") == 0
    voice.clock.now = 4
    voice.trigger()
    assert voice.count("dictate") == 1
    voice.clock.now = 5
    voice.trigger()
    assert voice.count("dictate") == 2
    assert voice.warnings() == ["start", "start"]


def test_other_commands_work_at_dictation_start_limit(voice):
    for _ in range(3):
        voice.trigger()
    voice.listener._whisper.return_value = "computer read"
    voice.trigger("computer read")
    assert voice.count("read") == 1
    assert voice.warnings() == ["start"]


def test_busy_verification_drops_new_triggers(voice):
    workers = []
    voice.threading.Thread = lambda target, **kwargs: SimpleNamespace(
        start=lambda: workers.append(target))
    voice.trigger()
    for _ in range(5):
        voice.trigger()
    assert len(workers) == 1

    def recognize(audio, deadline):
        voice.listener._start_capture({"text": "computer listen"})
        voice.trigger()
        return "computer listen"

    voice.listener._whisper.side_effect = recognize
    workers.pop()()
    assert workers == []
    assert voice.count("wake") == 0
    assert voice.count("dictate") == 1
    assert voice.listener._whisper.call_count == 1

    voice.trigger()
    workers.pop()()
    assert voice.count("dictate") == 2


def test_stale_verification_is_discarded(voice):
    voice.listener._whisper = voice.whisper
    model = voice.listener._model = Mock()
    model.transcribe.return_value = ([SimpleNamespace(text="computer listen")], None)
    workers = []
    voice.threading.Thread = lambda target, **kwargs: SimpleNamespace(
        start=lambda: workers.append(target))
    voice.trigger()
    voice.clock.now = 3.0
    workers.pop()()
    model.transcribe.assert_not_called()
    voice.callback.assert_not_called()

    voice.trigger()
    voice.clock.now = 5.9
    workers.pop()()
    model.transcribe.assert_called_once()
    assert voice.count("dictate") == 1


@pytest.mark.parametrize("delay", [2.9, 3.0, 3.1])
def test_verification_age_after_model_lock(voice, delay):
    listener = voice.listener
    listener._whisper = voice.whisper
    listener._model = Mock()
    listener._model.transcribe.return_value = ([SimpleNamespace(text="computer listen")], None)
    listener._model_lock = MagicMock()
    voice.free.PartialResult.return_value = '{"partial": "computer listen"}'

    def acquire():
        voice.clock.now += delay

    listener._model_lock.__enter__.side_effect = acquire
    voice.trigger()
    assert listener._model.transcribe.call_count == int(delay < 3.0)
    assert voice.count("dictate") == int(delay < 3.0)
    if delay >= 3.0:
        voice.callback.assert_not_called()

    listener._model_lock.__enter__.side_effect = None
    voice.trigger()
    assert voice.count("dictate") == 1 + int(delay < 3.0)


@pytest.mark.parametrize("text, heard, action", [
    ("computer listen", "", "dictate"),
    ("unrelated words", "computer listen", "dictate"),
    ("unrelated words", "", "unheard"),
])
def test_slow_inference_still_applies_verdict(voice, text, heard, action):
    listener = voice.listener
    listener._whisper = voice.whisper
    listener._model = Mock()
    voice.free.PartialResult.return_value = json.dumps({"partial": heard})

    def segments():
        voice.clock.now += 3.0
        yield SimpleNamespace(text=text)

    listener._model.transcribe.return_value = (segments(), None)
    voice.trigger()
    listener._model.transcribe.assert_called_once()
    assert voice.count(action) == 1
    assert voice.callback.call_count == 1


def test_cold_model_load_does_not_expire_command(voice, monkeypatch):
    voice.listener._whisper = voice.whisper
    model = Mock()
    model.transcribe.return_value = ([SimpleNamespace(text="computer listen")], None)

    def load(*args, **kwargs):
        voice.clock.now += 6.0
        return model

    monkeypatch.setitem(sys.modules, "faster_whisper", SimpleNamespace(WhisperModel=load))
    monkeypatch.setitem(sys.modules, "whisperkey.engine", Mock())
    voice.trigger()
    assert voice.clock.now == 6.0
    model.transcribe.assert_called_once()
    assert voice.count("dictate") == 1


def test_wake_name_refreshes_grammar_while_idle(voice, monkeypatch):
    listener = voice.listener
    module = voice.module
    monkeypatch.setattr(module, "CHUNK", 1)
    monkeypatch.setattr(module, "streams", Mock())
    monkeypatch.setattr(module, "np", MagicMock())
    monkeypatch.setitem(sys.modules, "livekit", MagicMock())
    vosk = Mock()
    monkeypatch.setitem(sys.modules, "vosk", vosk)
    recognizer = vosk.KaldiRecognizer.return_value
    recognizer.PartialResult.return_value = "{}"
    recognizer.AcceptWaveform.return_value = False
    frames = iter(["Sam", "Robin", None])

    def capture(timeout):
        name = next(frames)
        if name:
            commands.configure(name=name, lang="en")
        else:
            listener._running = False
        return 0.0, memoryview(bytes(module.FRAME))

    listener._mic = Mock(get=capture)
    listener._running = True
    try:
        listener._run()
    finally:
        commands.configure()
    grammars = [json.loads(c.args[2]) for c in vosk.KaldiRecognizer.call_args_list
                if len(c.args) == 3]
    assert len(grammars) == 2
    assert "sam" in grammars[0]
    assert "robin" in grammars[1]
    assert "sam" not in grammars[1]


@pytest.mark.parametrize("warm", [False, True])
def test_command_model_failure_keeps_first_stage_and_warns_once(voice, monkeypatch, capsys, warm):
    voice.listener._whisper = voice.whisper
    load = Mock(side_effect=ValueError("unknown model"))
    monkeypatch.setitem(sys.modules, "faster_whisper", SimpleNamespace(WhisperModel=load))
    monkeypatch.setitem(sys.modules, "whisperkey.engine", Mock())

    if warm:
        voice.listener.warm_command_model()
    voice.free.PartialResult.return_value = '{"partial": "computer listen"}'
    voice.trigger()
    voice.free.PartialResult.return_value = '{"partial": "computer read"}'
    voice.trigger("computer read")
    voice.free.PartialResult.return_value = '{"partial": "unrelated words"}'
    voice.trigger()

    load.assert_called_once()
    assert capsys.readouterr().out.count("unknown model") == 1
    assert voice.count("dictate") == 1
    assert voice.count("read") == 1
    assert voice.count("unheard") == 1
