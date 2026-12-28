"""Pin a release-specific Scoop manifest to the wheel just published on PyPI."""

import hashlib
import json
import re
import sys
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

WHEEL_RE = re.compile(r"whisperkey_win-([0-9][0-9A-Za-z]*(?:\.[0-9A-Za-z]+)*)-py3-none-any\.whl")
TEMPLATE = Path(__file__).resolve().parents[1] / "scoop" / "whisperkey.json"


def build_manifest(wheel: Path) -> None:
    match = WHEEL_RE.fullmatch(wheel.name)
    if not match:
        raise ValueError(f"Unexpected wheel filename: {wheel.name}")
    version = match.group(1)
    digest = hashlib.sha256(wheel.read_bytes()).hexdigest()

    pypi_url = f"https://pypi.org/pypi/whisperkey-win/{version}/json"
    with urllib.request.urlopen(pypi_url, timeout=30) as response:
        urls = json.load(response).get("urls") or []

    matches = [u for u in urls if isinstance(u, dict) and u.get("filename") == wheel.name]
    if len(matches) != 1 or matches[0].get("yanked"):
        raise ValueError(f"No active PyPI wheel entry for {wheel.name}")
    entry = matches[0]

    url = entry["url"]
    parsed = urlsplit(url)
    if (
        parsed.scheme != "https" or parsed.netloc != "files.pythonhosted.org"
        or parsed.query or parsed.fragment
        or not parsed.path.endswith(f"/{wheel.name}")
    ):
        raise ValueError(f"Unexpected PyPI URL: {url!r}")

    digests = entry.get("digests")
    if not isinstance(digests, dict) or digests.get("sha256") != digest:
        raise ValueError(f"SHA-256 mismatch for {wheel.name}")

    manifest = json.loads(TEMPLATE.read_text(encoding="utf-8"))
    manifest["version"] = version
    manifest["architecture"]["64bit"].update(url=url, hash=digest)
    out = wheel.with_name("whisperkey.json")
    out.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Usage: python tools/release_scoop.py <wheel>")
    build_manifest(Path(sys.argv[1]))
