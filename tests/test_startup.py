"""Start-with-Windows uses a fake registry and never opens the real one."""

import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from whisperkey.startup import enabled, launch_command, set_enabled  # noqa: E402


class FakeRegistry:
    def __init__(self, *, key_exists=True):
        self.values = {}
        self.key_exists = key_exists
        self.HKEY_CURRENT_USER = "HKCU"
        self.REG_SZ = 1
        self.KEY_SET_VALUE = 2

    def OpenKey(self, root, path, reserved=0, access=0):
        if not self.key_exists:
            raise FileNotFoundError(path)
        return self

    def CreateKeyEx(self, root, path, reserved=0, access=0):
        self.key_exists = True
        return self

    def QueryValueEx(self, key, name):
        try:
            return self.values[name], self.REG_SZ
        except KeyError:
            raise FileNotFoundError(name) from None

    def SetValueEx(self, key, name, reserved, typ, value):
        assert typ == self.REG_SZ
        self.values[name] = value

    def DeleteValue(self, key, name):
        try:
            del self.values[name]
        except KeyError:
            raise FileNotFoundError(name) from None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


@pytest.fixture
def registry(monkeypatch):
    # A test that reaches the real winreg fails here instead of writing a Run key.
    monkeypatch.setattr(
        "whisperkey.startup._registry",
        lambda: (_ for _ in ()).throw(AssertionError("real registry")),
    )
    return FakeRegistry()


def test_a_missing_value_is_off(registry):
    assert enabled(registry) is False


def test_a_missing_key_is_off(monkeypatch):
    monkeypatch.setattr(
        "whisperkey.startup._registry",
        lambda: (_ for _ in ()).throw(AssertionError("real registry")),
    )
    assert enabled(FakeRegistry(key_exists=False)) is False


def test_on_quotes_a_path_with_spaces_and_prefers_pythonw(registry):
    exe = r"C:\Program Files\Python311\python.exe"
    silent = r"C:\Program Files\Python311\pythonw.exe"
    set_enabled(True, registry=registry, executable=exe, isfile=lambda path: path == silent)
    command = registry.values["whisperkey"]
    assert command == subprocess.list2cmdline([silent, "-m", "whisperkey"])
    assert enabled(registry) is True


def test_python_is_kept_when_pythonw_is_absent(registry):
    exe = r"C:\Program Files\Python311\python.exe"
    set_enabled(True, registry=registry, executable=exe, isfile=lambda path: False)
    assert registry.values["whisperkey"] == subprocess.list2cmdline([exe, "-m", "whisperkey"])


def test_off_removes_the_value_and_a_missing_value_is_left_alone(registry):
    set_enabled(True, registry=registry, executable=r"C:\Python\python.exe", isfile=lambda path: False)
    set_enabled(False, registry=registry)
    assert registry.values == {}
    assert enabled(registry) is False
    set_enabled(False, registry=registry)
    assert registry.values == {}


def test_off_with_no_run_key_does_nothing(monkeypatch):
    monkeypatch.setattr(
        "whisperkey.startup._registry",
        lambda: (_ for _ in ()).throw(AssertionError("real registry")),
    )
    registry = FakeRegistry(key_exists=False)
    set_enabled(False, registry=registry)
    assert registry.values == {}
    assert registry.key_exists is False


def test_launch_command_uses_the_running_interpreter(monkeypatch):
    monkeypatch.setattr(sys, "executable", r"D:\tools\python.exe")
    command = launch_command(isfile=lambda path: path == r"D:\tools\pythonw.exe")
    assert command == subprocess.list2cmdline([r"D:\tools\pythonw.exe", "-m", "whisperkey"])


def test_a_clone_starts_the_silent_batch_file_next_to_src(registry, monkeypatch):
    # pip install -r requirements.txt leaves whisperkey out of .venv, so the Run
    # key has to go through whisperkey-silent.bat, which sets PYTHONPATH to src.
    module = r"C:\Users\me\My Apps\whisperkey\src\whisperkey\startup.py"
    bat = r"C:\Users\me\My Apps\whisperkey\whisperkey-silent.bat"
    monkeypatch.setattr("whisperkey.startup.__file__", module)
    set_enabled(True, registry=registry, executable=r"C:\Python311\python.exe",
                isfile=lambda path: True)
    assert registry.values["whisperkey"] == subprocess.list2cmdline([bat])
    assert registry.values["whisperkey"].startswith('"')


def test_a_pip_install_keeps_the_interpreter_command(registry, monkeypatch):
    module = (r"C:\Users\me\AppData\Local\Programs\Python\Python311"
              r"\Lib\site-packages\whisperkey\startup.py")
    monkeypatch.setattr("whisperkey.startup.__file__", module)
    exe = r"C:\Users\me\AppData\Local\Programs\Python\Python311\python.exe"
    silent = r"C:\Users\me\AppData\Local\Programs\Python\Python311\pythonw.exe"
    # Even a stray batch file beside site-packages is not a clone layout.
    set_enabled(True, registry=registry, executable=exe,
                isfile=lambda path: True)
    assert registry.values["whisperkey"] == subprocess.list2cmdline([silent, "-m", "whisperkey"])


def test_a_src_folder_without_the_batch_file_keeps_the_interpreter_command(registry, monkeypatch):
    module = r"C:\checkout\src\whisperkey\startup.py"
    monkeypatch.setattr("whisperkey.startup.__file__", module)
    exe = r"C:\Python311\python.exe"
    set_enabled(True, registry=registry, executable=exe,
                isfile=lambda path: path == r"C:\Python311\pythonw.exe")
    assert registry.values["whisperkey"] == subprocess.list2cmdline(
        [r"C:\Python311\pythonw.exe", "-m", "whisperkey"])
