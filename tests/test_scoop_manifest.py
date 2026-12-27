import json
import re
from pathlib import Path, PureWindowsPath
from urllib.parse import urlsplit


def test_scoop_manifest_installs_the_versioned_wheel_with_both_entry_points():
    root = Path(__file__).resolve().parents[1]
    manifest = json.loads((root / "scoop" / "whisperkey.json").read_text(encoding="utf-8"))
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
