"""One tray process. The real mutex test runs only on Windows."""

import os
import queue
import subprocess
import sys
import textwrap
import threading
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from whisperkey import __main__ as cli  # noqa: E402
from whisperkey.single_instance import ERROR_ALREADY_EXISTS, MUTEX_NAME, acquire  # noqa: E402


class Kernel:
    def __init__(self, handle, error):
        self.handle = handle
        self.error = error
        self.closed = []
        self.calls = []

    def CreateMutexW(self, security, owner, name):
        self.calls.append((security, owner, name))
        return self.handle

    def last_error(self):
        return self.error

    def CloseHandle(self, handle):
        self.closed.append(handle)
        return 1


def test_already_running_closes_the_duplicate_handle():
    kernel = Kernel(handle=5, error=ERROR_ALREADY_EXISTS)
    assert acquire(kernel) is None
    assert kernel.calls == [(None, False, MUTEX_NAME)]
    assert kernel.closed == [5]


def test_the_owner_keeps_the_handle_without_a_destructor():
    kernel = Kernel(handle=5, error=0)
    holder = acquire(kernel)
    assert holder is not None
    assert holder._handle == 5
    assert kernel.closed == []
    assert "__del__" not in type(holder).__dict__


def test_a_failed_mutex_still_lets_the_app_start(capsys):
    kernel = Kernel(handle=0, error=5)
    holder = acquire(kernel)
    assert holder is not None
    assert kernel.closed == []
    assert "starting anyway" in capsys.readouterr().err


def test_other_systems_start_without_calling_win32():
    if sys.platform == "win32":
        pytest.skip("the process test covers the real mutex")
    assert acquire() is not None


def test_commands_that_are_not_the_app_do_not_take_the_mutex(monkeypatch):
    monkeypatch.setattr(
        "whisperkey.platform.enable_dpi_awareness",
        lambda: (_ for _ in ()).throw(AssertionError("changed process DPI")),
    )
    monkeypatch.setattr(
        "whisperkey.single_instance.acquire",
        lambda: (_ for _ in ()).throw(AssertionError("mutex taken")),
    )
    assert cli.main(["--help"]) == 0
    assert cli.main(["--version"]) == 0
    monkeypatch.setattr(cli, "_devices", lambda: 0)
    assert cli.main(["--devices"]) == 0
    monkeypatch.setattr(cli.Config, "load", classmethod(lambda cls: cls()))
    monkeypatch.setattr(cli, "_warmup", lambda cfg: 0)
    monkeypatch.setattr(cli, "_selftest", lambda path, cfg: 0)
    monkeypatch.setattr(cli, "_transcribe", lambda *args, **kwargs: 0)
    assert cli.main(["--warmup"]) == 0
    assert cli.main(["--selftest", "x.wav"]) == 0
    assert cli.main(["--transcribe", "a.wav"]) == 0


def test_a_second_copy_exits_before_opening_a_window(monkeypatch, capsys):
    monkeypatch.setattr("whisperkey.single_instance.acquire", lambda: None)
    monkeypatch.setattr(cli.Config, "load", classmethod(lambda cls: cls()))

    def refuse(cfg):
        raise AssertionError("window started")

    module = types.ModuleType("whisperkey.app")
    module.App = refuse
    monkeypatch.setitem(sys.modules, "whisperkey.app", module)
    code = cli.main([])
    assert code == 1
    assert "already running in the tray" in capsys.readouterr().err


def test_the_first_copy_starts_the_app_and_keeps_the_holder(monkeypatch):
    holder = object()
    started = []
    monkeypatch.setattr("whisperkey.platform.enable_dpi_awareness", lambda: started.append("dpi"))
    monkeypatch.setattr("whisperkey.single_instance.acquire", lambda: holder)
    monkeypatch.setattr(cli.Config, "load", classmethod(lambda cls: cls()))

    class FakeApp:
        def __init__(self, cfg):
            started.append(self)

        def run(self):
            started.append("run")

    module = types.ModuleType("whisperkey.app")
    module.App = FakeApp
    monkeypatch.setitem(sys.modules, "whisperkey.app", module)
    assert cli.main([]) == 0
    assert started[0] == "dpi"
    assert started[1]._instance_lock is holder
    assert started[2] == "run"


def test_engine_worker_does_not_take_the_mutex():
    source = (Path(__file__).resolve().parents[1] / "src/whisperkey/engine_proc.py").read_text()
    assert "single_instance" not in source
    assert "CreateMutex" not in source


@pytest.mark.skipif(sys.platform != "win32", reason="a named mutex exists only on Windows")
def test_second_process_exits_and_a_third_starts_after_the_first_is_killed():
    src = str(Path(__file__).resolve().parents[1] / "src")
    script = textwrap.dedent(
        """
        import sys
        from whisperkey.single_instance import acquire
        if acquire() is None:
            print("busy", flush=True)
            raise SystemExit(1)
        print("held", flush=True)
        sys.stdin.readline()
        """
    )
    env = os.environ.copy()
    env["PYTHONPATH"] = src
    first = subprocess.Popen(
        [sys.executable, "-c", script],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
        text=True,
    )
    line_q = queue.Queue()
    threading.Thread(target=lambda: line_q.put(first.stdout.readline()), daemon=True).start()
    try:
        line = line_q.get(timeout=20)
    except queue.Empty:
        first.kill()
        raise AssertionError(first.stderr.read()) from None
    assert line.strip() == "held", first.stderr.read()
    try:
        second = subprocess.run(
            [sys.executable, "-c", script],
            input="",
            env=env,
            text=True,
            capture_output=True,
            timeout=20,
        )
        assert second.returncode == 1
        assert "busy" in second.stdout
        first.kill()
        first.wait(timeout=10)
        third = subprocess.run(
            [sys.executable, "-c", script],
            input="\n",
            env=env,
            text=True,
            capture_output=True,
            timeout=20,
        )
        assert third.returncode == 0, third.stderr
        assert "held" in third.stdout
    finally:
        if first.poll() is None:
            first.kill()
            first.wait(timeout=10)
