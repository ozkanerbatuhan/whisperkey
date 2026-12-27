"""Build the portable Windows x64 ZIP from an installed WhisperKey checkout."""

import importlib.util
import shutil
import subprocess
import sys
import sysconfig
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from whisperkey import __version__


def main() -> None:
    if sysconfig.get_platform() != "win-amd64" or sys.version_info[:2] != (3, 12):
        raise SystemExit("Run the build with 64-bit Windows Python 3.12.")

    root = Path(__file__).resolve().parents[1]
    with TemporaryDirectory(prefix="whisperkey-build-") as temporary:
        target = Path(temporary)
        dist = target / "dist"
        options = [
            "--onedir",
            "--name", "whisperkey",
            "--paths", str(root / "src"),
            "--distpath", str(dist),
            "--specpath", str(target),
            "--workpath", str(target / "build"),
            "--collect-data", "whisperkey",
            "--collect-data", "faster_whisper",
            "--collect-binaries", "ctranslate2",
            "--collect-all", "_sounddevice_data",
            "--hidden-import", "pystray._win32",
            "--copy-metadata", "faster-whisper",
        ]
        for extra in ("piper", "piper_tts", "vosk", "livekit"):
            if importlib.util.find_spec(extra) is not None:
                options.extend(("--collect-all", extra))

        nvidia = importlib.util.find_spec("nvidia")
        if nvidia is not None:
            for package_root in nvidia.submodule_search_locations or []:
                for dll in sorted(Path(package_root).glob("*/bin/*.dll")):
                    options.extend(("--add-binary", f"{dll}:."))

        subprocess.run(
            [sys.executable, "-m", "PyInstaller", *options, str(root / "tools/frozen_entry.py")],
            cwd=root,
            check=True,
        )
        exe = dist / "whisperkey" / "whisperkey.exe"
        started = perf_counter()
        version = subprocess.run(
            [str(exe), "--version"], capture_output=True, text=True, timeout=30, check=True
        ).stdout.strip()
        if version != f"whisperkey {__version__}":
            raise RuntimeError(f"Unexpected version from packaged executable: {version!r}")
        print(f"First --version launch: {perf_counter() - started:.2f} s")

        release = root / "dist"
        release.mkdir(exist_ok=True)
        archive = shutil.make_archive(
            str(release / f"whisperkey-{__version__}-windows-x64"),
            "zip", root_dir=dist, base_dir="whisperkey",
        )
        print(f"{archive} ({Path(archive).stat().st_size / 1024**2:.1f} MiB)")


if __name__ == "__main__":
    main()
