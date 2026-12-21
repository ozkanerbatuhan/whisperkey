import importlib.util
import queue
import sys
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from whisperkey import commands  # noqa: E402
from whisperkey.config import Config  # noqa: E402
from whisperkey.states import PttMachine  # noqa: E402


@pytest.fixture
def modules(monkeypatch):
    # Load the actual methods without importing platform-specific dependencies.
    for name in ("numpy", "sounddevice", "tkinter"):
        monkeypatch.setitem(sys.modules, name, Mock())
    for name in ("audio", "console", "engine_proc", "paster", "sounds", "speaker",
                 "ui.theme", "ui.onboarding", "ui.overlay", "ui.panel",
                 "ui.settings", "ui.tray"):
        monkeypatch.setitem(sys.modules, f"whisperkey.{name}", Mock())

    def load(name):
        path = Path(__file__).resolve().parents[1] / "src" / "whisperkey" / f"{name}.py"
        spec = importlib.util.spec_from_file_location(f"whisperkey.{name}", path)
        module = importlib.util.module_from_spec(spec)
        monkeypatch.setitem(sys.modules, spec.name, module)
        spec.loader.exec_module(module)
        return module

    return load("listener"), load("app")


def test_word_end_frames(modules):
    listener, _ = modules
    ls = listener.Listener("", Mock())
    ls._gram_base = 300
    ls._vosk_frames.extend((n, n) for n in range(301, 802))
    assert ls._end_frame({"result": [{"end": 1.2}]}) == 420
    # Vosk 0.3.45, small-en-us-0.15, two 3.6-second blocks of
    # synthesized "computer listen" followed by silence, one recognizer.
    first = {"result": [{"end": 0.78}, {"end": 1.38}]}
    second = {"result": [{"end": 4.38}, {"end": 5.01}]}
    assert ls._end_frame(first) == 438
    assert ls._end_frame(second) == 801


def test_preroll_boundaries_and_snapshot(modules):
    listener, _ = modules
    ls = listener.Listener("", Mock())
    ls._raw.extend([(1, 1.0, "a"), (2, 2.0, "b"), (3, 3.0, "c")])
    # Concatenation occurs after unlocking a snapshot of the matching frames.
    def concatenate(frames):
        assert frames == ["b"]
        def append():
            with ls._raw_lock:
                ls._raw.append((4, 4.0, "d"))
        thread = threading.Thread(target=append)
        thread.start()
        thread.join(timeout=1)
        assert not thread.is_alive()
        result = Mock()
        result.astype.return_value = 32768.0
        return result

    listener.np.concatenate.side_effect = concatenate
    assert ls.preroll(1, 3.0) == 1.0
    assert ls.preroll(3, 3.0) is None


def test_cancel_then_f9_ignores_stale_preroll(modules):
    _, app_module = modules
    app = app_module.App.__new__(app_module.App)
    app.cfg = Config()
    app.machine = PttMachine()
    spec = importlib.util.spec_from_file_location(
        "whisperkey.audio", Path(app_module.__file__).with_name("audio.py"))
    audio_module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(audio_module)
    app.recorder = audio_module.Recorder()
    first_stream, second_stream = Mock(), Mock()
    app.speaker = SimpleNamespace(state="idle")
    app.listener = SimpleNamespace(begin_dictation=Mock(), dictate_mark=1, hold_preroll=Mock(), preroll=Mock(return_value=[0.5]))
    app.engine = Mock()
    app._beep = app._show = Mock()
    app._gen = 4
    app._recording_lock = threading.RLock()
    app._preroll = None
    app._voice_dictation = app._voice_send = False
    app.jobs = queue.Queue()
    opening = threading.Event()
    release = threading.Event()
    started = threading.Event()
    resume = threading.Event()
    cancelled = threading.Event()

    def open_recorder(**kwargs):
        if not opening.is_set():
            opening.set()
            assert release.wait(2)
            return first_stream
        return second_stream

    audio_module.sd.InputStream.side_effect = open_recorder
    original_start = app._start

    def delayed_start(*args):
        gen = original_start(*args)
        if gen == 5:
            started.set()
            assert resume.wait(2)
        return gen

    app._start = delayed_start
    voice = threading.Thread(target=app._on_voice, args=("dictate", "computer listen"))
    voice.start()
    assert opening.wait(2)

    def cancel_then_f9():
        cancelled.set()
        app._on_cancel()
        app._on_down()

    keys = threading.Thread(target=cancel_then_f9)
    keys.start()
    assert cancelled.wait(2)
    release.set()
    assert started.wait(2)
    resume.set()
    keys.join(2)
    assert not keys.is_alive()
    voice.join(2)
    assert not voice.is_alive()
    assert app._gen == 6
    assert app._preroll is None
    assert not app._voice_dictation
    assert app.recorder.active and app.machine.recording
    first_stream.stop.assert_called_once()
    first_stream.close.assert_called_once()
    second_stream.start.assert_called_once()
    second_stream.close.assert_not_called()
    app.recorder.stop = Mock(return_value=[0.0] * 16000)
    app._stop()
    assert app.jobs.queue[0] == (app.recorder.stop.return_value, False, False, False)
    app.jobs.put((None, False, False, False, False))
    app.engine.transcribe.return_value = SimpleNamespace(
        text="hello", language="en", audio_sec=1.0, elapsed=0.1)
    app._deliver_to_session = Mock()
    app._worker()
    app_module.paste.assert_called_once()
    app._deliver_to_session.assert_not_called()


def test_strip_head():
    try:
        commands.configure(name="computer", lang="en")
        assert commands.strip_head("Computer listen, hello") == "hello"
        assert commands.strip_head("Computer listen, (hello).") == "(hello)."
        assert commands.strip_head('Computer listen, "hello".') == '"hello".'
        assert commands.strip_head("Computer listen to me") == "Computer listen to me"
        assert commands.strip_head("Computer listen") == ""
        for punctuation in ",.!?:;":
            assert commands.strip_head(f"Computer listen{punctuation} hello") == "hello"
        assert commands.strip_head("Listen carefully to me.") == "Listen carefully to me."
        text = "Please write computer listen in the document."
        assert commands.strip_head(text) == text
    finally:
        commands.configure(name="dayı", lang="tr")


def test_device_change_restarts_listener(modules, monkeypatch):
    _, app_module = modules
    app = app_module.App.__new__(app_module.App)
    app.cfg = Config(input_device="new", voice=True, voice_name="computer",
                     voice_model="vosk-model-small-en-us-0.15")
    app.machine = PttMachine()
    app.overlay = app.sounds = app.speaker = app.tray = app.panel = Mock()
    app.listener = None
    app._recording_lock = threading.RLock()
    app.recorder = Mock(device=1)
    old, new = Mock(device=1), Mock(device=2)
    app._on_voice = Mock()
    app_module.Recorder.return_value = Mock(device=2)
    monkeypatch.setattr(app_module, "Listener", Mock(side_effect=[old, new]))
    try:
        app.cfg.input_device = "old"
        app._sync_voice()
        old_callback = app_module.Listener.call_args.args[1]
        app.cfg.input_device = "new"
        app.apply_settings(False, False)
        old_callback("dictate", "computer listen")
        app._on_voice.assert_not_called()
        app_module.Listener.call_args.args[1]("dictate", "computer listen")
        app._on_voice.assert_called_once_with("dictate", "computer listen", source=new)
        old.stop.assert_called_once()
        assert app.listener is new
        assert app_module.Listener.call_args.kwargs["device"] == 2
        new.start.assert_called_once()
    finally:
        commands.configure(name="dayı", lang="tr")


def test_voice_preroll_can_be_disabled(modules):
    _, app_module = modules
    app = app_module.App.__new__(app_module.App)
    app.cfg = Config(voice_preroll=False)
    app.speaker = SimpleNamespace(state="idle")
    app.machine = PttMachine()
    app.listener = SimpleNamespace(begin_dictation=Mock(), dictate_mark=1, preroll=Mock())
    app.recorder = Mock(started_at=10.0)
    app._voice_dictation = True
    app._start = Mock(return_value=1)
    app._gen = 1
    app._recording_lock = threading.RLock()
    app._show = Mock()
    app._preroll = None
    app._on_voice("dictate", "computer listen")
    app.listener.preroll.assert_not_called()
    assert app._preroll is None


def test_voice_preroll_is_prepended(modules):
    _, app_module = modules
    app = app_module.App.__new__(app_module.App)
    app.cfg = Config()
    app.machine = PttMachine()
    app.recorder = Mock(started_at=10.0)
    recording = [0.1] * 16000
    app.recorder.stop.return_value = recording
    app.speaker = SimpleNamespace(state="idle")
    app.listener = SimpleNamespace(begin_dictation=Mock(), dictate_mark=120, hold_preroll=Mock(), preroll=Mock(return_value=[0.5]))
    app.engine = Mock()
    app._beep = app._show = Mock()
    app._gen = 4
    app._recording_lock = threading.RLock()
    app._preroll = None
    app._voice_dictation = app._voice_send = False
    app.jobs = queue.Queue()
    app_module.np.concatenate.return_value = [0.5, *recording]
    app._on_voice("dictate", "computer listen")
    app.listener.preroll.assert_not_called()
    app._stop()
    app.listener.preroll.assert_called_once_with(120, 10.0)
    app_module.np.concatenate.assert_called_once_with(([0.5], recording))
    assert app.jobs.get_nowait() == ([0.5, *recording], False, True, False, True)


def test_queued_frames_survive_long_recording(modules, monkeypatch):
    listener, _ = modules
    ls = listener.Listener("", Mock())
    mic = [100] * listener.FRAME
    data = Mock()
    data.__getitem__ = Mock(return_value=SimpleNamespace(copy=lambda: mic))
    times = iter([1.0, 2.0, 3.0])
    monkeypatch.setattr(listener.time, "monotonic", lambda: next(times))
    for _ in range(3):
        ls._callback(data, listener.FRAME, None, None)
    assert ls._mic.qsize() == 3
    ls.hold_preroll(3.0)
    # The recognizer has not consumed the queue, and the rolling history
    # can expire before the user ends dictation.
    ls._raw.clear()
    result = Mock()
    result.astype.return_value = 32768.0
    listener.np.concatenate.return_value = result
    assert ls.preroll(1, 3.0) == 1.0
    listener.np.concatenate.assert_called_once_with([mic])


def test_grammar_state_changes_during_construction(modules, monkeypatch):
    listener, _ = modules
    ls = listener.Listener("", Mock())
    ls._running = True
    ls._mic = Mock()
    mic = Mock()
    ls._mic.get.side_effect = [(n, float(n), mic) for n in range(1, listener.CHUNK + 1)]
    free, gram = Mock(), Mock()
    free.AcceptWaveform.return_value = False
    free.PartialResult.return_value = '{"partial": ""}'
    gram.AcceptWaveform.return_value = True
    gram.Result.return_value = '{"text": "send"}'

    def recognizer(*args):
        if len(args) == 2:
            return free
        ls.state = "dictating"
        ls._running = False
        return gram

    vosk = SimpleNamespace(KaldiRecognizer=recognizer, Model=Mock(), SetLogLevel=Mock())
    rtc = Mock()
    rtc.AudioFrame.return_value.data.cast.return_value = b""
    monkeypatch.setitem(sys.modules, "vosk", vosk)
    monkeypatch.setitem(sys.modules, "livekit", SimpleNamespace(rtc=rtc))
    listener.np.sqrt.return_value = 0.0
    # Mock numeric PCM without importing numpy in CI.
    listener.np.frombuffer.return_value.astype.return_value.__pow__ = Mock()
    ls._run()
    assert ls._grammar_state == "idle"
    assert ls.state == "dictating"
    ls.on_command.assert_not_called()
    assert ls._pending is None


@pytest.mark.parametrize("settings", [True, False], ids=["settings", "f9-stop"])
def test_voice_start_registers_preroll_atomically(modules, settings):
    _, app_module = modules
    app = app_module.App.__new__(app_module.App)
    app.cfg = Config()
    app.machine = PttMachine()
    app.speaker = SimpleNamespace(state="idle")
    app.listener = SimpleNamespace(begin_dictation=Mock(), dictate_mark=120, hold_preroll=Mock(),
                                   preroll=Mock(return_value=[0.5]), device=None)
    app._listener_input_device = app.cfg.input_device
    recording = [0.1] * 16000
    app.recorder = rec = SimpleNamespace(device=None, stop=Mock(return_value=recording))
    rec.start = lambda: setattr(rec, "started_at", 10.0)
    app.engine = app._beep = app._show = Mock()
    app.overlay = app.sounds = app.tray = app.panel = Mock()
    app._sync_voice = Mock()
    app._gen = 0
    app._recording_lock = threading.RLock()
    app._preroll = None
    app._voice_dictation = app._voice_send = False
    app.jobs = queue.Queue()
    app_module.np.concatenate.return_value = [0.5, *recording]
    app_module.Recorder.return_value = Mock(device=None)
    at_gap = threading.Event()
    attempted = threading.Event()
    completed = threading.Event()
    original_start = app._start

    def concurrent_action():
        assert at_gap.wait(2)
        # If the lock is released at the old gap, finish the competing action
        # before allowing voice startup to continue.
        acquired = app._recording_lock.acquire(blocking=False)
        if not acquired:
            attempted.set()
        try:
            if settings:
                app.apply_settings(False, False)
            else:
                app._on_down()
        finally:
            if acquired:
                app._recording_lock.release()
                attempted.set()
            completed.set()

    def start(*args):
        if not settings:
            gen = original_start(*args)
        at_gap.set()
        assert attempted.wait(2)
        if settings:
            gen = original_start(*args)
        return gen

    app._start = start
    thread = threading.Thread(target=concurrent_action)
    thread.start()
    app._on_voice("dictate", "computer listen")
    thread.join(2)
    assert completed.is_set()
    app.listener.hold_preroll.assert_called_once_with(10.0)
    if settings:
        assert app.recorder is app_module.Recorder.return_value
        assert app._preroll == (1, app.listener, 120, 10.0)
    else:
        assert app.jobs.get_nowait() == ([0.5, *recording], False, True, False, True)


@pytest.mark.parametrize(("phrase", "mark"), [
    ("computer", None), ("computer listen", 120), ("listen", 120),
])
def test_second_stage_dictate_mark_requires_complete_command(modules, monkeypatch, phrase, mark):
    listener, _ = modules
    ls = listener.Listener("", Mock())
    ls._running = True
    ls.dictate_mark = 99
    ls._whisper = Mock(return_value="computer listen")
    free = Mock()
    free.PartialResult.return_value = '{"partial": ""}'
    # Run the recognition worker synchronously to observe its callback.
    monkeypatch.setattr(listener.threading, "Thread",
                        lambda target, daemon: SimpleNamespace(start=target))
    try:
        commands.configure(name="computer", lang="en", mapping={
            "dictate": ["computer listen", "listen"],
        })
        ls._second_stage(None, {"text": phrase, "mark": 120}, "idle", free)
        ls.on_command.assert_called_once_with("dictate", "computer listen")
        assert ls.dictate_mark == mark
    finally:
        commands.configure(name="dayı", lang="tr")


def test_full_recognition_queue_keeps_raw_preroll(modules, monkeypatch):
    listener, _ = modules
    ls = listener.Listener("", Mock())
    ls._mic = queue.Queue(maxsize=1)
    data = Mock()
    frames = [[value] * listener.FRAME for value in (100, 200, 300)]
    data.__getitem__ = Mock(side_effect=[
        SimpleNamespace(copy=lambda frame=frame: frame) for frame in frames
    ])
    times = iter([1.0, 2.0, 3.0])
    monkeypatch.setattr(listener.time, "monotonic", lambda: next(times))
    ls._callback(data, listener.FRAME, None, None)
    ls._callback(data, listener.FRAME, None, None)
    assert ls._mic.get_nowait() == (1, 1.0, frames[0])
    ls._callback(data, listener.FRAME, None, None)
    assert ls._mic.get_nowait() == (3, 3.0, frames[2])
    result = Mock()
    result.astype.return_value = 32768.0
    listener.np.concatenate.return_value = result
    assert ls.preroll(1, 4.0) == 1.0
    listener.np.concatenate.assert_called_once_with(frames[1:])


def test_word_end_after_recognition_queue_overflow(modules, monkeypatch):
    listener, _ = modules
    ls = listener.Listener("", Mock())
    ls._running = True
    ls._mic = queue.Queue(maxsize=listener.CHUNK)
    mic = MagicMock()
    mic.__len__.return_value = listener.FRAME
    data = Mock()
    data.__getitem__ = Mock(return_value=SimpleNamespace(copy=lambda: mic))
    for _ in range(30):
        ls._callback(data, listener.FRAME, None, None)

    free, gram = Mock(), Mock()
    free.AcceptWaveform.return_value = False
    free.PartialResult.return_value = '{"partial": ""}'

    def accept(chunk):
        if gram.AcceptWaveform.call_count == 1:
            for _ in range(10):
                ls._callback(data, listener.FRAME, None, None)
            return False
        ls._running = False
        return True

    gram.AcceptWaveform.side_effect = accept
    gram.Result.return_value = '{"text": "computer listen", "result": [{"end": 0.15}]}'
    vosk = SimpleNamespace(KaldiRecognizer=Mock(side_effect=[free, gram]),
                           Model=Mock(), SetLogLevel=Mock())
    rtc = Mock()
    rtc.AudioFrame.return_value.data.cast.return_value = b""
    monkeypatch.setitem(sys.modules, "vosk", vosk)
    monkeypatch.setitem(sys.modules, "livekit", SimpleNamespace(rtc=rtc))
    listener.np.sqrt.return_value = 0.0
    listener.np.frombuffer.return_value.astype.return_value.__pow__ = Mock()
    try:
        commands.configure(name="computer", lang="en")
        ls._run()
        assert ls._pending[1]["mark"] == 35
        assert ls._vosk_n == 20
    finally:
        commands.configure(name="dayı", lang="tr")


@pytest.mark.parametrize("command_model", ["", "base"], ids=["first-stage", "second-stage"])
def test_send_returned_after_dictation_silence(modules, monkeypatch, command_model):
    listener, app_module = modules
    app = app_module.App.__new__(app_module.App)
    app.cfg = Config()
    app.machine = PttMachine()
    app.machine.voice_start()
    app.recorder = Mock(active=True)
    app.speaker = SimpleNamespace(state="idle")
    app._show = Mock()
    app._voice_dictation = True
    app._recording_lock = threading.RLock()
    app._voice_started = listener.time.monotonic() - 10
    ls = app.listener = listener.Listener("", app._on_voice, command_model=command_model)
    ls._running = True
    ls.state = "dictating"
    ls.last_confirmed_speech = app._voice_started + 1

    def stop(**kwargs):
        app.recorder.active = False
        app._voice_dictation = False
        app._voice_ended = listener.time.monotonic()
        app._typed_pid = None
        app._send_pending = False

    app._stop = Mock(side_effect=stop)
    mic = Mock()
    frames = iter(range(1, listener.CHUNK + 1))

    def get(timeout):
        n = next(frames, None)
        if n is None:
            ls._running = False
            raise queue.Empty
        return n, float(n), mic

    ls._mic = SimpleNamespace(get=get)
    free, gram = Mock(), Mock()
    free.AcceptWaveform.return_value = True
    free.Result.return_value = '{"text": "computer send"}'
    free.PartialResult.return_value = '{"partial": ""}'

    def accept(chunk):
        # silence ends the dictation while the grammar result is on its way
        app._tick_voice()
        app._tick_voice()
        assert ls.state == "idle"
        return True

    gram.AcceptWaveform.side_effect = accept
    gram.Result.return_value = '{"text": "computer send"}'
    vosk = SimpleNamespace(KaldiRecognizer=Mock(side_effect=[free, gram]),
                           Model=Mock(), SetLogLevel=Mock())
    rtc = Mock()
    rtc.AudioFrame.return_value.data.cast.return_value = b""
    monkeypatch.setitem(sys.modules, "vosk", vosk)
    monkeypatch.setitem(sys.modules, "livekit", SimpleNamespace(rtc=rtc))
    listener.np.sqrt.return_value = 0.0
    listener.np.frombuffer.return_value.astype.return_value.__pow__ = Mock()
    try:
        commands.configure(name="computer", lang="en")
        ls._run()
        app._stop.assert_called_once()
        if command_model:
            # upstream hands "<name> send" outside dictation to the second stage
            assert ls._capture is not None
            assert ls._capture_state == "idle"
        else:
            assert app._send_pending
    finally:
        commands.configure(name="dayı", lang="tr")



def test_pending_send_after_dictation_silence(modules):
    listener, app_module = modules
    app = app_module.App.__new__(app_module.App)
    app.cfg = Config()
    app.machine = PttMachine()
    app.machine.voice_start()
    app.recorder = Mock(active=True)
    app.speaker = SimpleNamespace(state="idle")
    app._voice_dictation = True
    app._recording_lock = threading.RLock()
    app._voice_started = listener.time.monotonic() - 10
    ls = app.listener = listener.Listener("", app._on_voice)
    ls._running = True
    ls.state = "dictating"
    ls.last_confirmed_speech = app._voice_started + 1
    free = Mock()
    free.PartialResult.return_value = '{"partial": "computer send"}'

    def stop(**kwargs):
        app.recorder.active = False
        app._voice_dictation = False
        app._voice_ended = listener.time.monotonic()
        app._typed_pid = None
        app._send_pending = False

    app._stop = Mock(side_effect=stop)
    try:
        commands.configure(name="computer", lang="en")
        ls._pending = (listener.time.monotonic(), {
            "state": "dictating", "text": "computer send",
            "result": [{"conf": 1.0}, {"conf": 1.0}],
        })
        app._tick_voice()
        app._stop.assert_called_once()
        app._tick_voice()
        assert ls.state == "idle"
        ls._decide(ls._pending[1], free)
        assert app._send_pending
    finally:
        commands.configure(name="dayı", lang="tr")
