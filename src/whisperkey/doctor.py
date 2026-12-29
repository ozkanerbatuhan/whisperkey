"""Collect a short, safe setup report for bug reports (`--doctor`).

Every check is independent and lazy: a missing audio or CUDA library becomes a
line in the report, never a traceback, and no model is loaded or downloaded.
"""

from __future__ import annotations

import contextlib
import io
import os
import platform
import re
from pathlib import Path

from . import __version__
from .config import CONFIG_PATH, DATA_DIR, MODEL_DIR, Config


def mask_home(text: str) -> str:
    flags = re.IGNORECASE if os.name == "nt" else 0
    homes = {str(Path.home())}
    for key in ("USERPROFILE", "HOME"):
        value = os.environ.get(key)
        if value:
            homes.add(value)
    for home in sorted((h for h in homes if h), key=len, reverse=True):
        text = re.sub(re.escape(home), "~", text, flags=flags)
    return text


def short_path(path: Path | str) -> str:
    return mask_home(str(path)).replace(os.sep, "/")


def _reason(exc: Exception) -> str:
    return " ".join(str(exc).split())[:200] or type(exc).__name__


def _os_version() -> str:
    if os.name == "nt":
        edition, build, _, _ = platform.win32_ver()
        return " ".join(part for part in ("Windows", edition, build) if part)
    return f"{platform.system()} {platform.release()}".strip()


def load_config(path: Path = CONFIG_PATH) -> tuple[Config, list[str]]:
    """Return the config and the warning lines printed while reading it."""
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        cfg = Config.load(path)
    warnings = [line.strip() for line in buffer.getvalue().splitlines() if "[warning]" in line]
    return cfg, warnings


def _complete_model(folder: Path, *, alias: bool) -> bool:
    if not all((folder / name).is_file() for name in ("model.bin", "config.json")):
        return False
    return not alias or (
        (folder / "tokenizer.json").is_file() and any(folder.glob("vocabulary.*"))
    )


def model_downloaded(name: str, model_dir: Path = MODEL_DIR) -> str:
    name = str(name or "")
    local = Path(name).expanduser()
    if local.is_dir():
        return "downloaded (local folder)" if _complete_model(local, alias=False) else "incomplete"

    try:
        from faster_whisper.utils import _MODELS
    except Exception:
        _MODELS = {}
    repo = name if "/" in name else _MODELS.get(name)
    alias = name in _MODELS
    candidates = []
    if repo:
        candidates.append(model_dir / ("models--" + repo.replace("/", "--")) / "snapshots")
    # The cache can still be inspected when faster_whisper is not installed.
    leaf = name.rsplit("/", 1)[-1].lower()
    if model_dir.is_dir():
        candidates.extend(
            cache / "snapshots"
            for cache in sorted(model_dir.glob("models--*"))
            if leaf and leaf in cache.name.lower()
        )
    for snapshots in candidates:
        if snapshots.is_dir():
            for snap in sorted(snapshots.iterdir()):
                if snap.is_dir() and _complete_model(snap, alias=alias):
                    return "downloaded"
    return "not downloaded"


def gpu_status(cfg: Config) -> str:
    if cfg.device == "cpu":
        return "not used (config device is cpu)"
    try:
        from .platform import enable_cuda_dlls

        enable_cuda_dlls()
        import ctranslate2

        count = ctranslate2.get_cuda_device_count()
    except Exception as exc:
        return f"unavailable ({type(exc).__name__}: {_reason(exc)})"
    if count <= 0:
        return "unavailable (no CUDA device found; CPU will be used)"

    from .engine import free_vram_mb

    vram = free_vram_mb()
    compute = cfg.compute_type
    if compute == "auto":
        compute = "float16" if vram >= 3000 else "int8_float16"
    free = f", {vram:.0f} MB free" if vram >= 0 else ""
    return f"CUDA available ({count} device(s){free}; compute {compute})"


def microphone_status(cfg: Config) -> list[str]:
    try:
        from .audio import list_devices

        devices = list_devices()
    except Exception as exc:
        return [f"microphones: could not list ({type(exc).__name__}: {_reason(exc)})"]
    if not devices:
        return ["microphones: none found"]

    lines = ["microphones:"]
    for idx, name, channels in devices:
        lines.append(f"  [{idx}] {name} ({channels} channels)")
    selected = cfg.input_device
    if not selected:
        lines.append("selected microphone: system default")
    else:
        target = selected.lower()
        match = next((f"{name} [{idx}]" for idx, name, _ in devices if name.lower() == target), None)
        if match is None:
            match = next(
                (f"{name} [{idx}]" for idx, name, _ in devices if target in name.lower()), None
            )
        if match is not None:
            lines.append(f"selected microphone: {match}")
        else:
            lines.append(f'selected microphone: "{selected}" (not found; using system default)')
    return lines


def asset_status(cfg: Config, data_dir: Path = DATA_DIR) -> list[str]:
    lines = []
    if cfg.tts_engine == "kokoro":
        pairs = (
            ("read-aloud model", cfg.tts_kokoro_model),
            ("read-aloud voices", cfg.tts_kokoro_voices),
        )
    else:
        pairs = (("read-aloud voice", cfg.tts_voice),)
    for label, setting in pairs:
        path = data_dir / Path(setting).expanduser()
        state = "found" if setting and path.is_file() else "missing"
        lines.append(f"{label}: {short_path(setting)} ({state})")

    vosk = data_dir / Path(cfg.voice_model).expanduser()
    state = "found" if cfg.voice_model and vosk.is_dir() else "missing"
    lines.append(f"voice-command model: {short_path(cfg.voice_model)} ({state})")

    command_model = cfg.voice_command_model
    lines.append(
        f"voice-command Whisper model: {command_model or 'disabled'} "
        f"({model_downloaded(command_model, MODEL_DIR) if command_model else 'disabled'})"
    )
    return lines


def report() -> int:
    lines = [
        f"whisperkey {__version__} | Python {platform.python_version()} | {_os_version()}",
        f"data folder: {short_path(DATA_DIR)}",
    ]
    try:
        if not CONFIG_PATH.exists():
            cfg = Config()
            lines.append("config.json: not found (using defaults)")
        else:
            cfg, warnings = load_config(CONFIG_PATH)
            if warnings:
                lines.append(f"config.json: {len(warnings)} warning(s)")
                lines.extend("  " + line for line in warnings)
            else:
                lines.append("config.json: read without warnings")
    except Exception as exc:
        cfg = Config()
        lines.append(f"config.json: could not read ({type(exc).__name__}: {_reason(exc)})")

    checks = (
        ("whisper model", lambda c: [f"whisper model: {c.model} ({model_downloaded(c.model, MODEL_DIR)})"]),
        ("GPU", lambda c: [f"GPU: {gpu_status(c)}"]),
        ("microphones", microphone_status),
        ("read-aloud assets", lambda c: asset_status(c, DATA_DIR)),
    )
    for label, check in checks:
        try:
            lines.extend(check(cfg))
        except Exception as exc:
            lines.append(f"{label}: error ({type(exc).__name__}: {_reason(exc)})")

    for line in lines:
        print(mask_home(line))
    return 0
