"""The Whisper engine: loads the model and turns audio into text.

The idle policy does not live here - `unload()` gives the VRAM back but the
process still holds ~670 MB of RAM (measured). The layer that really returns
memory is `engine_proc.EngineProxy`: it keeps the engine in its own process
and terminates it.
"""

from __future__ import annotations

import gc
import re
import subprocess
import threading
import time
from dataclasses import dataclass, field

from .config import MODEL_DIR, Config
from .model_download import model_path
from .platform import enable_cuda_dlls as _enable_cuda_dlls


@dataclass
class Result:
    text: str
    language: str
    audio_sec: float
    elapsed: float
    segments: list[tuple[float, float, str]] = field(default_factory=list)
    words: list[list[tuple[float, float, str]]] = field(default_factory=list)


def cuda_available() -> bool:
    try:
        import ctranslate2

        return ctranslate2.get_cuda_device_count() > 0
    except Exception:
        return False


def free_vram_mb() -> float:
    """Free memory on the GPU. -1 if it cannot be queried."""
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.used,memory.total",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=10,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ).stdout.strip()
        used, total = (float(x) for x in out.splitlines()[0].split(","))
        return total - used
    except Exception:
        return -1.0


def _out_of_memory(exc: Exception) -> bool:
    return isinstance(exc, (RuntimeError, OSError)) and "out of memory" in str(exc).lower()


def _cuda_error(exc: Exception) -> bool:
    return isinstance(exc, (RuntimeError, OSError)) and (
        _out_of_memory(exc)
        or any(name in str(exc).lower() for name in ("cuda", "cudnn", "cublas"))
    )


def is_turbo_model(model: str) -> bool:
    """Return True when *model* names a known Whisper turbo model.

    Whisper turbo models were not trained for translation and do not reliably
    honour ``task="translate"``.
    """
    leaf = str(model or "").strip().replace("\\", "/").rstrip("/").rsplit("/", 1)[-1].lower()
    return "turbo" in re.split(r"[^a-z0-9]+", leaf)


def translate_model_error(model: str) -> str | None:
    """Return an error message if *model* should not be used for translation."""
    if not is_turbo_model(model):
        return None
    return (
        f"model {model!r} is a turbo model and does not reliably support "
        f"translation; switch to 'medium' or 'large-v3'"
    )


def _resample_to_16k(audio, samplerate: int):
    """Whisper treats any input array as 16 kHz, regardless of its source."""
    if samplerate == 16000 or not len(audio):
        return audio

    import av
    import numpy as np

    resampler = av.AudioResampler(format="flt", layout="mono", rate=16000)
    chunks = []
    # Limit the size of the temporary AV frames when transcribing a long file.
    for start in range(0, len(audio), samplerate):
        block = np.ascontiguousarray(audio[start:start + samplerate], dtype=np.float32)
        frame = av.AudioFrame.from_ndarray(block.reshape(1, -1), format="flt", layout="mono")
        frame.sample_rate = samplerate
        chunks.extend(out.to_ndarray()[0] for out in resampler.resample(frame))
    # Include the samples buffered by the resampling filter at the end.
    chunks.extend(out.to_ndarray()[0] for out in resampler.resample(None))
    return np.concatenate(chunks) if chunks else np.empty(0, dtype=np.float32)


class Engine:
    def __init__(self, cfg: Config, on_state=None, on_fallback=print):
        self.cfg = cfg
        self.on_state = on_state or (lambda kind, text: print(f"[whisperkey] {text}", flush=True))
        self._model = None
        self._cpu_fallback = False
        self._on_fallback = on_fallback
        self._lock = threading.RLock()
        self._last_use = 0.0
        self._device = "?"
        self._compute = "?"
        _enable_cuda_dlls()

    # -- state

    @property
    def loaded(self) -> bool:
        return self._model is not None

    @property
    def backend(self) -> str:
        return f"{self._device}/{self._compute}" if self.loaded else "idle"

    # -- loading

    def _pick_backend(self) -> tuple[str, str]:
        """A measured choice (large-v3-turbo, RTX 3050 Ti):

          float16        2243 MB VRAM, 5.4 s load
          int8_float16   1187 MB VRAM, 9.4 s load

        Transcription speed is the same either way. With room to spare we take
        float16 - it halves the load time; on a busy GPU (a game, 3D CAD) we
        drop to the smaller one.
        """
        if self._cpu_fallback:
            return "cpu", "int8"
        device = self.cfg.device
        compute = self.cfg.compute_type
        if device == "auto":
            device = "cuda" if cuda_available() else "cpu"
        if compute == "auto":
            if device != "cuda":
                compute = "int8"
            else:
                compute = "float16" if free_vram_mb() >= 3000 else "int8_float16"
        return device, compute

    def load(self) -> None:
        with self._lock:
            if self._model is not None:
                self._last_use = time.time()
                return

            self._load_backend(*self._pick_backend())

    def _load_backend(self, device: str, compute: str) -> None:
        t0 = time.time()
        while True:
            try:
                model = self._open(device, compute)
            except Exception as exc:
                if device != "cuda":
                    raise
                unsupported_compute = (
                    isinstance(exc, ValueError) and "compute type" in str(exc).lower()
                )
                if compute != "int8_float16" and (_out_of_memory(exc) or unsupported_compute):
                    compute = "int8_float16"
                    print(f"[warning] retrying with {compute} after {exc}")
                elif _cuda_error(exc):
                    self._fall_back(exc)
                    device, compute = "cpu", "int8"
                else:
                    raise
            else:
                break
        self._model = model
        self._device, self._compute = device, compute
        self._last_use = time.time()
        print(f"[whisperkey] model ready: {self.cfg.model} {device}/{compute} "
              f"({time.time() - t0:.1f} s)")

    def _fall_back(self, exc: Exception) -> None:
        self._cpu_fallback = True
        reason = " ".join(str(exc).splitlines())
        self._on_fallback(f"[warning] CUDA failed ({reason}); falling back to the CPU")

    def _open(self, device: str, compute: str):
        """Open the model. Local files first - keeps it from hanging when offline."""
        from faster_whisper import WhisperModel

        folder = model_path(self.cfg.model, self.on_state)
        self.on_state("loading", "warming up")
        return WhisperModel(folder, device=device, compute_type=compute,
                            download_root=str(MODEL_DIR), local_files_only=True)

    def unload(self) -> None:
        with self._lock:
            if self._model is None:
                return
            self._model = None
            self._device = self._compute = "?"
        gc.collect()
        print("[whisperkey] model released (VRAM returned)")

    def close(self) -> None:
        self.unload()

    # -- transcription

    def transcribe(self, audio, language: str | None = None, *,
                   word_timestamps: bool = False, task: str = "transcribe") -> Result:
        if task not in ("transcribe", "translate"):
            raise ValueError(f"unsupported task {task!r}; expected 'transcribe' or 'translate'")
        if task == "translate":
            error = translate_model_error(self.cfg.model)
            if error is not None:
                raise ValueError(error)
        lang = language if language is not None else self.cfg.language
        lang = None if lang == "auto" else lang
        samplerate = self.cfg.samplerate
        audio_sec = len(audio) / samplerate
        audio = _resample_to_16k(audio, samplerate)
        with self._lock:
            self.load()
            t0 = time.time()
            while True:
                try:
                    segments, info = self._decode(
                        audio, lang, word_timestamps=word_timestamps, task=task,
                    )
                except Exception as exc:
                    if self._device != "cuda" or not _cuda_error(exc):
                        raise
                    if self._compute != "int8_float16" and _out_of_memory(exc):
                        device, compute = "cuda", "int8_float16"
                        print(f"[warning] retrying with {compute} after {exc}")
                    else:
                        self._fall_back(exc)
                        device, compute = "cpu", "int8"
                else:
                    return self._result(segments, info, audio_sec, t0, word_timestamps=word_timestamps)

                # Leave the exception handler before freeing the failed model,
                # so the traceback cannot keep the transcription alive.
                self.unload()
                self._load_backend(device, compute)

    def _decode(self, audio, lang, *, word_timestamps, task: str = "transcribe"):
        segments, info = self._model.transcribe(
            audio,
            language=lang,
            task=task,
            beam_size=self.cfg.beam_size,
            vad_filter=self.cfg.vad,
            condition_on_previous_text=False,
            word_timestamps=word_timestamps,
            initial_prompt=self.cfg.initial_prompt or None,
        )
        # CUDA errors can surface only when faster-whisper's generator is consumed.
        return list(segments), info

    def _result(self, segments, info, audio_sec, t0, *, word_timestamps) -> Result:
        self._last_use = time.time()
        words = [
            [(word.start, word.end, word.word) for word in (segment.words or [])]
            for segment in segments
        ] if word_timestamps else []
        return Result(
            text="".join(segment.text for segment in segments).strip(),
            segments=[(segment.start, segment.end, segment.text) for segment in segments],
            words=words,
            language=getattr(info, "language", "?") or "?",
            audio_sec=audio_sec,
            elapsed=time.time() - t0,
        )
