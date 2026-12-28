import importlib.util
import queue
import sys
import threading
from pathlib import Path
from types import MethodType, SimpleNamespace
from unittest.mock import Mock, call

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import whisperkey  # noqa: E402
from whisperkey import output  # noqa: E402
from whisperkey.config import Config  # noqa: E402
from whisperkey.history import History  # noqa: E402


@pytest.fixture
def app_module(monkeypatch):
    # Exercise the worker without loading Windows, audio or GUI dependencies.
    for name in ("tkinter", "whisperkey.audio", "whisperkey.engine_proc", "whisperkey.listener",
                 "whisperkey.platform.console", "whisperkey.platform.paster",
                 "whisperkey.sounds", "whisperkey.speaker", "whisperkey.ui.theme",
                 "whisperkey.ui.onboarding", "whisperkey.ui.overlay", "whisperkey.ui.panel",
                 "whisperkey.ui.settings", "whisperkey.ui.tray"):
        monkeypatch.setitem(sys.modules, name, Mock())
    spec = importlib.util.spec_from_file_location(
        "whisperkey._test_app", Path(whisperkey.__file__).with_name("app.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "time", Mock(monotonic=Mock(return_value=100.0)))
    for name in ("paste", "clip_only", "console", "send_keys"):
        monkeypatch.setattr(module, name, Mock())
    return module


@pytest.fixture
def app(app_module):
    instance = app_module.App.__new__(app_module.App)
    instance.cfg = Config(output_target="claude", voice_target="session")
    instance.last_text = ""
    instance._voice_ended = 99.0
    instance._typed_pid = None
    instance._typed_at = 0.0
    instance._send_pending = False
    instance.listener = None
    instance.engine = Mock()
    instance.engine.transcribe.return_value = SimpleNamespace(
        text="hello", language="en", audio_sec=1.0, elapsed=0.1)
    instance.jobs = queue.Queue()
    instance._beep = Mock()
    instance._show = Mock()
    instance._fail = Mock()
    instance.history = History(instance.cfg.history_size)
    instance._failed_job = None
    instance._copy_only = instance._translate = False
    instance._failed_token = 0
    instance.recorder = SimpleNamespace(active=False)
    instance.overlay = Mock()
    instance.panel = Mock()
    instance.tray = Mock()
    instance._ui = Mock()
    return instance


def test_download_overlay(app, app_module):
    app.recorder = SimpleNamespace(active=False)
    app._job_waiting = True
    app._engine_state("downloading", "downloading model 12 MB")
    app._show.assert_called_once_with("downloading model 12 MB", app_module.T.AMBER, busy=True)
    app._engine_state("download_error", "model download failed - disk full")
    app._show.assert_called_with("model download failed - disk full", app_module.T.FAIL, 5000)


def test_engine_states_keep_the_recording_overlay(app):
    app.recorder = SimpleNamespace(active=True)
    app._engine_state("downloading", "downloading model 12 MB")
    app._engine_state("loading", "warming up")
    app._engine_state("download_error", "model download failed - check network")
    app._show.assert_not_called()


def test_engine_states_do_not_stay_after_a_cancelled_recording(app, app_module):
    app.recorder = SimpleNamespace(active=False)
    app._engine_state("downloading", "downloading model 12 MB")
    app._show.assert_called_once_with("downloading model 12 MB", app_module.T.AMBER, 3000, busy=True)
    app._engine_state("loading", "warming up")
    app._show.assert_called_once()


def test_job_waits_only_until_the_engine_answers(app):
    app._job_waiting = True
    waiting = []
    reply = app.engine.transcribe.return_value
    app.engine.transcribe.side_effect = lambda audio: waiting.append(app._job_waiting) or reply
    run_worker(app)
    assert waiting == [True]
    assert app._job_waiting is False


def test_recording_overlay_clears_missing_mic_warning(app):
    app.recorder = SimpleNamespace(using_default=True)
    app._show_recording("listening")
    assert app._show.call_args.args[0] == "mic missing - using default"
    app.recorder.using_default = False
    app._show_recording("listening")
    assert app._show.call_args.args[0] == "listening"


@pytest.mark.parametrize("overlay", [True, False])
def test_status_returns_to_ready_after_hide_after(app_module, app, overlay):
    T = app_module.T
    app.cfg.overlay = overlay
    app.root = Mock()
    app._ui = lambda fn, *args: fn(*args)   # run the UI steps at once
    app._show = MethodType(app_module.App._show, app)
    app._fail = MethodType(app_module.App._fail, app)

    # success: tooltip, accent and panel go back to ready after the delay
    app._show("my bank password", T.DONE, 1100)
    assert app.overlay.show.called is overlay
    app.tray.set_tooltip.assert_called_with("my bank password")
    delay, restore = app.root.after.call_args.args
    assert delay == 1100
    restore()
    app.tray.set_accent.assert_called_with(T.INK_DIM)
    app.tray.set_tooltip.assert_called_with("ready")
    app.panel.set_status.assert_called_with("ready", T.INK_DIM)

    # failure: an error must not stay red
    app.root.reset_mock()
    app.tray.reset_mock()
    app.panel.reset_mock()
    app._fail("microphone lost")
    delay, restore = app.root.after.call_args.args
    assert delay == 2500
    restore()
    app.tray.set_accent.assert_called_with(T.INK_DIM)
    app.tray.set_tooltip.assert_called_with("ready")
    app.panel.set_status.assert_called_with("ready", T.INK_DIM)

    # a recording started before the delay ends: the old timer must not write ready
    app.root.reset_mock()
    app.tray.reset_mock()
    app.panel.reset_mock()
    app._show("first line", T.DONE, 1100)
    _, old_restore = app.root.after.call_args.args
    app._show("listening", T.LIVE)
    old_restore()
    app.tray.set_accent.assert_called_with(T.LIVE)
    app.tray.set_tooltip.assert_called_with("listening")
    app.panel.set_status.assert_called_with("listening", T.LIVE)
    assert call("ready") not in app.tray.set_tooltip.call_args_list
    assert call("ready", T.INK_DIM) not in app.panel.set_status.call_args_list

    # a timed message during a recording: back to "listening", not "ready"
    app.recorder = SimpleNamespace(active=True)
    app._show("language: en", T.AMBER, 900)
    _, restore = app.root.after.call_args.args
    restore()
    app.tray.set_accent.assert_called_with(T.LIVE)
    app.tray.set_tooltip.assert_called_with("listening")
    app.panel.set_status.assert_called_with("listening", T.LIVE)


def run_worker(app, send=False):
    app.jobs.put((object(), False, True, send, False))
    app.jobs.put((None, False, False, False, False))
    app._worker()


@pytest.mark.parametrize("before_delivery", [True, False])
@pytest.mark.parametrize("fallback", [True, False])
def test_late_send_after_claude_dictation(app_module, app, monkeypatch, before_delivery, fallback):
    monkeypatch.setattr(output, "open_url", Mock(side_effect=OSError if fallback else None))
    app_module.console.target.return_value = 123
    app_module.console.type_into.return_value = True
    if before_delivery:
        app._late_send()
    run_worker(app)
    if not before_delivery:
        app._late_send()

    if not fallback:
        app_module.console.type_into.assert_not_called()
    elif before_delivery:
        app_module.console.type_into.assert_called_once_with(123, "hello", enter=True)
    else:
        assert app_module.console.type_into.call_args_list == [
            call(123, "hello", enter=False), call(123, "", enter=True)]
    app_module.send_keys.assert_not_called()


@pytest.mark.parametrize("target, fallback, paste_ok, send, expected", [
    ("paste", False, True, True, True),
    ("claude", True, True, True, True),
    ("claude", True, False, True, False),
    ("claude", True, True, False, False),
    ("claude", False, True, True, False),
])
def test_foreground_send(app_module, app, monkeypatch, target, fallback, paste_ok, send, expected):
    app.cfg.hotkey, app.cfg.lang_key, app.cfg.repaste_key = "ctrl+f12", "f4", "alt+f6"
    app.cfg.output_target = target
    app.cfg.voice_target = ""
    monkeypatch.setattr(output, "open_url", Mock(side_effect=OSError if fallback else None))
    app_module.paste.return_value = paste_ok
    run_worker(app, send=send)
    if target == "paste" or fallback:
        app_module.paste.assert_called_once_with(
            "hello", "ctrl+v", True, hotkey="ctrl+f12", lang_key="f4", repaste_key="alt+f6",
        )
    else:
        app_module.paste.assert_not_called()
    if expected:
        app_module.time.sleep.assert_called_once_with(0.15)
        app_module.send_keys.assert_called_once_with("enter")
    else:
        app_module.send_keys.assert_not_called()


def test_worker_remembers_each_new_transcript(app):
    app.engine.transcribe.return_value.text = "first"
    run_worker(app)
    app.engine.transcribe.return_value.text = "first"
    run_worker(app)
    app.engine.transcribe.return_value.text = "second"
    run_worker(app)
    assert [entry.text for entry in app.history.entries()] == ["second", "first"]


def test_copy_recent_waits_for_the_worker(app, app_module):
    app.last_text = ""
    app_module.clip_only.return_value = True
    app.copy_recent("older line")
    app_module.clip_only.assert_not_called()
    assert app.last_text == ""
    app.jobs.put((None, False, False, False, False))
    app._worker()
    app_module.clip_only.assert_called_once_with("older line")
    assert app.last_text == "older line"


def test_clear_history_forgets_the_lines(app, app_module):
    app.history.add("one")
    app.last_text = "one"
    app.clear_history()
    assert app.history.entries() == ()
    assert app.last_text == ""
    assert app._ui.call_args_list == [
        call(app.tray.refresh),
        call(app.overlay.hide),
        call(app.tray.set_accent, app_module.T.INK_DIM),
        call(app.tray.set_tooltip, "ready"),
        call(app.panel.set_status, "ready", app_module.T.INK_DIM),
    ]


def test_clear_history_keeps_the_recording_indicator(app):
    app.history.add("one")
    app.last_text = "one"
    app.recorder = SimpleNamespace(active=True)
    app.clear_history()
    assert app.history.entries() == ()
    assert app.last_text == ""
    assert app._ui.call_args_list == [call(app.tray.refresh)]
    app.repaste()
    app._show.assert_not_called()


def test_clear_history_blocks_repaste_until_next_dictation(app_module, app):
    app.cfg.output_target = "paste"
    app.cfg.voice_target = ""
    app_module.paste.return_value = True
    app.engine.transcribe.return_value.text = "secret line"
    run_worker(app)
    assert app.last_text == "secret line"

    app.clear_history()
    assert app.history.entries() == ()
    assert app.last_text == ""
    assert call(app.tray.set_tooltip, "ready") in app._ui.call_args_list
    assert call(app.panel.set_status, "ready", app_module.T.INK_DIM) in app._ui.call_args_list

    app.repaste()
    assert app.jobs.empty()
    app._show.assert_called_with("nothing to paste", app_module.T.INK_DIM, 1100)

    app_module.paste.reset_mock()
    app.engine.transcribe.return_value.text = "public line"
    run_worker(app)
    app.repaste()
    app.jobs.put((None, False, False, False, False))
    app._worker()
    assert [c.args[0] for c in app_module.paste.call_args_list] == ["public line", "public line"]


def test_failed_transcription_can_be_tried_again_without_sending(app, app_module):
    app.cfg.output_target = "paste"
    app.cfg.voice_target = ""
    audio = object()
    app.engine.transcribe.side_effect = [
        RuntimeError("gpu reset"), app.engine.transcribe.return_value,
    ]
    app.jobs.put((audio, False, False, True, False))
    app.jobs.put((None, False, False, False, False))
    app._worker()
    app._fail.assert_called_once_with("transcription failed: gpu reset")
    assert app._failed_job == (audio, False, False, False)
    assert app.last_text == ""

    app.retry_last()
    queued = app.jobs.get_nowait()
    assert queued[0] == "retry"
    assert queued[2:] == (audio, False, False, False)
    app.jobs.put(queued)
    app.jobs.put((None, False, False, False, False))
    app._worker()
    assert app._failed_job is None
    assert app.last_text == "hello"
    app_module.send_keys.assert_not_called()
    app_module.paste.assert_called_once()


def test_a_second_failure_replaces_the_recording_and_clear_drops_it(app):
    first, second = object(), object()
    app.engine.transcribe.side_effect = [RuntimeError("one"), RuntimeError("two")]
    app.jobs.put((first, False, False, False, False))
    app.jobs.put((second, False, True, False, False))
    app.jobs.put((None, False, False, False, False))
    app._worker()
    assert app._failed_job[0] is second
    app.clear_history()
    assert app._failed_job is None
    app.retry_last()
    assert app.jobs.empty()


def test_a_retry_that_fails_again_keeps_the_same_recording(app):
    audio = object()
    app.engine.transcribe.side_effect = [RuntimeError("gpu reset"), RuntimeError("still down")]
    app.jobs.put((audio, True, False, True, True))
    app.jobs.put((None, False, False, False, False))
    app._worker()
    app.retry_last()
    app.jobs.put((None, False, False, False, False))
    app._worker()
    assert app._failed_job == (audio, True, False, True)
    assert app.has_retry()
    assert app.last_text == ""


def test_a_queued_retry_is_dropped_when_a_newer_failure_replaces_it(app):
    first, second = object(), object()
    app.engine.transcribe.side_effect = [RuntimeError("one")]
    app.jobs.put((first, False, False, False, False))
    app.jobs.put((None, False, False, False, False))
    app._worker()
    app.retry_last()
    app.engine.transcribe.reset_mock()
    app._keep_failed(second, True, False, False)
    app.jobs.put((None, False, False, False, False))
    app._worker()
    app.engine.transcribe.assert_not_called()
    assert app._failed_job[0] is second


class _AmbiguousTruth:
    """What numpy hands back from ``array == "retry"``: asking for a bool raises."""

    def __bool__(self):
        raise ValueError("The truth value of an array with more than one element is ambiguous")


class _ArrayLikeAudio:
    """Stands in for a numpy recording without needing numpy in CI."""

    def __eq__(self, other):
        return _AmbiguousTruth()

    __hash__ = None


def test_worker_handles_a_dictation_and_a_retry_with_array_like_audio(app):
    app.cfg.output_target = "paste"
    app.cfg.voice_target = ""
    audio = _ArrayLikeAudio()
    app.engine.transcribe.side_effect = [
        RuntimeError("gpu reset"), app.engine.transcribe.return_value,
    ]
    # A normal dictation: job[0] is the recording, not the "retry" marker.
    app.jobs.put((audio, False, False, False, False))
    app.jobs.put((None, False, False, False, False))
    app._worker()
    app._fail.assert_called_once_with("transcription failed: gpu reset")
    assert app._failed_job[0] is audio

    app.retry_last()
    app.jobs.put((None, False, False, False, False))
    app._worker()
    assert app.engine.transcribe.call_count == 2
    assert app.engine.transcribe.call_args_list[1].args[0] is audio
    assert app._failed_job is None
    assert app.last_text == "hello"


def test_repaste_uses_configured_shortcuts(app_module, app):
    app.cfg.hotkey, app.cfg.lang_key, app.cfg.repaste_key = "ctrl+f12", "f4", "alt+f6"
    app.last_text = "again"
    app_module.paste.return_value = False

    app.repaste()

    app_module.paste.assert_not_called()
    app.jobs.put((None, False, False, False, False))
    app._worker()
    app_module.paste.assert_called_once_with(
        "again", "ctrl+v", True, hotkey="ctrl+f12", lang_key="f4", repaste_key="alt+f6",
    )
    app._fail.assert_called_once_with("clipboard locked")


def test_repaste_waits_for_dictation_and_keeps_original_text(app_module, app):
    app.cfg.output_target = "paste"
    app.last_text = "previous"
    app.jobs.put((object(), False, False, False, False))
    app.repaste()
    app_module.paste.assert_not_called()
    app_module.paste.return_value = True
    app.jobs.put((None, False, False, False, False))
    app._worker()

    assert [c.args[0] for c in app_module.paste.call_args_list] == ["hello", "previous"]
    app.engine.transcribe.assert_called_once()
    assert app.last_text == "hello"
    app._show.assert_called_with("previous", app_module.T.DONE, 900)


def test_repaste_without_text_shows_message(app, app_module):
    app.last_text = ""
    app.repaste()
    assert app.jobs.empty()
    app._show.assert_called_once_with("nothing to paste", app_module.T.INK_DIM, 1100)


def test_paste_exception_does_not_stop_later_dictation(app_module, app):
    app.cfg.output_target = "paste"
    app.last_text = "previous"
    app_module.paste.side_effect = [OSError("shortcut rejected"), True]
    app.repaste()
    run_worker(app)
    app._fail.assert_called_once_with("paste failed: shortcut rejected")
    assert app.last_text == "hello"


def test_repaste_during_clipboard_restore(app_module, app):
    app.cfg.output_target = "paste"
    pasting = threading.Event()
    restored = threading.Event()
    calls = []

    def paste(*args, **kwargs):
        calls.append(threading.current_thread())
        if len(calls) == 1:
            pasting.set()
            restored.wait(timeout=5)
        return True

    app_module.paste.side_effect = paste
    app.jobs.put((object(), False, False, False, False))
    worker = threading.Thread(target=app._worker, daemon=True)
    worker.start()
    try:
        assert pasting.wait(timeout=5)
        app.repaste()
        assert calls == [worker]
    finally:
        restored.set()
        app.jobs.put((None, False, False, False, False))
        worker.join(timeout=5)
    assert not worker.is_alive()
    assert calls == [worker, worker]


def test_failed_delivery_does_not_stop_later_dictation(app_module, app):
    app.cfg.output_target = "paste"
    app_module.paste.side_effect = [ValueError("unknown paste key"), True]
    app.jobs.put((object(), False, False, False, False))
    app.jobs.put((object(), False, False, False, False))
    app.jobs.put((None, False, False, False, False))

    app._worker()

    app._fail.assert_called_once_with("delivery failed: unknown paste key")
    app._beep.assert_called_once_with("done")
    assert app_module.paste.call_count == 2


def test_worker_survives_output_error(app_module, app, monkeypatch):
    # a console whose handle went invalid must not end the dictation thread
    failing_print = Mock(side_effect=OSError(9, "The handle is invalid"))
    monkeypatch.setattr("builtins.print", failing_print)
    app.cfg.output_target = "paste"
    app.cfg.voice_target = ""
    app_module.paste.return_value = True
    app.engine.transcribe.side_effect = [
        SimpleNamespace(text="first", language="en", audio_sec=1.0, elapsed=0.1),
        SimpleNamespace(text="second", language="en", audio_sec=1.0, elapsed=0.1),
    ]
    app.jobs.put((object(), False, False, False, False))
    app.jobs.put((object(), False, False, False, False))
    app.jobs.put((None, False, False, False, False))

    app._worker()

    assert failing_print.called
    assert app.engine.transcribe.call_count == 2
    assert [c.args[0] for c in app_module.paste.call_args_list] == ["first", "second"]
    assert app._beep.call_args_list == [call("done"), call("done")]


def test_spoken_punctuation_is_opt_in_and_uses_transcript_language(app_module, app):
    app.cfg.output_target = "paste"
    app.cfg.voice_target = ""
    result = app.engine.transcribe.return_value
    result.language = "tr"
    result.text = "Merhaba, virgül. Dünya."
    run_worker(app)
    assert app_module.paste.call_args.args[0] == "Merhaba, virgül. Dünya."

    app.cfg.spoken_punctuation = True
    result.text = "Merhaba, virgül. Dünya. Yeni satır. Son."
    run_worker(app)
    assert app.last_text == "Merhaba, Dünya.\nSon."
    assert app_module.paste.call_args.args[0] == app.last_text
    app_module.send_keys.assert_not_called()


def test_spoken_break_does_not_request_console_enter(app_module, app):
    app.cfg.output_target = "paste"
    app.cfg.spoken_punctuation = True
    app_module.console.target.return_value = 123
    app_module.console.type_into.return_value = True
    app.engine.transcribe.return_value.text = "First new paragraph. Second."
    run_worker(app)
    app_module.console.type_into.assert_called_once_with(123, "First\n\nSecond.", enter=False)
    app_module.send_keys.assert_not_called()


@pytest.mark.parametrize("text, voice, spoken_stop, expected", [
    ("I am done.", False, False, "I am done."),
    ("Tell them I am done", False, False, "Tell them I am done"),
    ("The same one", False, False, "The same one"),
    ("I am done.", True, False, "I am done."),
    ("Hello Sam done", False, True, "Hello"),
    ("Hello Sam send", True, True, "Hello"),
])
def test_worker_strips_only_spoken_stops(app, app_module, text, voice, spoken_stop, expected):
    app.listener = Mock()
    app.engine.transcribe.return_value.text = text
    app_module.commands.configure(name="Sam", lang="en")
    try:
        app.jobs.put((object(), False, voice, False, spoken_stop))
        app.jobs.put((None, False, False, False, False))
        app._worker()
        assert app.last_text == expected
    finally:
        app_module.commands.configure()


def test_retry_preserves_translation_but_the_next_job_transcribes(app, app_module):
    app.cfg.output_target = "paste"
    app.cfg.spoken_punctuation = True
    app_module.paste.return_value = True
    app_module.clip_only.return_value = True
    first, second = object(), object()
    app.engine.transcribe.side_effect = [
        RuntimeError("gpu reset"),
        SimpleNamespace(text="Hello, comma. World.", language="tr", audio_sec=1.0, elapsed=0.1),
        SimpleNamespace(text="Merhaba, virgül. Dünya.", language="tr", audio_sec=1.0, elapsed=0.1),
    ]
    app.jobs.put((app_module._TranscriptionRequest(first, translate=True), True, False, False, False))
    app.jobs.put((None, False, False, False, False))
    app._worker()
    assert app.has_retry()
    app.retry_last()
    app.jobs.put((second, False, False, False, False))
    app.jobs.put((None, False, False, False, False))
    app._worker()

    assert app.engine.transcribe.call_args_list == [
        call(first, task="translate"), call(first, task="translate"), call(second),
    ]
    app_module.clip_only.assert_called_once_with("Hello, World.")
    assert app_module.paste.call_args.args[0] == "Merhaba, Dünya."
    assert not app.has_retry()


def _wire_recording(app, samples):
    app.cfg.output_target = "paste"
    app.cfg.voice_target = ""
    app.speaker = None
    app.machine = Mock()
    app._recording_lock = threading.RLock()
    app._voice_dictation = False
    app._voice_send = False
    app._voice_started = 0.0
    app.recorder = SimpleNamespace(
        active=False,
        samplerate=16000,
        device="",
        using_default=False,
        started_at=100.0,
        start=Mock(),
        stop=Mock(return_value=samples),
    )
    app._sync_recorder = Mock()


@pytest.mark.parametrize("rule, foreground, expected_lang, expected_kwargs, voice", [
    ({"language": "de"}, "code.exe", "de", {"language": "de"}, False),
    ({"initial_prompt": "pytest ruff"}, "code.exe", "en", {"language": "en", "initial_prompt": "pytest ruff"}, False),
    ({"language": "tr", "initial_prompt": "FPGA DRC"}, "Code.exe", "tr",
     {"language": "tr", "initial_prompt": "FPGA DRC"}, True),
    ({"language": "de", "initial_prompt": "rust"}, "notepad.exe", "en", {}, False),
])
def test_app_rule_overrides_capture_at_start_and_show_overlay_language(
    app, app_module, monkeypatch, rule, foreground, expected_lang, expected_kwargs, voice
):
    samples = [0.0] * 16000
    _wire_recording(app, samples)
    app.cfg.language = "en"
    app.cfg.initial_prompt = "global prompt"
    app.cfg.app_rules = {"code.exe": rule}
    app_module.paste.return_value = True
    monkeypatch.setattr(output, "foreground_process", Mock(return_value=foreground))

    app._start(voice=voice)
    if foreground.lower() == "code.exe":
        assert call(app.overlay.set_language, expected_lang) in app._ui.call_args_list
    app._stop()
    app.jobs.put((None, False, False, False, False))
    app._worker()

    app.engine.transcribe.assert_called_once_with(samples, **expected_kwargs)
    assert app.cfg.language == "en"
    assert app.cfg.initial_prompt == "global prompt"


def test_app_rule_captures_start_app_while_delivery_uses_final_window(
    app, app_module, monkeypatch
):
    samples = [0.0] * 16000
    _wire_recording(app, samples)
    app.cfg.language = "en"
    app.cfg.app_rules = {
        "code.exe": {"language": "de", "initial_prompt": "rust cargo", "paste_keys": "ctrl+v"},
        "term.exe": {"language": "fr", "initial_prompt": "bash", "paste_keys": "shift+insert"},
    }
    app_module.paste.return_value = True
    front = {"app": "code.exe"}
    monkeypatch.setattr(output, "foreground_process", lambda: front["app"])

    app._start()
    assert call(app.overlay.set_language, "de") in app._ui.call_args_list
    front["app"] = "term.exe"
    app.cfg.language_cycle = ["en", "tr"]
    monkeypatch.setattr(app.cfg, "save", Mock())
    app._ui.reset_mock()
    app.cycle_language()
    assert app.cfg.language == "tr"
    assert call(app.overlay.set_language, "de") in app._ui.call_args_list
    app._stop()
    assert call(app.overlay.set_language, "tr") in app._ui.call_args_list
    app.jobs.put((None, False, False, False, False))
    app._worker()

    app.engine.transcribe.assert_called_once_with(
        samples, language="de", initial_prompt="rust cargo",
    )
    assert app_module.paste.call_args.args[:2] == ("hello", "shift+insert")


def test_retry_retains_app_rule_overrides_after_app_and_settings_change(
    app, app_module, monkeypatch
):
    samples = [0.0] * 16000
    _wire_recording(app, samples)
    app.cfg.language = "en"
    app.cfg.initial_prompt = "global prompt"
    app.cfg.app_rules = {"code.exe": {"language": "tr", "initial_prompt": "custom vocab"}}
    app._translate = True
    app_module.paste.return_value = True
    app.engine.transcribe.side_effect = [
        RuntimeError("gpu reset"),
        SimpleNamespace(text="hello", language="tr", audio_sec=1.0, elapsed=0.1),
    ]
    front = {"app": "code.exe"}
    monkeypatch.setattr(output, "foreground_process", lambda: front["app"])

    app._start()
    app._stop()
    app.jobs.put((None, False, False, False, False))
    app._worker()
    assert app.has_retry()

    front["app"] = "notepad.exe"
    app.cfg.language = "fr"
    app.cfg.initial_prompt = "changed prompt"
    app.cfg.app_rules = {}

    app.retry_last()
    app.jobs.put((None, False, False, False, False))
    app._worker()

    expected = call(samples, task="translate", language="tr", initial_prompt="custom vocab")
    assert app.engine.transcribe.call_args_list == [expected, expected]
    assert app.cfg.language == "fr"
    assert app.cfg.initial_prompt == "changed prompt"
    assert not app.has_retry()
