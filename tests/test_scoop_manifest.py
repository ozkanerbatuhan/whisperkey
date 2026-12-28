import hashlib
import io
import json
import re
import runpy
import sys
import urllib.request
from pathlib import Path, PureWindowsPath
from urllib.parse import urlsplit

import pytest

ROOT = Path(__file__).resolve().parents[1]


def test_scoop_manifest_installs_the_versioned_wheel_with_both_entry_points():
    manifest = json.loads((ROOT / "scoop" / "whisperkey.json").read_text(encoding="utf-8"))
    wheel = manifest["architecture"]["64bit"]
    url = urlsplit(wheel["url"])

    assert url.scheme == "https"
    assert url.hostname == "files.pythonhosted.org"
    assert url.path.endswith(f"/whisperkey_win-{manifest['version']}-py3-none-any.whl")
    assert re.fullmatch("[a-f0-9]{64}", wheel["hash"])
    assert manifest["depends"] == "versions/python312"
    assert set(map(PureWindowsPath, manifest["bin"])) == {
        PureWindowsPath("venv/Scripts/whisperkey.exe"),
        PureWindowsPath("venv/Scripts/whisperkey-silent.exe"),
    }


@pytest.fixture
def release(tmp_path, monkeypatch):
    wheel = tmp_path / "whisperkey_win-9.9.9rc1-py3-none-any.whl"
    wheel.write_bytes(b"wheel-bytes")
    entry = {
        "filename": wheel.name,
        "yanked": False,
        "url": f"https://files.pythonhosted.org/packages/aa/bb/{wheel.name}",
        "digests": {"sha256": hashlib.sha256(wheel.read_bytes()).hexdigest()},
    }

    def fake_urlopen(url, *, timeout):
        assert url == "https://pypi.org/pypi/whisperkey-win/9.9.9rc1/json"
        assert 0 < timeout <= 60
        sdist = {"filename": "whisperkey_win-9.9.9rc1.tar.gz"}
        return io.BytesIO(json.dumps({"urls": [sdist, entry]}).encode())

    script = ROOT / "tools" / "release_scoop.py"
    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(sys, "argv", [str(script), str(wheel)])
    return script, entry


def test_release_scoop_preserves_installer_and_pins_the_wheel(release, tmp_path):
    script, entry = release
    expected = json.loads((ROOT / "scoop" / "whisperkey.json").read_text(encoding="utf-8"))
    expected["version"] = "9.9.9rc1"
    expected["architecture"]["64bit"].update(url=entry["url"], hash=entry["digests"]["sha256"])
    runpy.run_path(str(script), run_name="__main__")
    assert json.loads((tmp_path / "whisperkey.json").read_text(encoding="utf-8")) == expected


@pytest.mark.parametrize("change", [
    {"filename": "other-2.0.0-py3-none-any.whl"},
    {"yanked": True},
    {"url": "https://example.org/whisperkey_win-9.9.9rc1-py3-none-any.whl"},
    {"url": "https://files.pythonhosted.org/packages/wrong.whl"},
    {"digests": {"sha256": "0" * 64}},
])
def test_release_scoop_rejects_a_mismatched_or_yanked_wheel(release, tmp_path, change):
    script, entry = release
    entry.update(change)
    with pytest.raises(ValueError):
        runpy.run_path(str(script), run_name="__main__")
    assert not (tmp_path / "whisperkey.json").exists()
