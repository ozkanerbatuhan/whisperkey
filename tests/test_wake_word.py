import importlib.util
import json
import sys
import time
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
    ("hey whisper", "[unk] hey whisper [unk]", "idle", True),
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
    monkeypatch.setattr(listener_class, "warm_command_model", Mock())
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
    ("Hey, wisper! Write a note.", "Write a note."),
    ("Whisper, an email", "an email"),
    ("Hey whisper send it", "send it"),
    ("Hey, wisper! hello", "hello"),
    ("Good morning.", "Good morning."),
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


@pytest.mark.parametrize("heard, expected", [
    ("Hey whisper, hello.", "hello."),
    ("Whisper, an email", "an email"),
    ("Hey whisper send it", "send it"),
    ("Hey, wisper! hello", "hello"),
])
def test_worker_strips_only_wake_jobs(recording_app, app_module, heard, expected):
    import queue

    app, _ = recording_app
    app.jobs = queue.Queue()
    app.cfg.voice_target = ""
    app.engine = Mock()
    for wake in ("hey whisper", ""):
        app.jobs.put((object(), False, bool(wake), False, wake))
    app.jobs.put((None, False, False, False, ""))
    app.engine.transcribe.side_effect = [
        Mock(text=heard, language="en", audio_sec=1.0, elapsed=1.0),
        Mock(text=heard, language="en", audio_sec=1.0, elapsed=1.0),
    ]
    app._worker()
    assert [call.args[0] for call in app_module.paste.call_args_list] == [
        expected, heard,
    ]


@pytest.mark.parametrize("heard, accepted", [
    ("Hey, wisper!", True),
    ("heywhisper", True),
    ("whisper", True),
    ("please hey whis per now", True),
    ("what do you think hey whisper", True),
    ("good morning today", False),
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


@pytest.mark.parametrize("heard", ["heywhisper", "please hey whis per now"])
def test_wake_verification_ignores_word_boundaries(heard):
    from whisperkey.commands import phrase_similarity

    assert phrase_similarity("hey whisper", heard, "en") == 1.0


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


def test_cold_verification_does_not_consume_initial_timeout(recording_app):
    from concurrent.futures import Future

    app, clock = recording_app
    listener = app.listener
    future = Future()
    listener.wake_started = 100.0
    listener._wake_check = (future, "hey whisper")
    listener._wake_buffer = []
    clock.return_value = 120.0
    future.set_result("hey whisper")
    assert listener._listen_for_wake(None, b"audio")
    app._tick_voice()
    app.recorder.cancel.assert_not_called()
    clock.return_value = 128.0
    app._tick_voice()
    app.recorder.cancel.assert_called_once()


def test_command_device_follows_wake_setting(recording_app):
    app, _ = recording_app
    app.cfg.voice = True
    app.cfg.voice_name = "iris"
    app.recorder.device = 5
    app._sync_voice()
    assert app.listener.device == 5
    app.cfg.wake_word["enabled"] = False
    app._sync_voice()
    assert app.listener.device is None
    app.recorder.device = 7
    listener = app.listener
    app._sync_voice()
    assert app.listener is listener
    app.cfg.wake_word["enabled"] = True
    app._sync_voice()
    assert app.listener.device == 7


def test_wake_language_and_custom_strip_threshold():
    from whisperkey import commands

    assert commands.norm("Iris", "en") == "iris"
    assert commands.norm("IŞIK", "tr") == "ışık"
    assert commands.defaults("Iris", "en")["dictate"] == ["iris listen"]
    assert commands.strip_head("Hey, wisper! Hello.", "hey whisper", 0.6) == "Hello."
    assert commands.strip_head("Hey, wisper! Hello.", "hey whisper", 1.0) == "Hey, wisper! Hello."


def test_rejected_checks_have_separate_rolling_limit(recording_app):
    from concurrent.futures import wait

    app, clock = recording_app
    verify = Mock(return_value="zzz")
    listener = app.listener
    listener.verify_wake = verify
    listener._log = Mock()
    app.tray = Mock()
    app._ui = Mock(side_effect=lambda fn, *args: fn(*args))
    recognizer = Mock()
    recognizer.AcceptWaveform.return_value = True
    recognizer.Result.return_value = '{"text": "hey whisper"}'
    for cycle, at in enumerate((100.0, 700.0), start=1):
        clock.return_value = at
        app.tray.notify.reset_mock()
        for _ in range(12):
            assert not listener._listen_for_wake(recognizer, b"audio")
            assert wait([listener._wake_check[0]], timeout=2).done
            assert not listener._listen_for_wake(recognizer, b"audio")
        assert not listener._wakes
        listener._log.reset_mock()
        for _ in range(2):
            assert not listener._listen_for_wake(recognizer, b"audio")
            assert listener._wake_check is None
        assert verify.call_count == cycle * 12
        listener._log.assert_called_once_with("wake_check_limit", "hey whisper")
        app.tray.notify.assert_called_once_with("Wake word paused: too many verification attempts")


@pytest.mark.parametrize("voice, checking, state, text, allowed", [
    (False, False, "idle", "dayı dinle", False),
    (True, False, "idle", "dayı dinle", True),
    (False, False, "dictating", "dayı tamam", True),
    (True, True, "idle", "dayı dinle", False),
])
def test_listener_run_routes_audio_and_gates_commands(
        listener_class, monkeypatch, voice, checking, state, text, allowed):
    from concurrent.futures import Future

    from whisperkey import commands

    monkeypatch.setattr(commands, "WAKE", {"dayı dinle": "dictate"})
    monkeypatch.setattr(commands, "DICTATING", {"dayı tamam": "done"})
    listener = listener_class("model", Mock(), voice_commands=voice)
    listener.state = state
    listener.wake_recorder = Mock(active=True)
    listener._running = True
    if checking:
        listener._wake_check = (Future(), "hey whisper")
        listener._wake_buffer = []
        listener.wake_started = time.monotonic()
    module = sys.modules["numpy"]
    pcm = MagicMock()
    module.frombuffer.return_value = pcm
    module.sqrt.return_value = 0
    mic = MagicMock()
    mic.__len__.return_value = 160

    def get(**kwargs):
        listener._running = False
        return mic

    listener._mic = Mock()
    listener._mic.get.side_effect = get
    free, gram = Mock(), Mock()
    free.AcceptWaveform.return_value = True
    free.Result.return_value = '{"text": ""}'
    gram.AcceptWaveform.return_value = True
    gram.Result.return_value = json.dumps({"text": text})
    vosk = Mock()
    vosk.KaldiRecognizer.side_effect = [free, gram]
    monkeypatch.setitem(sys.modules, "vosk", vosk)
    rtc = Mock()
    rtc.AudioFrame.return_value.data.cast.return_value = b"audio"
    monkeypatch.setitem(sys.modules, "livekit", Mock(rtc=rtc))
    monkeypatch.setitem(listener._run.__func__.__globals__, "CHUNK", 1)
    listener._decide = Mock()
    listener._run()
    listener.wake_recorder.feed_wake_audio.assert_called_once_with(pcm)
    gram.Result.assert_called_once()
    assert listener._decide.called is allowed
    listener._stream.close.assert_called_once()


def test_buffered_recorder_collects_preroll_and_live_audio(monkeypatch):
    np = MagicMock()
    sd = Mock()
    monkeypatch.setitem(sys.modules, "numpy", np)
    monkeypatch.setitem(sys.modules, "sounddevice", sd)
    path = Path(__file__).resolve().parents[1] / "src/whisperkey/audio.py"
    spec = importlib.util.spec_from_file_location("whisperkey.audio", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    recorder = module.Recorder()
    pre, live, combined = MagicMock(), MagicMock(), MagicMock()
    np.concatenate.side_effect = [combined, MagicMock()]
    np.sqrt.return_value = 0.1
    np.log10.return_value = -1.0
    recorder.start_buffered([pre])
    recorder.feed_wake_audio(live)
    assert recorder.active
    assert recorder.level > 0
    blocks = [pcm.astype.return_value.__truediv__.return_value.reshape.return_value
              for pcm in (combined, live)]
    assert recorder._frames == blocks
    combined.astype.assert_called_once_with(np.float32)
    live.astype.assert_called_once_with(np.float32)
    recorder.stop()
    np.concatenate.assert_called_with(blocks, axis=0)
    assert not recorder.active
    recorder.feed_wake_audio(live)
    assert not recorder._frames
    sd.InputStream.assert_not_called()
