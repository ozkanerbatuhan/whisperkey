import importlib.util
import queue
import sys
import types
from pathlib import Path
from unittest.mock import Mock

import numpy as np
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


def _stall_harness(monkeypatch, steps, *, fail_opens=(), stop_on_wait=False):
    opened, waits, stopped = [], [], []
    now, queue_steps = [0.0], list(steps)

    def make_stream(**_):
        if sd.InputStream.call_count - 1 in fail_opens:
            raise OSError("mic busy")
        opened.append(Mock(active=True))
        return opened[-1]

    sd = Mock(InputStream=Mock(side_effect=make_stream), PortAudioError=OSError)
    livekit, vosk = types.ModuleType("livekit"), types.ModuleType("vosk")
    livekit.rtc = Mock(AudioFrame=lambda data, *_: types.SimpleNamespace(data=memoryview(data)))
    rec = Mock(AcceptWaveform=Mock(return_value=False), PartialResult=Mock(return_value='{"partial": ""}'))
    vosk.Model, vosk.KaldiRecognizer, vosk.SetLogLevel = Mock(), Mock(return_value=rec), Mock()
    for name, mod in (("sounddevice", sd), ("livekit", livekit), ("vosk", vosk)):
        monkeypatch.setitem(sys.modules, name, mod)
    path = Path(__file__).resolve().parents[1] / "src/whisperkey/listener.py"
    spec = importlib.util.spec_from_file_location("whisperkey._test_listener_stall", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "streams", module.streams.__class__())
    monkeypatch.setattr(module, "time", types.SimpleNamespace(monotonic=lambda: now[0]))
    on_command = Mock(return_value=None)
    listener = module.Listener("fake-model", on_command)

    def wait_stop(timeout=None):
        waits.append(timeout)
        now[0] += timeout or 0.0
        if stop_on_wait:
            listener.stop()
        return bool(stopped)

    def get_step(timeout=None):
        if not queue_steps:
            listener.stop()
            return None
        kind, val = queue_steps.pop(0)
        if kind == "empty":
            now[0] += val
            raise queue.Empty
        if kind == "frame":
            now[0] += val
            return (now[0], np.zeros(module.FRAME, np.int16))
        val()
        return None

    listener._stop_event = types.SimpleNamespace(set=lambda: stopped.append(True), wait=wait_stop)
    listener._mic = types.SimpleNamespace(put_nowait=lambda _item: None, get=get_step)
    listener._running = True
    return types.SimpleNamespace(
        module=module, listener=listener, on_command=on_command, opened=opened, waits=waits,
        sd=sd, run=listener._run,
    )


def test_stream_stall_restarts_and_recovers_after_sleep_jump(monkeypatch):
    h = _stall_harness(monkeypatch, [("empty", 300.0), ("frame", 0.1)])
    h.run()
    assert len(h.opened) == 2 and len(h.waits) == 1
    assert h.opened[0].stop.call_count == 1 and h.opened[0].close.call_count == 1
    assert h.opened[1].close.call_count == 1 and len(h.listener._ring) == 1
    h.on_command.assert_not_called()


@pytest.mark.parametrize("fail_opens", [set(), {1}, {1, 2, 3}])
def test_stream_stall_reports_error_after_repeated_failures(monkeypatch, fail_opens):
    # An open that succeeds but delivers no blocks must also exhaust the budget.
    h = _stall_harness(monkeypatch, [("empty", 0.5)] * 41, fail_opens=fail_opens)
    h.run()
    assert h.listener._running is False
    assert len(h.waits) == 3 and 0 < h.waits[0] < h.waits[1] < h.waits[2]
    assert len(h.opened) == 4 - len(fail_opens)
    assert all(s.close.call_count == 1 for s in h.opened)
    h.on_command.assert_called_once_with("voice_error", "microphone stream stalled")


def test_stream_stall_stop_during_retry_exits_quietly(monkeypatch):
    h = _stall_harness(monkeypatch, [("empty", 0.5)] * 15, stop_on_wait=True)
    h.run()
    assert h.listener._running is False and len(h.opened) == 1
    assert len(h.waits) == 1
    h.opened[0].close.assert_called_once()
    h.on_command.assert_not_called()


def test_healthy_all_zero_input_does_not_restart(monkeypatch):
    h = _stall_harness(monkeypatch, ([("empty", 0.5)] * 4 + [("frame", 0.5)]) * 3)
    h.run()
    assert len(h.opened) == 1 and h.waits == []
    assert len(h.listener._ring) == 3 and h.listener._peak_rms == 0.0
    h.on_command.assert_not_called()


def test_stream_stall_restart_keeps_concurrent_dictation_open(monkeypatch):
    dictation = []

    def start_dictation():
        dictation.append(h.module.streams.record(h.sd, lambda _: 0, None)[0])
        h.listener.state = "dictating"

    steps = [("call", start_dictation), *[("empty", 0.5)] * 10, ("frame", 0.1)]
    h = _stall_harness(monkeypatch, steps)
    h.run()
    assert len(dictation) == 1 and dictation[0] in h.module.streams._open
    assert dictation[0].stop.call_count == 0 and dictation[0].close.call_count == 0
    h.sd._terminate.assert_not_called()
    assert len(h.opened) == 3 and h.opened[0].close.call_count == 1 and h.opened[2].close.call_count == 1
    assert len(h.waits) == 1
    h.on_command.assert_not_called()
