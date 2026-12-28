"""Windows regression tests for the whisperkey.bat launcher."""

import json
import os
import shutil
import subprocess
import sys
import venv
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows batch launcher")

LAUNCHER_SOURCE = Path(__file__).resolve().parent.parent / "whisperkey.bat"

FAKE_CLI_SOURCE = """\
import json
import os
import sys
from pathlib import Path

args = sys.argv[1:]
if "--fail" in args:
    code = int(args[args.index("--fail") + 1])
    print(f"simulated failure {code}", file=sys.stderr)
    sys.exit(code)

if "--speak" in args:
    in_path = Path(args[args.index("--speak") + 1])
    out_path = Path(args[args.index("--output") + 1])
    out_path.write_text(f"spoken:{in_path.read_text(encoding='utf-8')}", encoding="utf-8")

print(json.dumps({"cwd": os.getcwd(), "argv": args, "executable": sys.executable}))
"""


@pytest.fixture(scope="module")
def fake_checkout(tmp_path_factory):
    """Isolated checkout copy with a minimal venv and fake whisperkey CLI."""
    checkout = tmp_path_factory.mktemp("whisperkey checkout")
    shutil.copy2(LAUNCHER_SOURCE, checkout / "whisperkey.bat")
    venv.EnvBuilder(with_pip=False, symlinks=False).create(checkout / ".venv")

    pkg_dir = checkout / "src" / "whisperkey"
    pkg_dir.mkdir(parents=True)
    (pkg_dir / "__init__.py").write_text("", encoding="utf-8")
    (pkg_dir / "__main__.py").write_text(FAKE_CLI_SOURCE, encoding="utf-8")
    return checkout


def _run_launcher(
    checkout: Path, args: list[str], cwd: Path, *, timeout: float = 15
) -> subprocess.CompletedProcess[str]:
    """Run whisperkey.bat with an open stdin pipe so an unexpected `pause` times out."""
    r_fd, w_fd = os.pipe()
    try:
        return subprocess.run(
            [str(checkout / "whisperkey.bat"), *args],
            cwd=cwd,
            stdin=r_fd,
            capture_output=True,
            text=True,
            check=False,
            timeout=timeout,
        )
    finally:
        os.close(r_fd)
        os.close(w_fd)


def test_speak_relative_paths_from_cwd_with_spaces(fake_checkout, tmp_path):
    caller_dir = tmp_path / "caller dir"
    caller_dir.mkdir()
    (caller_dir / "notes.md").write_text("Hello world.", encoding="utf-8")

    result = _run_launcher(
        fake_checkout, ["--speak", "notes.md", "--output", "notes.wav"], cwd=caller_dir
    )

    assert result.returncode == 0
    assert result.stderr == ""
    data = json.loads(result.stdout)
    assert Path(data["cwd"]).resolve() == caller_dir.resolve()
    assert Path(data["executable"]).resolve() == (
        fake_checkout / ".venv" / "Scripts" / "python.exe"
    ).resolve()
    assert (caller_dir / "notes.wav").read_text(encoding="utf-8") == "spoken:Hello world."
    assert not (fake_checkout / "notes.wav").exists()


def test_propagates_error_exit_status(fake_checkout, tmp_path):
    result = _run_launcher(fake_checkout, ["--fail", "7"], cwd=tmp_path)

    assert result.returncode == 7
    assert "simulated failure 7" in result.stderr


def test_arguments_do_not_pause(fake_checkout, tmp_path):
    result = _run_launcher(fake_checkout, ["--version"], cwd=tmp_path, timeout=10)

    assert result.returncode == 0
    assert result.stderr == ""
    assert json.loads(result.stdout)["argv"] == ["--version"]
