import importlib.util
import json
import sys
from pathlib import Path
from unittest.mock import MagicMock, Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from whisperkey.states import Action, Mode, PttMachine  # noqa: E402


@pytest.fixture
def listener_class(monkeypatch):
    # Load the listener without requiring native audio packages on CI.
    monkeypatch.setitem(sys.modules, "numpy", MagicMock())
    monkeypatch.setitem(sys.modules, "sounddevice", Mock())
    path = Path(__file__).resolve().parents[1] / "src/whisperkey/listener.py"
    spec = importlib.util.spec_from_file_location("whisperkey.listener", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.Listener


def test_wake_grammar(listener_class):
    listener = listener_class("model", Mock(), wake_phrase="hey whisper")
    factory, model = Mock(), Mock()
    recognizer = listener._wake_recognizer(factory, model, listener._wake_grammar())
    factory.assert_called_once_with(model, 16000, json.dumps(["hey whisper", "[unk]"]))
    assert recognizer is factory.return_value


@pytest.mark.parametrize("phrase,text,state,starts", [
    ("hey whisper", "hey whisper", "idle", True),
    ("hey whisper", "hey whisper", "reading", True),
    ("hey whisper", "hey whisper", "dictating", False),
    ("hey whisper", "hello whisper", "idle", False),
    ("hey whisper", "[unk] hey whisper", "idle", False),
    ("", "hey whisper", "idle", False),
])
def test_wake_dispatch(listener_class, phrase, text, state, starts):
    machine = PttMachine()
    callback = Mock(side_effect=lambda action, text: machine.voice_start()
                    if action == "wake_dictate" else Action.NONE)
    listener = listener_class("model", callback, wake_phrase=phrase)
    listener.state = state
    recognizer = Mock()
    recognizer.AcceptWaveform.return_value = True
    recognizer.Result.return_value = json.dumps({"text": text})
    assert listener._listen_for_wake(recognizer, b"audio") is starts
    assert machine.mode is (Mode.TOGGLE if starts else Mode.IDLE)
    if starts:
        callback.assert_called_once_with("wake_dictate", phrase)
        assert machine.voice_stop() is Action.STOP
    else:
        callback.assert_not_called()
    if not phrase or state == "dictating":
        assert listener._wake_grammar() == []
        recognizer.AcceptWaveform.assert_not_called()


@pytest.fixture
def app_module(monkeypatch, listener_class):
    # Exercise App's real dispatch and listener setup without importing GUI,
    # Windows APIs or audio modules.
    for module in ("tkinter", "keyboard", "whisperkey.console", "whisperkey.audio",
                   "whisperkey.engine_proc", "whisperkey.hotkeys", "whisperkey.paster",
                   "whisperkey.sounds", "whisperkey.speaker", "whisperkey.ui.theme",
                   "whisperkey.ui.onboarding", "whisperkey.ui.overlay",
                   "whisperkey.ui.panel", "whisperkey.ui.settings", "whisperkey.ui.tray"):
        monkeypatch.setitem(sys.modules, module, Mock())
    listener_module = Mock(Listener=listener_class)
    monkeypatch.setitem(sys.modules, "whisperkey.listener", listener_module)
    path = Path(__file__).resolve().parents[1] / "src/whisperkey/app.py"
    spec = importlib.util.spec_from_file_location("whisperkey.app", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module.commands, "configure", Mock())
    monkeypatch.setattr(listener_class, "start", Mock())
    return module


@pytest.mark.parametrize("enabled", [True, False])
def test_configured_wake_starts_app_dictation(app_module, enabled):
    app = app_module.App.__new__(app_module.App)
    app.cfg = app_module.Config(wake_verify=False, wake_word={"enabled": enabled, "phrase": "hey whisper"})
    app.listener = None
    app.speaker = Mock(state="idle")
    app.machine = PttMachine()
    app.recorder = Mock(active=False)
    app._start = Mock(side_effect=lambda *args: setattr(app.recorder, "active", True))
    app._show = Mock()
    app._sync_voice()
    if enabled:
        recognizer = Mock()
        recognizer.AcceptWaveform.return_value = True
        recognizer.Result.return_value = '{"text": "hey whisper"}'
        assert app.listener._listen_for_wake(recognizer, b"audio")
        assert app.machine.mode is Mode.TOGGLE
        assert app._voice_dictation
        app._start.assert_called_once_with([])
    else:
        assert app.listener is None
        app._start.assert_not_called()
        assert app.machine.mode is Mode.IDLE


def test_disabled_wake_keeps_existing_command_grammar(listener_class):
    from whisperkey import commands

    listener = listener_class("model", Mock())
    for state in ("idle", "reading", "dictating"):
        listener.state = state
        assert listener._wake_grammar() == []
        assert listener._command_grammar(state) == commands.grammar(state)


@pytest.fixture
def recording_app(app_module, monkeypatch):
    app = app_module.App.__new__(app_module.App)
    app.cfg = app_module.Config(wake_verify=False, wake_word={"enabled": True, "phrase": "hey whisper"})
    app.machine = PttMachine()
    app.recorder = Mock(active=False)
    app.speaker = Mock(state="idle")
    app.listener = None
    app._show = Mock()
    app._beep = Mock()
    app._voice_dictation = app._voice_send = False
    app._wake_phrase = ""
    app._sync_voice()
    app._start = Mock(side_effect=lambda *args: setattr(app.recorder, "active", True))
    app._stop = Mock(side_effect=lambda: setattr(app.recorder, "active", False))
    app.recorder.cancel.side_effect = lambda: setattr(app.recorder, "active", False)
    clock = Mock(return_value=100.0)
    monkeypatch.setattr(app_module.time, "monotonic", clock)
    return app, clock


def start_wake(app):
    recognizer = Mock()
    recognizer.AcceptWaveform.return_value = False
    recognizer.PartialResult.return_value = '{"partial": "hey whisper"}'
    app.listener._ring.extend(range(250))
    assert app.listener._listen_for_wake(recognizer, b"audio")
    app._start.assert_called_once_with(list(range(150, 250)))


def test_wake_no_speech_cancels(recording_app):
    app, clock = recording_app
    start_wake(app)
    clock.return_value = 107.9
    app._tick_voice()
    app.recorder.cancel.assert_not_called()
    clock.return_value = 108.0
    app._tick_voice()
    app.recorder.cancel.assert_called_once()
    app._stop.assert_not_called()
    assert app.machine.mode is Mode.IDLE
    assert not app._voice_dictation


@pytest.mark.parametrize("last_speech, now", [(102.0, 103.5), (159.9, 160.0)])
def test_wake_stops_on_silence_or_limit(recording_app, last_speech, now):
    app, clock = recording_app
    start_wake(app)
    app.listener.wake_last_speech = last_speech
    clock.return_value = now - 0.01
    app._tick_voice()
    app._stop.assert_not_called()
    clock.return_value = now
    app._tick_voice()
    app._stop.assert_called_once()
    assert app.machine.mode is Mode.IDLE


def test_f9_toggle_ignores_wake_timeouts(recording_app):
    app, clock = recording_app
    app._on_down()
    app._on_up()
    assert app.machine.mode is Mode.TOGGLE
    clock.return_value = 200.0
    app._tick_voice()
    app._stop.assert_not_called()
    app.recorder.cancel.assert_not_called()
    app._on_down()
    app._stop.assert_called_once()


@pytest.mark.parametrize("text, expected", [
    ("Hey, whisper! Write a note.", "Write a note."),
    ("hey whisper", ""),
    ("Say hey whisper again.", "Say hey whisper again."),
    ("Hey whispering.", "Hey whispering."),
])
def test_strip_wake_prefix(text, expected):
    from whisperkey.commands import strip_head

    assert strip_head(text, "hey whisper") == expected


def test_short_speech_after_trigger_counts(recording_app):
    app, clock = recording_app
    start_wake(app)
    app.listener._wake_speech("hey whisper")
    assert app.listener.wake_last_speech is None
    clock.return_value = 100.1
    app.listener._wake_speech("hey whisper hello")
    assert app.listener.wake_last_speech == 100.1
    clock.return_value = 101.6
    app._tick_voice()
    app._stop.assert_called_once()


def test_worker_strips_only_wake_jobs(recording_app, app_module):
    import queue

    app, _ = recording_app
    app.jobs = queue.Queue()
    app.cfg.voice_target = ""
    app.engine = Mock()
    for wake in ("hey whisper", ""):
        app.jobs.put((object(), False, bool(wake), False, wake))
    app.jobs.put((None, False, False, False, ""))
    app.engine.transcribe.side_effect = [
        Mock(text="Hey whisper, hello.", language="en", audio_sec=1.0, elapsed=1.0),
        Mock(text="Hey whisper, hello.", language="en", audio_sec=1.0, elapsed=1.0),
    ]
    app._worker()
    assert [call.args[0] for call in app_module.paste.call_args_list] == [
        "hello.", "Hey whisper, hello.",
    ]


@pytest.mark.parametrize("heard, accepted", [
    ("Hey, wisper!", True),
    ("the weather today", False),
    ("", False),
    (RuntimeError("Whisper engine is busy"), False),
    (RuntimeError("model failed"), False),
])
def test_wake_verification(listener_class, heard, accepted):
    captured = []
    callback = Mock(side_effect=lambda action, phrase: captured.extend(listener.wake_pre_roll())
                    if action == "wake_dictate" else None)
    verify = Mock(side_effect=heard) if isinstance(heard, Exception) else Mock(return_value=heard)
    listener = listener_class("model", callback, wake_phrase="hey whisper", verify_wake=verify)
    listener._ring.extend(range(250))
    recognizer = Mock()
    recognizer.AcceptWaveform.return_value = True
    recognizer.Result.return_value = '{"text": "hey whisper"}'
    assert not listener._listen_for_wake(recognizer, b"audio")
    callback.assert_not_called()
    future, _ = listener._wake_check
    # Wait for completion without relying on the thread scheduler or a real model.
    from concurrent.futures import wait

    assert wait([future], timeout=2).done
    listener._wake_buffer.append(250)
    assert listener._listen_for_wake(recognizer, b"audio") is accepted
    verify.assert_called_once()
    callback.assert_called_once_with("wake_dictate" if accepted else "wake_rejected", "hey whisper")
    assert len(listener._wakes) == int(accepted)
    assert captured == (list(range(150, 251)) if accepted else [])


def test_wake_rolling_limit(listener_class, monkeypatch):
    import time

    clock = Mock(return_value=100.0)
    monkeypatch.setattr(time, "monotonic", clock)
    callback = Mock()
    listener = listener_class("model", callback, wake_phrase="hey whisper")
    listener._log = Mock()
    recognizer = Mock()
    recognizer.AcceptWaveform.return_value = True
    recognizer.Result.return_value = '{"text": "hey whisper"}'
    for at in (100, 200, 300):
        clock.return_value = at
        assert listener._listen_for_wake(recognizer, b"audio")
    for at in (301, 699):
        clock.return_value = at
        assert not listener._listen_for_wake(recognizer, b"audio")
    listener._log.assert_called_once_with("wake_limit", "hey whisper")
    clock.return_value = 700
    assert listener._listen_for_wake(recognizer, b"audio")
    assert [call.args[0] for call in callback.call_args_list] == [
        "wake_dictate", "wake_dictate", "wake_dictate", "wake_limited", "wake_dictate",
    ]


def test_app_verification_default_and_busy(app_module):
    app = app_module.App.__new__(app_module.App)
    app.cfg = app_module.Config(wake_word={"enabled": True, "phrase": "hey whisper"})
    app.listener = None
    app.speaker = Mock(state="idle")
    app.machine = PttMachine()
    app.recorder = Mock(active=False)
    app.jobs = Mock()
    app.jobs.empty.return_value = True
    app.engine = Mock()
    app.engine.try_transcribe.return_value.text = "hey whisper"
    app._sync_voice()
    audio = object()
    assert app.listener.verify_wake(audio) == "hey whisper"
    app.engine.try_transcribe.assert_called_once_with(audio, app._voice_lang())
    app.jobs.empty.return_value = False
    with pytest.raises(RuntimeError, match="busy"):
        app.listener.verify_wake(audio)
    app.engine.try_transcribe.assert_called_once()
