import importlib.util
import json
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from whisperkey.states import Action, Mode, PttMachine  # noqa: E402


@pytest.fixture
def listener_class(monkeypatch):
    # Load the listener without requiring native audio packages on CI.
    monkeypatch.setitem(sys.modules, "numpy", Mock())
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
                    if action == "dictate" else Action.NONE)
    listener = listener_class("model", callback, wake_phrase=phrase)
    listener.state = state
    recognizer = Mock()
    recognizer.AcceptWaveform.return_value = True
    recognizer.Result.return_value = json.dumps({"text": text})
    assert listener._listen_for_wake(recognizer, b"audio") is starts
    assert machine.mode is (Mode.TOGGLE if starts else Mode.IDLE)
    if starts:
        callback.assert_called_once_with("dictate", phrase)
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
    app.cfg = app_module.Config(wake_word={"enabled": enabled, "phrase": "hey whisper"})
    app.listener = None
    app.speaker = Mock(state="idle")
    app.machine = PttMachine()
    app.recorder = Mock(active=False)
    app._start = Mock()
    app._show = Mock()
    app._sync_voice()
    if enabled:
        recognizer = Mock()
        recognizer.AcceptWaveform.return_value = True
        recognizer.Result.return_value = '{"text": "hey whisper"}'
        assert app.listener._listen_for_wake(recognizer, b"audio")
        assert app.machine.mode is Mode.TOGGLE
        assert app._voice_dictation
        app._start.assert_called_once_with()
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
