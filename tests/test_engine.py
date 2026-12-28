import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from whisperkey.config import Config  # noqa: E402
from whisperkey.engine import Engine  # noqa: E402
from whisperkey.engine_proc import EngineProxy, _worker  # noqa: E402


@pytest.fixture
def engine(monkeypatch):
    monkeypatch.setattr("whisperkey.engine._enable_cuda_dlls", lambda: None)
    return Engine(Config(device="cuda", compute_type="float16"))


def model_with_text():
    model = Mock()
    model.transcribe.return_value = ([SimpleNamespace(start=0.1, end=0.9, text=" hello ")],
                                    SimpleNamespace(language="en"))
    return model


def test_cuda_constructor_error_skips_download_retry(engine, monkeypatch):
    monkeypatch.setattr("whisperkey.engine.model_path", Mock(return_value="cached"))
    cpu = model_with_text()
    constructor = Mock(side_effect=[RuntimeError("CUDA driver error"), cpu])
    monkeypatch.setitem(sys.modules, "faster_whisper", SimpleNamespace(WhisperModel=constructor))

    engine.load()
    assert engine.backend == "cpu/int8"
    assert [c.kwargs["device"] for c in constructor.call_args_list] == ["cuda", "cpu"]


def test_load_retains_lower_precision_retry(engine, monkeypatch):
    open_model = Mock(side_effect=[ValueError("unsupported compute type"), model_with_text()])
    monkeypatch.setattr(engine, "_open", open_model)

    engine.load()
    assert engine.backend == "cuda/int8_float16"
    assert open_model.call_count == 2


def test_load_falls_back_to_cpu(engine, monkeypatch, capsys):
    cpu = model_with_text()
    cuda_error = RuntimeError("Could not load cublas64_12.dll")
    open_model = Mock(side_effect=[cuda_error, cpu, cpu])
    monkeypatch.setattr(engine, "_open", open_model)

    engine.load()
    assert engine.backend == "cpu/int8"
    engine.unload()
    engine.load()

    assert [call.args for call in open_model.call_args_list] == [
        ("cuda", "float16"), ("cpu", "int8"), ("cpu", "int8"),
    ]
    assert capsys.readouterr().out.count("[warning]") == 1


@pytest.mark.parametrize("lazy", [False, True])
def test_transcribe_retries_same_audio(engine, monkeypatch, capsys, lazy):
    cuda, cpu = Mock(), model_with_text()
    error = RuntimeError("cuDNN error")

    def failing_segments():
        yield SimpleNamespace(start=0, end=0.1, text="partial")
        raise error

    if lazy:
        cuda.transcribe.return_value = (failing_segments(), SimpleNamespace(language="tr"))
    else:
        cuda.transcribe.side_effect = error
    open_model = Mock(side_effect=[cuda, cpu])
    monkeypatch.setattr(engine, "_open", open_model)
    audio = [0] * 16000

    result = engine.transcribe(audio, "en")
    assert (result.text, result.language, result.audio_sec) == ("hello", "en", 1)
    assert engine.backend == "cpu/int8"
    assert cuda.transcribe.call_args == cpu.transcribe.call_args
    assert engine.transcribe(audio).text == "hello"
    assert open_model.call_count == 2
    assert capsys.readouterr().out.count("[warning]") == 1


@pytest.mark.parametrize("stage", ["load", "transcribe"])
def test_cpu_retry_error_propagates(engine, monkeypatch, stage):
    error = RuntimeError("CUDA error")
    second = RuntimeError("CPU failure")
    if stage == "load":
        open_model = Mock(side_effect=[error, second])
    else:
        cuda, cpu = Mock(), Mock()
        cuda.transcribe.side_effect = error
        cpu.transcribe.side_effect = second
        open_model = Mock(side_effect=[cuda, cpu])
    monkeypatch.setattr(engine, "_open", open_model)

    with pytest.raises(RuntimeError, match="CPU failure"):
        engine.transcribe([0])
    assert open_model.call_count == 2


@pytest.mark.parametrize("device,error", [
    ("cpu", "CUDA error"),
    ("cuda", "unrelated error"),
])
def test_transcribe_other_errors_propagate(engine, monkeypatch, device, error):
    engine.cfg.device = device
    engine.cfg.compute_type = "auto" if device == "cpu" else "float16"
    model = Mock()
    model.transcribe.side_effect = RuntimeError(error)
    open_model = Mock(return_value=model)
    monkeypatch.setattr(engine, "_open", open_model)

    with pytest.raises(RuntimeError, match=error):
        engine.transcribe([0])
    assert open_model.call_count == 1


class TestWorkerStartup(TestCase):
    def test_broken_pipe_while_loading(self):
        for error in (EOFError(), OSError("broken pipe")):
            with self.subTest(error=error):
                parent, child = Mock(), Mock()
                parent.recv.side_effect = [("state", "loading", "Loading model"), error]
                proc = Mock(exitcode=7)
                proc.is_alive.return_value = False
                proxy = EngineProxy(Config())
                self.addCleanup(proxy.close)

                message = "died while loading the model.*exit code 7"
                with (
                    patch("whisperkey.engine_proc.mp.Pipe", return_value=(parent, child)),
                    patch("whisperkey.engine_proc.mp.Process", return_value=proc),
                    self.assertRaisesRegex(RuntimeError, message) as caught,
                ):
                    proxy.start()

                self.assertIs(caught.exception.__cause__, error)
                parent.close.assert_called_once_with()
                child.close.assert_called_once_with()
                proc.join.assert_called_once_with(timeout=2.0)
                proc.terminate.assert_not_called()
                self.assertFalse(proxy.loaded)


def test_proxy_remembers_worker_fallback(monkeypatch, capsys):
    conn = Mock()
    conn.recv.side_effect = [
        ("fallback", "[warning] CUDA failed"),
        ("ok", "hello", "en", 1, 0.2),
    ]
    proxy = EngineProxy(Config(device="cuda", compute_type="float16"))
    try:
        assert proxy._receive(conn)[0] == "ok"
        assert proxy._cpu_fallback
        assert proxy._backend == "cpu/int8"
        assert capsys.readouterr().out.count("[warning]") == 1

        parent, child = Mock(), Mock()
        parent.recv.return_value = ("ready", "cpu/int8")
        proc = Mock()
        monkeypatch.setattr("whisperkey.engine_proc.mp.Pipe", lambda: (parent, child))
        start_process = Mock(return_value=proc)
        monkeypatch.setattr("whisperkey.engine_proc.mp.Process", start_process)
        proxy.start()
        cfg_dict = start_process.call_args.kwargs["args"][1]
        assert (cfg_dict["device"], cfg_dict["compute_type"]) == ("cpu", "int8")
        assert proxy.cfg.device == "cuda"
    finally:
        proxy.close()


@pytest.mark.parametrize("error", ["CUDA out of memory", "out of memory"])
@pytest.mark.parametrize("cpu_needed", [False, True])
def test_load_oom_retries_lower_precision(engine, monkeypatch, error, cpu_needed):
    model = model_with_text()
    attempts = [RuntimeError(error)]
    if cpu_needed:
        attempts.append(RuntimeError(error))
    attempts.append(model)
    open_model = Mock(side_effect=attempts)
    monkeypatch.setattr(engine, "_open", open_model)

    engine.load()

    expected = [("cuda", "float16"), ("cuda", "int8_float16")]
    if cpu_needed:
        expected.append(("cpu", "int8"))
    assert [call.args for call in open_model.call_args_list] == expected
    assert engine.backend == ("cpu/int8" if cpu_needed else "cuda/int8_float16")
    assert engine._cpu_fallback == cpu_needed


@pytest.mark.parametrize("first_error", [
    RuntimeError("CUDA out of memory"), ValueError("unsupported compute type"),
])
def test_load_retry_network_error_propagates(engine, monkeypatch, capsys, first_error):
    network_error = OSError("download connection failed")
    open_model = Mock(side_effect=[first_error, network_error, model_with_text()])
    monkeypatch.setattr(engine, "_open", open_model)

    with pytest.raises(OSError) as caught:
        engine.load()

    assert caught.value is network_error
    assert not engine._cpu_fallback
    assert "CUDA failed" not in capsys.readouterr().out
    engine.load()
    assert engine.backend == "cuda/float16"
    assert [call.args for call in open_model.call_args_list] == [
        ("cuda", "float16"), ("cuda", "int8_float16"), ("cuda", "float16"),
    ]


@pytest.mark.parametrize("cpu_needed", [False, True])
def test_transcribe_oom_retries_lower_precision(engine, monkeypatch, cpu_needed):
    cuda, smaller, cpu = Mock(), model_with_text(), model_with_text()

    def failing_segments():
        yield SimpleNamespace(start=0, end=0.1, text="partial")
        raise RuntimeError("CUDA out of memory")

    cuda.transcribe.return_value = (failing_segments(), SimpleNamespace(language="tr"))
    if cpu_needed:
        smaller.transcribe.side_effect = RuntimeError("out of memory")
    open_model = Mock(side_effect=[cuda, smaller, cpu])
    monkeypatch.setattr(engine, "_open", open_model)
    audio = [0] * 16000

    result = engine.transcribe(audio, "en")

    assert (result.text, result.language, result.audio_sec) == ("hello", "en", 1)
    assert cuda.transcribe.call_args == smaller.transcribe.call_args
    expected = [("cuda", "float16"), ("cuda", "int8_float16")]
    if cpu_needed:
        expected.append(("cpu", "int8"))
        assert cuda.transcribe.call_args == cpu.transcribe.call_args
    assert [call.args for call in open_model.call_args_list] == expected
    assert engine.backend == ("cpu/int8" if cpu_needed else "cuda/int8_float16")
    assert engine._cpu_fallback == cpu_needed


def test_oom_at_lower_precision_goes_directly_to_cpu(engine, monkeypatch):
    engine.cfg.compute_type = "int8_float16"
    open_model = Mock(side_effect=[RuntimeError("out of memory"), model_with_text()])
    monkeypatch.setattr(engine, "_open", open_model)

    engine.load()

    assert [call.args for call in open_model.call_args_list] == [
        ("cuda", "int8_float16"), ("cpu", "int8"),
    ]
    assert engine.backend == "cpu/int8"


def test_proxy_updates_backend_without_cpu_fallback():
    conn = Mock()
    conn.recv.side_effect = [
        ("backend", "cuda/int8_float16"),
        ("ok", "hello", "en", 1, 0.2),
    ]
    proxy = EngineProxy(Config(device="cuda", compute_type="float16"))
    try:
        assert proxy._receive(conn)[0] == "ok"
        assert proxy._backend == "cuda/int8_float16"
        assert not proxy._cpu_fallback
    finally:
        proxy.close()



def test_constructor_oom_retries_locally_at_lower_precision(engine, monkeypatch):
    monkeypatch.setattr("whisperkey.engine.model_path", Mock(return_value="cached"))
    constructor = Mock(side_effect=[RuntimeError("out of memory"), model_with_text()])
    monkeypatch.setitem(sys.modules, "faster_whisper", SimpleNamespace(WhisperModel=constructor))

    engine.load()

    assert engine.backend == "cuda/int8_float16"
    assert [
        (call.kwargs["device"], call.kwargs["compute_type"], call.kwargs["local_files_only"])
        for call in constructor.call_args_list
    ] == [("cuda", "float16", True), ("cuda", "int8_float16", True)]


@pytest.mark.parametrize("stage", ["load", "transcribe"])
def test_transcribe_oom_retry_unrelated_error_propagates(engine, monkeypatch, capsys, stage):
    cuda, smaller = Mock(), Mock()
    cuda.transcribe.side_effect = RuntimeError("CUDA out of memory")
    error = OSError("download connection failed")
    smaller.transcribe.side_effect = error
    open_model = Mock(side_effect=[cuda, error if stage == "load" else smaller])
    monkeypatch.setattr(engine, "_open", open_model)

    with pytest.raises(OSError) as caught:
        engine.transcribe([0])

    assert caught.value is error
    assert [call.args for call in open_model.call_args_list] == [
        ("cuda", "float16"), ("cuda", "int8_float16"),
    ]
    assert not engine._cpu_fallback
    assert "CUDA failed" not in capsys.readouterr().out


def test_worker_reports_lower_precision_after_transcription(engine, monkeypatch):
    cuda = Mock()
    cuda.transcribe.side_effect = RuntimeError("CUDA out of memory")
    monkeypatch.setattr(engine, "_open", Mock(side_effect=[cuda, model_with_text()]))
    monkeypatch.setattr("whisperkey.engine.Engine", Mock(return_value=engine))
    conn = Mock()
    conn.recv.side_effect = [("job", [0], "en", "transcribe", None), ("quit",)]

    _worker(conn, {})

    replies = [call.args[0] for call in conn.send.call_args_list]
    assert replies[:2] == [("ready", "cuda/float16"), ("backend", "cuda/int8_float16")]
    assert replies[2][:3] == ("ok", "hello", "en")
    assert replies[2][-1] == [(0.1, 0.9, " hello ")]
    assert len(replies) == 3


def test_word_timestamps_are_opt_in(engine, monkeypatch):
    segment = SimpleNamespace(
        start=0.0, end=1.0, text=" Hello.",
        words=[SimpleNamespace(start=0.25, end=0.75, word=" Hello.")],
    )
    model = Mock()
    model.transcribe.return_value = ([segment], SimpleNamespace(language="en"))
    engine._model = model
    monkeypatch.setattr(engine, "load", Mock())
    assert engine.transcribe([0]).words == []
    assert model.transcribe.call_args.kwargs["word_timestamps"] is False
    result = engine.transcribe([0], word_timestamps=True)
    assert model.transcribe.call_args.kwargs["word_timestamps"] is True
    assert result.text == "Hello."
    assert result.words == [[(0.25, 0.75, " Hello.")]]


def test_per_recording_prompt_reaches_worker_without_changing_config(engine, monkeypatch):
    engine.cfg.model = "medium"
    engine.cfg.language = "tr"
    engine.cfg.initial_prompt = "global prompt"
    model = model_with_text()
    monkeypatch.setattr(engine, "_open", Mock(return_value=model))
    monkeypatch.setattr("whisperkey.engine.Engine", Mock(return_value=engine))
    parent = Mock()
    parent.recv.return_value = ("ok", "hello", "tr", 1.0, 0.1, [])
    proxy = EngineProxy(engine.cfg)
    monkeypatch.setattr(proxy, "start", lambda: None)
    proxy._conn = parent
    try:
        proxy.transcribe([0])
        proxy.transcribe([1], language="de")
        proxy.transcribe([2], initial_prompt="app prompt")
        proxy.transcribe([3], language="ja", initial_prompt="", task="translate")
        jobs = [c.args[0] for c in parent.send.call_args_list]
    finally:
        proxy.close()

    assert jobs == [
        ("job", [0], "tr", "transcribe", None),
        ("job", [1], "de", "transcribe", None),
        ("job", [2], "tr", "transcribe", "app prompt"),
        ("job", [3], "ja", "translate", ""),
    ]

    child = Mock()
    child.recv.side_effect = [*jobs, ("quit",)]
    _worker(child, {})

    assert [
        (c.kwargs["language"], c.kwargs["task"], c.kwargs["initial_prompt"])
        for c in model.transcribe.call_args_list
    ] == [
        ("tr", "transcribe", "global prompt"),
        ("de", "transcribe", "global prompt"),
        ("tr", "transcribe", "app prompt"),
        ("ja", "translate", None),
    ]
    assert engine.cfg.language == "tr"
    assert engine.cfg.initial_prompt == "global prompt"


@pytest.mark.parametrize("buffered_failure", [False, True])
def test_start_detects_a_dead_worker_even_when_the_pipe_stays_open(
    monkeypatch, buffered_failure
):
    parent, child = Mock(), Mock()
    parent.poll.side_effect = [False, buffered_failure]
    if buffered_failure:
        parent.recv.return_value = ("fail", "worker import failed")
    else:
        parent.recv.side_effect = AssertionError("read would block on an open pipe")
    proc = Mock(exitcode=7)
    proc.is_alive.return_value = False
    monkeypatch.setattr("whisperkey.engine_proc.mp.Pipe", lambda: (parent, child))
    monkeypatch.setattr("whisperkey.engine_proc.mp.Process", Mock(return_value=proc))
    proxy = EngineProxy(Config())

    try:
        message = ("worker import failed" if buffered_failure
                   else "died while loading the model.*exit code 7")
        with pytest.raises(RuntimeError, match=message):
            proxy.start()

        parent.close.assert_called_once_with()
        child.close.assert_called_once_with()
        assert not proxy.loaded
        if not buffered_failure:
            parent.recv.assert_not_called()
            proc.join.assert_called_once_with(timeout=2.0)
            proc.terminate.assert_not_called()
        else:
            parent.recv.assert_called_once_with()
    finally:
        proxy.close()


def _blocking_load(monkeypatch):
    """A child that stays in its load until terminate(), plus a pipe that waits."""
    gate = threading.Event()
    entered = threading.Event()
    alive = {"up": True}
    parent, child = Mock(), Mock()

    def poll(_timeout=0.1):
        entered.set()
        gate.wait()
        return False

    parent.poll.side_effect = poll
    proc = Mock(pid=42, exitcode=None)
    proc.is_alive.side_effect = lambda: alive["up"]

    def terminate():
        alive["up"] = False
        gate.set()

    proc.terminate.side_effect = terminate
    monkeypatch.setattr("whisperkey.engine_proc.mp.Pipe", lambda: (parent, child))
    monkeypatch.setattr("whisperkey.engine_proc.mp.Process", Mock(return_value=proc))
    return proc, entered, alive, gate


def test_close_abandons_a_model_that_is_still_loading(monkeypatch, capsys):
    proc, entered, alive, gate = _blocking_load(monkeypatch)
    proxy = EngineProxy(Config())
    worker = threading.Thread(target=proxy._start_quiet)
    worker.start()
    assert entered.wait(2)
    began = time.monotonic()
    closer = threading.Thread(target=proxy.close)
    closer.start()
    closer.join(1.0)
    try:
        assert not closer.is_alive()
        assert time.monotonic() - began < 1.0
    finally:
        alive["up"] = False
        gate.set()
        worker.join(2)
        closer.join(2)
    assert not worker.is_alive()
    assert "could not start the engine" not in capsys.readouterr().out
    assert not proxy._cpu_fallback
    proc.terminate.assert_called()


def test_unload_during_startup_can_start_again(monkeypatch, capsys):
    gate = threading.Event()
    entered = threading.Event()
    alive = {"up": True}
    parent, child = Mock(), Mock()

    def poll(_timeout=0.1):
        entered.set()
        gate.wait()
        return False

    parent.poll.side_effect = poll
    blocking = Mock(pid=42, exitcode=None)
    blocking.is_alive.side_effect = lambda: alive["up"]

    def terminate():
        alive["up"] = False
        gate.set()

    blocking.terminate.side_effect = terminate
    ready_parent, ready_child = Mock(), Mock()
    ready_parent.poll.return_value = True
    ready_parent.recv.return_value = ("ready", "cpu/int8")
    ready = Mock(pid=7, exitcode=None)
    ready.is_alive.return_value = True
    monkeypatch.setattr(
        "whisperkey.engine_proc.mp.Pipe",
        Mock(side_effect=[(parent, child), (ready_parent, ready_child)]),
    )
    monkeypatch.setattr(
        "whisperkey.engine_proc.mp.Process",
        Mock(side_effect=[blocking, ready]),
    )
    proxy = EngineProxy(Config())
    worker = threading.Thread(target=proxy._start_quiet)
    worker.start()
    assert entered.wait(2)
    try:
        proxy.unload()
        worker.join(2)
        assert not worker.is_alive()
        assert "could not start the engine" not in capsys.readouterr().out
        assert not proxy.loaded
        proxy.start()
        assert proxy.loaded
        assert proxy.backend == "cpu/int8"
        assert proxy._cpu_fallback is False
    finally:
        alive["up"] = False
        gate.set()
        proxy.close()



def _slow_child():
    """A child that stays in its load until terminate(), plus a pipe that waits."""
    gate = threading.Event()
    entered = threading.Event()
    alive = {"up": True}
    parent, child = Mock(), Mock()

    def poll(_timeout=0.1):
        entered.set()
        gate.wait()
        return False

    parent.poll.side_effect = poll
    proc = Mock(pid=42, exitcode=None)
    proc.is_alive.side_effect = lambda: alive["up"]

    def terminate():
        alive["up"] = False
        gate.set()

    proc.terminate.side_effect = terminate
    return proc, parent, child, entered, alive, gate


def _ready_child(text="hello"):
    """A child that is ready at once and answers one job with text."""
    parent, child = Mock(), Mock()
    parent.poll.return_value = True
    parent.recv.side_effect = [
        ("ready", "cpu/int8"),
        ("ok", text, "en", 1.0, 0.1, []),
    ]
    proc = Mock(pid=7, exitcode=None)
    proc.is_alive.return_value = True
    return proc, parent, child


def _transcribe_in_thread(proxy):
    outcome = {}

    def run():
        try:
            outcome["result"] = proxy.transcribe([0.0] * 16000)
        except BaseException as exc:  # reported by the assertions
            outcome["error"] = exc

    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    return worker, outcome


def test_transcribe_starts_again_when_unload_abandons_the_load(monkeypatch):
    slow, parent, child, entered, alive, gate = _slow_child()
    ready, ready_parent, ready_child = _ready_child("after unload")
    monkeypatch.setattr(
        "whisperkey.engine_proc.mp.Pipe",
        Mock(side_effect=[(parent, child), (ready_parent, ready_child)]),
    )
    monkeypatch.setattr(
        "whisperkey.engine_proc.mp.Process", Mock(side_effect=[slow, ready]),
    )
    proxy = EngineProxy(Config())
    worker, outcome = _transcribe_in_thread(proxy)
    assert entered.wait(2)
    try:
        proxy.unload()
        worker.join(3)
        assert not worker.is_alive()
        assert "error" not in outcome, repr(outcome.get("error"))
        assert outcome["result"].text == "after unload"
        ready_parent.send.assert_any_call(("job", [0.0] * 16000, proxy.cfg.language, "transcribe", None))
    finally:
        alive["up"] = False
        gate.set()
        proxy.close()


def test_transcribe_stops_with_a_message_when_close_abandons_the_load(monkeypatch):
    slow, parent, child, entered, alive, gate = _slow_child()
    monkeypatch.setattr("whisperkey.engine_proc.mp.Pipe", lambda: (parent, child))
    monkeypatch.setattr("whisperkey.engine_proc.mp.Process", Mock(return_value=slow))
    proxy = EngineProxy(Config())
    worker, outcome = _transcribe_in_thread(proxy)
    assert entered.wait(2)
    try:
        proxy.close()
        worker.join(3)
        assert not worker.is_alive()
        error = outcome.get("error")
        assert isinstance(error, RuntimeError), repr(error)
        assert "closed" in str(error)
    finally:
        alive["up"] = False
        gate.set()
        proxy.close()


def test_close_before_the_starting_child_is_published_ends_it(monkeypatch):
    gate = threading.Event()
    alive = {"up": True}
    parent, child = Mock(), Mock()

    def poll(_timeout=0.1):
        gate.wait(10)
        return False

    parent.poll.side_effect = poll
    proc = Mock(pid=42, exitcode=None)
    proc.is_alive.side_effect = lambda: alive["up"]

    def terminate():
        alive["up"] = False
        gate.set()

    proc.terminate.side_effect = terminate
    proxy = EngineProxy(Config())

    def start_then_close():
        # close() lands after the child exists but before start() publishes it.
        proxy.close()

    proc.start.side_effect = start_then_close
    monkeypatch.setattr("whisperkey.engine_proc.mp.Pipe", lambda: (parent, child))
    monkeypatch.setattr("whisperkey.engine_proc.mp.Process", Mock(return_value=proc))
    outcome = {}

    def run():
        try:
            proxy.start()
        except BaseException as exc:  # reported by the assertions
            outcome["error"] = exc

    starter = threading.Thread(target=run, daemon=True)
    began = time.monotonic()
    starter.start()
    starter.join(2.0)
    try:
        assert not starter.is_alive(), "start() kept waiting for an abandoned child"
        assert time.monotonic() - began < 2.0
        assert "error" not in outcome, repr(outcome.get("error"))
        proc.terminate.assert_called()
        assert not alive["up"]
        assert proxy._starting is None
        assert not proxy.loaded
    finally:
        alive["up"] = False
        gate.set()
        starter.join(2)
        proxy.close()


def test_translation_applies_to_one_job_on_the_same_worker(engine, monkeypatch):
    engine.cfg.model = "medium"
    model = model_with_text()
    monkeypatch.setattr(engine, "_open", Mock(return_value=model))
    monkeypatch.setattr("whisperkey.engine.Engine", Mock(return_value=engine))
    parent = Mock()
    parent.recv.return_value = ("ok", "hello", "tr", 1.0, 0.1, [])
    proxy = EngineProxy(engine.cfg)
    monkeypatch.setattr(proxy, "start", lambda: None)
    proxy._conn = parent
    try:
        proxy.transcribe([0], "tr", task="translate")
        proxy.transcribe([1], "tr")
        jobs = [c.args[0] for c in parent.send.call_args_list]
    finally:
        proxy.close()

    # Replay both jobs exactly as the proxy sent them.
    child = Mock()
    child.recv.side_effect = [*jobs, ("quit",)]
    _worker(child, {})

    assert [c.kwargs["task"] for c in model.transcribe.call_args_list] == [
        "translate",
        "transcribe",
    ]
