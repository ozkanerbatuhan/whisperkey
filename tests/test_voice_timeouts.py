import importlib.util
import queue
import sys
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from whisperkey.config import Config  # noqa: E402
from whisperkey.history import History  # noqa: E402
from whisperkey.states import Mode, PttMachine  # noqa: E402
from whisperkey.ui import theme as T  # noqa: E402


@pytest.fixture
def dictation(monkeypatch):
    # Exercise the real app callbacks without importing platform-specific dependencies.
    for name in ("tkinter", "whisperkey.audio", "whisperkey.listener",
                 "whisperkey.platform.console", "whisperkey.platform.paster",
                 "whisperkey.sounds", "whisperkey.speaker",
                 "whisperkey.ui.onboarding", "whisperkey.ui.overlay", "whisperkey.ui.panel",
                 "whisperkey.ui.settings", "whisperkey.ui.tray"):
        monkeypatch.setitem(sys.modules, name, Mock())
    path = Path(__file__).resolve().parents[1] / "src" / "whisperkey" / "app.py"
    spec = importlib.util.spec_from_file_location("whisperkey._test_app", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    for name in ("paste", "clip_only", "console", "send_keys"):
        monkeypatch.setattr(module, name, Mock())

    clock = SimpleNamespace(now=100.0)
    monkeypatch.setattr(module, "time", SimpleNamespace(monotonic=lambda: clock.now,
                                                       time=lambda: clock.now))
    app = module.App.__new__(module.App)
    app.cfg = Config(copy_modifier="")
    app.history = History(app.cfg.history_size)
    app.machine = PttMachine()
    app.recorder = Mock(active=False, samplerate=app.cfg.samplerate, device=app.cfg.input_device)
    app._recording_lock = threading.RLock()
    for name in ("numpy", "sounddevice"):
        monkeypatch.setitem(sys.modules, name, Mock())
    listener_path = path.with_name("listener.py")
    listener_spec = importlib.util.spec_from_file_location(
        "whisperkey._test_listener", listener_path)
    listener_module = importlib.util.module_from_spec(listener_spec)
    listener_spec.loader.exec_module(listener_module)
    monkeypatch.setattr(listener_module, "time", module.time)
    app.listener = listener_module.Listener("", app._on_voice)
    app.listener.last_speech = 99.0
    app._tts_engine = app.cfg.tts_engine
    app.speaker = SimpleNamespace(state="idle", configure=Mock())
    app.engine = Mock()
    app.jobs = queue.Queue()
    app._shortcuts = queue.SimpleQueue()
    app._mic_failed_at = 0.0
    app._key_limit_reached = False
    app._copy_only = app._translate = False
    app._quitting = False
    app._voice_dictation = app._voice_send = False
    app._beep = Mock()
    app._show = Mock()
    app._hide = Mock()
    audio = [0.1] * app.cfg.samplerate

    def start():
        clock.now += 10.0  # opening the microphone may take time
        app.recorder.started_at = clock.now
        app.recorder.active = True

    def cancel():
        app.recorder.active = False

    def stop():
        cancel()
        return audio

    app.recorder.start.side_effect = start
    app.recorder.cancel.side_effect = cancel
    app.recorder.stop.side_effect = stop
    return app, clock, audio


@pytest.fixture
def settings(dictation):
    app, _, _ = dictation
    app.overlay = Mock()
    app.sounds = Mock()
    app.tray = Mock()
    app.panel = Mock(visible=False)
    app._sync_voice = Mock()
    app._hide = Mock()
    return app


@pytest.mark.parametrize("change", ["unrelated", "input_device", "samplerate"])
def test_save_during_hands_free_recording(settings, dictation, change):
    app = settings
    _, clock, audio = dictation
    original = app.recorder
    original.start.side_effect = lambda: setattr(original, "active", True)
    app._on_down()
    clock.now += 0.1
    app._on_up()
    drain_shortcuts(app)
    if change == "input_device":
        app.cfg.input_device = "USB mic"
    elif change == "samplerate":
        # At the new rate this one-second recording would look too short.
        app.cfg.samplerate = 48000
    else:
        app.cfg.beep = not app.cfg.beep
    app.apply_settings(reload_model=False, rebind=False)
    assert app.recorder is original
    assert original.active
    app._on_down()
    drain_shortcuts(app)
    original.stop.assert_called_once_with()
    assert not original.active
    assert app.jobs.get_nowait() == (audio, False, False, False, False)
    assert (app.recorder is original) == (change == "unrelated")


def test_apply_settings_shrinks_transcript_history(settings):
    app = settings
    for n in range(4):
        app.history.add(f"line {n}")
    app.cfg.history_size = 1
    app.apply_settings(False, False)
    assert [entry.text for entry in app.history.entries()] == ["line 3"]


def test_idle_save_only_replaces_recorder_for_new_input(settings):
    app = settings
    original = app.recorder
    app.apply_settings(False, False)
    assert app.recorder is original
    app.cfg.input_device = "USB mic"
    app.apply_settings(False, False)
    assert app.recorder is not original


def test_cancel_after_multiple_saves_applies_latest_input(settings):
    app = settings
    original = app.recorder
    factory = sys.modules["whisperkey.audio"].Recorder
    app._on_down()
    drain_shortcuts(app)
    for mic in ("USB mic", "Headset"):
        app.cfg.input_device = mic
        app.apply_settings(False, False)
    factory.assert_not_called()
    app._on_cancel()
    original.cancel.assert_called_once_with()
    factory.assert_called_once_with(app.cfg.samplerate, "Headset")
    assert app.jobs.empty()


@pytest.mark.parametrize("timeout,max_duration", [(8.0, 300.0), (5.0, 300.0), (8.0, 3.0)])
def test_no_speech_cancels_after_microphone_opens(dictation, timeout, max_duration):
    app, clock, _ = dictation
    assert app.cfg.voice_start_timeout == 8.0
    assert app.cfg.voice_max_duration == 300.0
    app.cfg.voice_start_timeout = timeout
    app.cfg.voice_max_duration = max_duration
    app._on_voice("dictate", "listen")
    clock.now += min(timeout, max_duration) - 0.01
    app._tick_voice()
    assert app.recorder.active

    clock.now += 0.01
    app._tick_voice()
    app.recorder.cancel.assert_called_once()
    app.recorder.stop.assert_not_called()
    assert app.jobs.empty()
    assert not app.machine.recording
    assert not app._voice_dictation


@pytest.mark.parametrize("duration", [300.0, 12.0])
def test_continuous_speech_finishes_at_max_duration(dictation, duration):
    app, clock, audio = dictation
    app.cfg.voice_max_duration = duration
    app._on_voice("dictate", "listen")
    for _ in range(int(duration) - 1):
        clock.now += 1.0
        app.listener.last_speech = app.listener.last_confirmed_speech = clock.now
        app._tick_voice()
        assert app.recorder.active

    clock.now += 1.0
    app.listener.last_speech = app.listener.last_confirmed_speech = clock.now
    app._tick_voice()
    app.recorder.stop.assert_called_once()
    app.recorder.cancel.assert_not_called()
    app._show.assert_called_with("time limit, sending", T.AMBER, busy=True)
    assert app.jobs.get_nowait() == (audio, False, True, False, False)
    assert not app.machine.recording


def test_silence_still_finishes_spoken_dictation(dictation):
    app, clock, audio = dictation
    app._on_voice("dictate", "listen")
    clock.now += 3.0
    app.listener.last_speech = app.listener.last_confirmed_speech = clock.now
    app._tick_voice()
    clock.now += 2.5
    app._tick_voice()
    assert app.recorder.active

    clock.now += 0.01
    app._tick_voice()
    app.recorder.stop.assert_called_once()
    assert app.jobs.get_nowait() == (audio, False, True, False, False)


def test_short_loud_frame_still_extends_silence_after_speech(dictation):
    app, clock, audio = dictation
    app._on_voice("dictate", "listen")
    clock.now += 3.0
    for _ in range(15):
        clock.now += 0.01
        app.listener._track_speech(1000.0, clock.now)
    app.listener._track_speech(0.0, clock.now)
    clock.now += 2.0
    app.listener._track_speech(1000.0, clock.now)
    app.listener._track_speech(0.0, clock.now)
    clock.now += 1.0
    app._tick_voice()
    assert app.recorder.active
    clock.now += 1.51
    app._tick_voice()
    assert app.jobs.get_nowait() == (audio, False, True, False, False)


def drain_shortcuts(app):
    app._shortcuts.put(None)
    app._shortcut_worker()


@pytest.fixture
def mic(dictation):
    app, clock, audio = dictation
    # Run the real UI queue and worker, with no Tk, audio device or clipboard.
    del app._show
    app.ui_q = queue.Queue()
    app.root, app.tray, app.panel = Mock(), Mock(), Mock()
    app.overlay = Mock(reading=False)
    app.recorder.configure_mock(using_default=False, receiving=False, last_block_at=0.0, level=0.0)
    app._failed_job = None
    app._paste = Mock(return_value=True)
    app._deliver_to_session = Mock(return_value=(True, "typed"))
    return app, clock, audio


@pytest.mark.parametrize("voice", [False, True])
def test_mic_stops_and_partial_audio_is_delivered_once(mic, voice):
    app, clock, audio = mic
    del audio[1600:]  # shorter than min_duration, but not an accidental tap
    if voice:
        assert app._on_voice("dictate", "listen")
    else:
        app.listener = None
        app._press(clock.now, False)
    clock.now += 3
    app.recorder.receiving = True
    app.recorder.last_block_at = clock.now
    app.recorder.level = 0.8
    app._pump()
    app.overlay.set_level.assert_called_with(0.8)

    app.recorder.receiving = False
    clock.now += 1.5
    app._pump()
    assert not app.machine.recording and not app.recorder.active
    assert not app._voice_dictation
    if voice:
        assert app.listener.state == "idle"
    app.recorder.cancel.assert_not_called()
    app.recorder.stop.assert_called_once_with()
    app._beep.assert_has_calls([call("start"), call("fail")])

    # Even an immediate result must not replace the warning before it is painted.
    app._engine_state("loading", "warming up")
    app.engine.transcribe.return_value = SimpleNamespace(
        text="captured words", language="en", audio_sec=0.1, elapsed=0.01)
    app.jobs.put((None, False, False, False, False))
    app._worker()
    app._pump()
    app._pump()
    app.engine.transcribe.assert_called_once_with(audio)
    if voice:
        app._deliver_to_session.assert_called_once_with("captured words", False)
        app._paste.assert_not_called()
    else:
        app._paste.assert_called_once_with("captured words", app.cfg.paste_keys,
                                           app.cfg.restore_clipboard)
    assert app._beep.call_args_list == [call("start"), call("fail")]
    app.overlay.show.assert_called_with("mic stopped - ending missing", T.FAIL, 2500, False)


def test_mic_never_starts_and_held_key_waits_for_release(mic):
    app, clock, audio = mic
    audio.clear()
    app.cfg.overlay = False
    app._on_down()
    drain_shortcuts(app)
    clock.now += 1.5
    app._pump()
    app._pump()
    app.tray.set_tooltip.assert_called_with("mic stopped - no audio")
    app.overlay.show.assert_not_called()
    app._on_down()  # auto-repeat
    app._on_up()
    drain_shortcuts(app)
    app.recorder.start.assert_called_once_with()
    app.recorder.stop.assert_called_once_with()
    assert not app.machine.recording and app.jobs.empty()
    assert app._beep.call_args_list == [call("start"), call("fail")]
    app._on_down()
    drain_shortcuts(app)
    assert app.recorder.active


def test_late_first_block_and_short_gap_recover(mic):
    app, clock, audio = mic
    app._press(clock.now, False)
    clock.now += 1.4  # after the fake device spent ten seconds opening
    app._pump()
    assert app.recorder.active
    for _ in range(2):
        app.recorder.receiving = True
        app.recorder.last_block_at = clock.now
        app._pump()
        clock.now += 1.4
        app.recorder.receiving = False
        app._pump()
        assert app.recorder.active
    app.recorder.receiving = True
    app._release(clock.now)
    assert app._beep.call_args_list == [call("start"), call("stop")]
    assert app.jobs.get_nowait() == (audio, False, False, False, False)


def test_tap_keeps_key_timing_despite_slow_mic_start(dictation):
    app, clock, _ = dictation
    app._on_down()
    clock.now += 0.1
    app._on_up()
    app.recorder.start.assert_not_called()
    drain_shortcuts(app)
    assert app.machine.mode is Mode.TOGGLE
    assert app.recorder.active
    app.recorder.stop.assert_not_called()


def test_held_key_does_not_retry_after_a_slow_mic_failure(dictation, monkeypatch):
    app, clock, _ = dictation
    app._fail = Mock()
    # the audio module is a mock here, so give `except MicError` a real class
    monkeypatch.setitem(app._start.__func__.__globals__, "MicError", OSError)

    def fail_slowly():
        clock.now += 0.5
        raise OSError("unplugged")

    app.recorder.start.side_effect = fail_slowly
    for _ in range(10):  # auto-repeat while the first attempt is still running
        app._on_down()
        clock.now += 0.03
    app._on_up()
    drain_shortcuts(app)
    app.recorder.start.assert_called_once_with()
    app._fail.assert_called_once()
    clock.now += 1.0
    app._on_down()       # a new press tries again
    drain_shortcuts(app)
    assert app.recorder.start.call_count == 2


@pytest.mark.parametrize("action", ["done", "send"])
def test_voice_command_stops_hotkey_recording(dictation, action):
    app, clock, audio = dictation
    app._on_down()
    drain_shortcuts(app)
    clock.now += 1.0
    app._on_voice(action, f"Sam {action}")
    assert app.jobs.get_nowait() == (audio, False, False, action == "send", True)


def test_hotkey_recording_ignores_voice_timeouts(dictation):
    app, clock, audio = dictation
    app._on_voice("dictate", "listen")
    app._on_cancel()
    app._on_down()
    drain_shortcuts(app)
    clock.now += app.cfg.voice_max_duration + 1.0
    app._tick_voice()
    assert app.recorder.active
    app._on_up()
    assert app.recorder.active
    drain_shortcuts(app)
    assert app.jobs.get_nowait() == (audio, False, False, False, False)


@pytest.mark.parametrize("voice_enabled", [False, True])
@pytest.mark.parametrize("copy_only", [False, True])
def test_key_duration_limit_sends_recorded_audio(dictation, voice_enabled, copy_only):
    app, clock, audio = dictation
    app.cfg.max_duration = 12.0
    if not voice_enabled:
        app.listener = None
    pressed_at = clock.now
    app._press(pressed_at, copy_only)
    app._release(pressed_at + 0.1)
    assert app.machine.mode is Mode.TOGGLE

    # Opening the fake microphone took ten seconds; only recording time counts.
    clock.now = app.recorder.started_at + 11.99
    app._tick_voice()
    assert app.recorder.active
    assert app.jobs.empty()

    clock.now = app.recorder.started_at + 12.0
    app._tick_voice()
    assert not app.recorder.active
    assert not app.machine.recording
    app.recorder.stop.assert_called_once_with()
    app.recorder.cancel.assert_not_called()
    app._show.assert_called_with("time limit, sending", T.AMBER, busy=True)
    assert app.jobs.get_nowait() == (audio, copy_only, False, False, False)
    app._tick_voice()
    assert app.jobs.empty()
    app.recorder.stop.assert_called_once_with()
    if voice_enabled:
        assert app.listener.state == "idle"


def test_key_duration_limit_is_disabled_by_default(dictation):
    app, clock, _ = dictation
    assert app.cfg.max_duration == 0
    app.listener = None
    app._on_down()
    drain_shortcuts(app)
    clock.now += 3600
    app._tick_voice()
    assert app.recorder.active
    app.recorder.stop.assert_not_called()


@pytest.mark.parametrize("at_limit, sample_count, should_queue", [
    (True, 1600, True),
    (True, 0, False),
    (False, 1600, False),
])
def test_short_key_recording_is_preserved_at_limit(dictation, at_limit, sample_count, should_queue):
    app, clock, _ = dictation
    app.cfg.max_duration = 0.1
    app.listener = None
    audio = [0.1] * sample_count

    def stop():
        app.recorder.active = False
        return audio

    app.recorder.stop.side_effect = stop
    app._on_down()
    drain_shortcuts(app)
    clock.now += 0.11
    if at_limit:
        app._tick_voice()
    else:
        app._on_up()
        drain_shortcuts(app)
    app.recorder.stop.assert_called_once_with()
    if should_queue:
        assert app.jobs.get_nowait() == (audio, False, False, False, False)
        app._hide.assert_not_called()
    else:
        assert app.jobs.empty()
        app._hide.assert_called_once_with()


def test_key_duration_limit_does_not_override_voice_limit(dictation):
    app, clock, audio = dictation
    app.cfg.max_duration = 1.0
    app.cfg.voice_max_duration = 12.0
    app._on_voice("dictate", "listen")
    clock.now = app.recorder.started_at + 2.0
    app.listener.last_speech = app.listener.last_confirmed_speech = clock.now
    app._tick_voice()
    assert app.recorder.active
    clock.now = app.recorder.started_at + 12.0
    app.listener.last_speech = app.listener.last_confirmed_speech = clock.now
    app._tick_voice()
    assert app.jobs.get_nowait() == (audio, False, True, False, False)


def test_key_duration_limit_does_not_send_cancelled_audio(dictation):
    app, clock, _ = dictation
    app.cfg.max_duration = 12.0
    app.listener = None
    app._on_down()
    drain_shortcuts(app)
    app._on_cancel()
    clock.now += 12.0
    app._tick_voice()
    app.recorder.cancel.assert_called_once_with()
    app.recorder.stop.assert_not_called()
    assert app.jobs.empty()


def test_held_key_cannot_restart_after_duration_limit_until_released(dictation):
    app, clock, audio = dictation
    app.cfg.max_duration = 12.0
    app.listener = None
    app._on_down()
    drain_shortcuts(app)
    clock.now += 12.0
    app._tick_voice()
    assert app.jobs.get_nowait() == (audio, False, False, False, False)
    for _ in range(3):
        app._on_down()
    drain_shortcuts(app)
    app.recorder.start.assert_called_once_with()
    assert not app.recorder.active
    app._on_up()
    drain_shortcuts(app)
    app.recorder.stop.assert_called_once_with()
    assert app.jobs.empty()
    app._on_down()
    drain_shortcuts(app)
    assert app.recorder.active
    assert app.recorder.start.call_count == 2


def test_next_tap_recording_gets_a_fresh_duration_limit(dictation):
    app, clock, _ = dictation
    app.cfg.max_duration = 12.0
    app.listener = None
    for expected_stops in (1, 2):
        app._on_down()
        clock.now += 0.1
        app._on_up()
        drain_shortcuts(app)
        clock.now = app.recorder.started_at + 11.99
        app._tick_voice()
        assert app.recorder.active
        clock.now = app.recorder.started_at + 12.0
        app._tick_voice()
        assert not app.recorder.active
        assert app.recorder.stop.call_count == expected_stops
    assert app.jobs.qsize() == 2


def test_disabling_voice_commands_cancels_spoken_dictation(dictation):
    app, _, _ = dictation
    app._on_voice("dictate", "listen")
    app.listener = None
    app._tick_voice()
    app.recorder.cancel.assert_called_once()
    assert app.jobs.empty()

def test_stream_start_delay_does_not_consume_timeout(dictation, monkeypatch):
    app, clock, _ = dictation

    path = Path(__file__).resolve().parents[1] / "src" / "whisperkey" / "audio.py"
    spec = importlib.util.spec_from_file_location("whisperkey._test_audio", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "time", SimpleNamespace(monotonic=lambda: clock.now))
    recorder = module.Recorder()
    stream = Mock()

    def open_stream(**kwargs):
        clock.now += 10.0
        return stream

    def activate_stream():
        clock.now += 10.0

    module.sd.InputStream.side_effect = open_stream
    stream.start.side_effect = activate_stream

    def start():
        recorder.start()
        app.recorder.started_at = recorder.started_at
        app.recorder.active = recorder.active

    app.recorder.start.side_effect = start
    app._on_voice("dictate", "listen")
    clock.now += app.cfg.voice_start_timeout - 0.01
    app._tick_voice()
    assert app.recorder.active
    clock.now += 0.02
    app._tick_voice()
    app.recorder.cancel.assert_called_once()
    app.recorder.stop.assert_not_called()
    assert app.jobs.empty()


@pytest.mark.parametrize("queued", [False, True])
@pytest.mark.parametrize("post_start_frames", [14, 15])
def test_only_recorded_frames_count_toward_speech_onset(dictation, queued, post_start_frames):
    app, clock, audio = dictation
    before = [clock.now + i * 0.01 for i in range(14)]
    clock.now = before[-1]
    if not queued:
        for captured_at in before:
            app.listener._track_speech(1000.0, captured_at)

    app._on_voice("dictate", "listen")
    if queued:
        for captured_at in before:
            app.listener._track_speech(1000.0, captured_at)
    for _ in range(post_start_frames):
        clock.now += 0.01
        app.listener._track_speech(1000.0, clock.now)

    clock.now = app.recorder.started_at + app.cfg.voice_start_timeout
    app._tick_voice()
    if post_start_frames == 15:
        assert app.jobs.get_nowait() == (audio, False, True, False, False)
        app.recorder.cancel.assert_not_called()
    else:
        app.recorder.cancel.assert_called_once()
        app.recorder.stop.assert_not_called()
        assert app.jobs.empty()


def test_start_beep_and_isolated_noise_do_not_count_as_speech(dictation):
    app, clock, _ = dictation
    app._on_voice("dictate", "listen")
    for _ in range(9):  # the shipped start tone lasts 90 ms
        clock.now += 0.01
        app.listener._track_speech(1000.0, clock.now)
    app.listener._track_speech(0.0, clock.now)
    clock.now += 1.0
    app.listener._track_speech(1000.0, clock.now)
    app.listener._track_speech(0.0, clock.now)

    clock.now = app.recorder.started_at + app.cfg.voice_start_timeout
    app._tick_voice()
    app.recorder.cancel.assert_called_once()
    app.recorder.stop.assert_not_called()
    assert app.jobs.empty()


def test_cancel_while_stream_is_opening(dictation):
    app, _, _ = dictation
    opening = threading.Event()
    release = threading.Event()
    cancelling = threading.Event()
    lock = app._recording_lock

    class ObservedLock:
        def __enter__(self):
            if threading.current_thread() is cancel_thread:
                cancelling.set()
            lock.acquire()

        def __exit__(self, *args):
            lock.release()

    app._recording_lock = ObservedLock()
    start = app.recorder.start.side_effect

    def delayed_start():
        opening.set()
        assert release.wait(2)
        start()

    def cancel():
        app._on_cancel()

    app.recorder.start.side_effect = delayed_start
    voice_thread = threading.Thread(target=app._on_voice, args=("dictate", "listen"))
    cancel_thread = threading.Thread(target=cancel)
    voice_thread.start()
    try:
        assert opening.wait(2)
        cancel_thread.start()
        assert cancelling.wait(2)
    finally:
        release.set()
        voice_thread.join(2)
        cancel_thread.join(2)
    assert not voice_thread.is_alive()
    assert not cancel_thread.is_alive()
    app.recorder.cancel.assert_called_once()
    assert not app.recorder.active
    assert not app.machine.recording
    assert not app._voice_dictation
    assert app.jobs.empty()


@pytest.mark.parametrize("talk,modifier,held,copy,translate", [
    ("f9", "", {"shift"}, False, False),
    ("f9", "Left Alt", {"alt"}, False, True),
    ("alt+f9", "alt", {"alt"}, False, False),
    ("f9", "Right Ctrl", {"ctrl"}, True, False),
    ("f9", "alt", {"ctrl", "alt"}, True, True),
])
def test_translate_modifier_at_key_down(dictation, monkeypatch, talk, modifier, held, copy, translate):
    app, clock, audio = dictation
    app.cfg.model = "medium"
    app.cfg.hotkey, app.cfg.copy_modifier, app.cfg.translate_modifier = talk, "ctrl", modifier
    pressed = set(held)
    monkeypatch.setattr("whisperkey.hotkeys.Hotkeys.modifier_held", pressed.__contains__)
    app._on_down()
    pressed.clear()  # release before the microphone opens
    clock.now += 1.0
    app._on_up()
    drain_shortcuts(app)
    recording, copy_only, *_ = app.jobs.get_nowait()
    assert copy_only is copy
    assert (recording.samples if translate else recording) is audio


def test_translate_survives_toggle_and_timeout_then_resets(dictation):
    app, clock, audio = dictation
    app.cfg.model, app.cfg.max_duration = "medium", 5.0
    app.recorder.using_default = False
    pressed = clock.now
    app._press(pressed, False, translate=True)
    assert app._show.call_args.args[0] == "translate"
    app._release(pressed + 0.1)
    assert app.machine.mode is Mode.TOGGLE
    assert "translate" in app._show.call_args.args[0]
    clock.now = app.recorder.started_at + 5.0
    app._tick_voice()
    assert app.jobs.get_nowait()[0].samples is audio

    app.recorder.using_default = True
    app._press(clock.now, False, translate=True)
    label = app._show.call_args.args[0]
    assert "translate" in label and "default" in label
    app._on_cancel()
    app._press(clock.now, False)
    app._release(clock.now)
    assert app.jobs.get_nowait() == (audio, False, False, False, False)


def test_translate_rejects_turbo_before_recording_and_ignores_auto_repeat(dictation):
    from whisperkey.engine import translate_model_error

    app, clock, audio = dictation
    app.cfg.model = "large-v3-turbo"
    app.tray, app._ui = Mock(), Mock()
    app.speaker = SimpleNamespace(state="playing", pause=Mock())
    app._press(clock.now, False, translate=True)
    app._press(clock.now + 0.03, False)
    app._release(clock.now + 0.1)
    app.recorder.start.assert_not_called()
    app.engine.start_async.assert_not_called()
    app.speaker.pause.assert_not_called()
    app._ui.assert_called_once_with(app.tray.notify, translate_model_error(app.cfg.model))
    assert "translate" in app._show.call_args.args[0]
    assert app.machine.mode is Mode.IDLE and app.jobs.empty()

    app.speaker.state = "idle"
    clock.now += 1.0
    app._press(clock.now, False)
    app._release(clock.now)
    assert app.jobs.get_nowait() == (audio, False, False, False, False)
