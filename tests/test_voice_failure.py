import importlib.util
import queue
import sys
import types
from pathlib import Path
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import whisperkey  # noqa: E402
from whisperkey.config import Config  # noqa: E402


def test_missing_model_stops_listener_and_reports_it(monkeypatch, tmp_path):
    # CI has neither the audio nor the voice packages: fake all of them.
    monkeypatch.setitem(sys.modules, "numpy", Mock())
    monkeypatch.setitem(sys.modules, "sounddevice", Mock())
    livekit = types.ModuleType("livekit")
    livekit.rtc = Mock()
    vosk = types.ModuleType("vosk")

    def model(path):
        raise Exception("Failed to create a model")

    vosk.Model = model
    vosk.KaldiRecognizer = Mock()
    vosk.SetLogLevel = Mock()
    monkeypatch.setitem(sys.modules, "livekit", livekit)
    monkeypatch.setitem(sys.modules, "vosk", vosk)

    path = Path(__file__).resolve().parents[1] / "src/whisperkey/listener.py"
    spec = importlib.util.spec_from_file_location("whisperkey._test_listener_failure", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    on_command = Mock(return_value=None)
    listener = module.Listener(str(tmp_path / "no-such-model"), on_command)
    listener._running = True
    listener._run()

    assert listener._running is False
    on_command.assert_called_once_with("voice_error", "voice model not found")


def test_listener_stopped_on_purpose_reports_nothing(monkeypatch, tmp_path):
    monkeypatch.setitem(sys.modules, "numpy", Mock())
    monkeypatch.setitem(sys.modules, "sounddevice", Mock())
    livekit = types.ModuleType("livekit")
    livekit.rtc = Mock()
    vosk = types.ModuleType("vosk")
    vosk.Model = Mock(side_effect=Exception("Failed to create a model"))
    vosk.KaldiRecognizer = Mock()
    vosk.SetLogLevel = Mock()
    monkeypatch.setitem(sys.modules, "livekit", livekit)
    monkeypatch.setitem(sys.modules, "vosk", vosk)

    path = Path(__file__).resolve().parents[1] / "src/whisperkey/listener.py"
    spec = importlib.util.spec_from_file_location("whisperkey._test_listener_stopped", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    on_command = Mock(return_value=None)
    listener = module.Listener(str(tmp_path / "no-such-model"), on_command)
    listener.stop()                     # stopped before the thread got to the model
    listener._run()

    on_command.assert_not_called()


@pytest.fixture
def app_module(monkeypatch):
    # app.py loads tkinter, the keyboard hooks and the audio side at import time
    for name in ("tkinter", "keyboard", "whisperkey.audio", "whisperkey.engine_proc",
                 "whisperkey.hotkeys", "whisperkey.listener", "whisperkey.platform.console",
                 "whisperkey.platform.paster", "whisperkey.sounds", "whisperkey.speaker",
                 "whisperkey.ui.onboarding", "whisperkey.ui.overlay", "whisperkey.ui.panel",
                 "whisperkey.ui.settings", "whisperkey.ui.theme", "whisperkey.ui.tray"):
        monkeypatch.setitem(sys.modules, name, Mock())
    sys.modules["keyboard"].parse_hotkey.return_value = (((1,),),)
    spec = importlib.util.spec_from_file_location(
        "whisperkey._test_voice_app", Path(whisperkey.__file__).with_name("app.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    for name in ("paste", "clip_only", "console", "send_keys"):
        monkeypatch.setattr(module, name, Mock())
    return module


@pytest.fixture
def app(app_module, monkeypatch):
    """An App without its window. Each Listener the app builds is a fresh Mock
    whose on_command is the callback the app gave it."""
    instance = app_module.App.__new__(app_module.App)
    instance.cfg = Config(voice=True, voice_name="Dayı")
    instance.ui_q = queue.Queue()
    instance.listener = None
    instance.voice_failure = ""
    instance._onboarding = False
    instance.speaker = Mock()
    instance.tray = Mock()
    instance.panel = Mock(visible=False)
    monkeypatch.setattr(app_module, "Listener", Mock(
        side_effect=lambda model, on_command, **kwargs: Mock(on_command=on_command,
                                                             feed_far=Mock())))
    return instance


def run_ui(app):
    """What the main thread does with queued calls from the listener thread."""
    while not app.ui_q.empty():
        fn, args = app.ui_q.get()
        fn(*args)


def test_failure_keeps_the_saved_voice_setting(app, tmp_path):
    path = tmp_path / "config.json"
    app.cfg.save(path)
    app._sync_voice()
    listener = app.listener
    listener.on_command("voice_error", "voice model not found")
    run_ui(app)

    # the panel shows it off, the setting itself is untouched
    assert app.voice_on() is False
    assert app.cfg.voice is True
    assert app.listener is None

    # a later save from anywhere (the language, say) must not write voice off
    app.cfg.language = "en"
    app.cfg.save(path)
    assert Config.load(path).voice is True


def test_late_failure_from_an_old_listener_does_not_drop_the_new_one(app):
    app._sync_voice()
    old = app.listener
    app.cfg.voice = False
    app._sync_voice()                   # turned off on purpose: old is stopped
    app.cfg.voice = True
    app._sync_voice()                   # turned on again while old may still be loading
    new = app.listener
    assert new is not old

    old.on_command("voice_error", "voice model not found")
    run_ui(app)

    assert app.listener is new
    new.stop.assert_not_called()
    assert app.voice_on() is True
    app.tray.notify.assert_not_called()


def test_turning_voice_off_and_on_after_a_failure_tries_again(app):
    app._sync_voice()
    first = app.listener
    first.on_command("voice_error", "microphone did not open")
    run_ui(app)
    assert app.voice_on() is False
    app.tray.notify.assert_called_once_with("microphone did not open")

    app.cfg.voice = False               # the switch: off
    app._sync_voice()
    assert app.voice_failure == ""
    assert app.voice_on() is False
    assert app.listener is None

    app.cfg.voice = True                # the switch: on again
    app._sync_voice()
    second = app.listener
    assert second is not None and second is not first
    second.start.assert_called_once()
    assert app.voice_on() is True
    app.tray.notify.assert_called_once()
