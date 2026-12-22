"""Resolve local Whisper models and report Hub downloads without loading CUDA."""

import errno
import threading
import time
from pathlib import Path

from .config import MODEL_DIR


class DownloadError(RuntimeError):
    pass


def _progress_class(base, notify):
    # The Hub also reports file counts and may have two byte bars (network
    # transfer and reconstruction). Don't add their counts together.
    lock = threading.Lock()
    last_mb = 0
    last_time = float("-inf")

    class Progress(base):
        def __init__(self, *args, **kwargs):
            self.bytes_bar = kwargs.get("unit") == "B"
            kwargs.pop("name", None)
            kwargs["disable"] = True
            super().__init__(*args, **kwargs)

        def update(self, n=1):
            nonlocal last_mb, last_time
            if not self.bytes_bar:
                return
            with lock:
                self.n += n or 0
                mb = int(self.n / 1_000_000)
                now = time.monotonic()
                if mb > last_mb and now - last_time >= 0.5:
                    last_mb, last_time = mb, now
                    notify("downloading", f"downloading model {mb} MB")

    return Progress


def model_path(name, notify):
    if Path(name).is_dir():
        return name

    # faster-whisper's download_model disables progress. Reuse its model
    # aliases and cache layout so existing installations stay offline.
    from faster_whisper.utils import _MODELS
    from huggingface_hub import snapshot_download
    from huggingface_hub.errors import LocalEntryNotFoundError
    from tqdm import tqdm

    repo = name if "/" in name else _MODELS.get(name)
    if not repo:
        raise ValueError(f"Unknown Whisper model: {name}")
    options = dict(cache_dir=str(MODEL_DIR), allow_patterns=[
        "config.json", "preprocessor_config.json", "model.bin", "tokenizer.json", "vocabulary.*",
    ])

    def complete(folder):
        path = Path(folder)
        if not all((path / file).is_file() for file in ("model.bin", "config.json")):
            return False
        # Older Hub versions also return snapshot directories from interrupted
        # transfers. Custom repositories can have their own tokenizer layout.
        return name not in _MODELS or (
            (path / "tokenizer.json").is_file() and any(path.glob("vocabulary.*"))
        )

    try:
        folder = snapshot_download(repo, local_files_only=True, **options)
        if complete(folder):
            return folder
    except LocalEntryNotFoundError:
        pass

    notify("downloading", "downloading model 0 MB")
    try:
        folder = snapshot_download(repo, tqdm_class=_progress_class(tqdm, notify), **options)
        if not complete(folder):
            raise OSError("incomplete model snapshot")
        return folder
    except Exception as exc:
        reason = str(exc).lower()
        if (getattr(exc, "errno", None) == errno.ENOSPC or getattr(exc, "winerror", None) == 112
                or "no space left" in reason or "disk full" in reason):
            hint = "disk full"
        elif isinstance(exc, PermissionError):
            hint = "access denied"
        else:
            hint = "check network"
        raise DownloadError(f"model download failed - {hint}") from exc
