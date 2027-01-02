"""Minimal Kokoro ONNX adapter for local 24 kHz read-aloud synthesis."""

from __future__ import annotations

from importlib.util import find_spec
from pathlib import Path
from types import SimpleNamespace
from zipfile import BadZipFile, ZipFile

KOKORO_SAMPLE_RATE = 24_000


def kokoro_voice_choices(model_path: Path, voices_path: Path) -> tuple[list[str], str]:
    """Read names from the NPZ voice pack without importing Kokoro or loading arrays."""
    reasons = []
    if not model_path.is_file():
        reasons.append("model file missing")
    voices = []
    if not voices_path.is_file():
        reasons.append("voice pack missing")
    else:
        try:
            with ZipFile(voices_path) as archive:
                voices = sorted({
                    name[:-4] for name in archive.namelist()
                    if name.endswith(".npy") and "/" not in name and len(name) > 4
                })
            if not voices:
                reasons.append("voice pack is empty")
        except (OSError, BadZipFile):
            reasons.append("voice pack cannot be read")
    if find_spec("kokoro_onnx") is None:
        reasons.append("install the kokoro extra")
    return voices, "; ".join(reasons)


def kokoro_voice_language(voice: str, fallback: str) -> str:
    """Use the eSpeak language code for a known Kokoro voice prefix."""
    return {
        "af": "en-us", "am": "en-us", "bf": "en-gb", "bm": "en-gb",
        "ef": "es", "em": "es", "ff": "fr-fr", "hf": "hi", "hm": "hi",
        "if": "it", "im": "it", "jf": "ja", "jm": "ja", "pf": "pt-br",
        "pm": "pt-br", "zf": "cmn", "zm": "cmn",
    }.get(voice.partition("_")[0], fallback)


class KokoroVoice:
    """Wrap kokoro_onnx.Kokoro with the sample rate and int16 chunks Speaker expects."""

    def __init__(self, kokoro, voice: str, lang: str = "en-us"):
        self._kokoro = kokoro
        self._voice = voice
        self._lang = lang
        self.config = SimpleNamespace(sample_rate=KOKORO_SAMPLE_RATE)

    def synthesize(self, text: str, speed: float = 1.0):
        samples, _ = self._kokoro.create(
            text, voice=self._voice, speed=speed, lang=self._lang,
        )
        import numpy as np

        pcm = (np.clip(samples, -1.0, 1.0) * 32767).astype(np.int16)
        yield SimpleNamespace(audio_int16_array=pcm)


def load_kokoro_voice(
    model_path: str | Path,
    voices_path: str | Path,
    voice: str,
    lang: str = "en-us",
) -> KokoroVoice:
    model = Path(model_path).expanduser()
    voices = Path(voices_path).expanduser()
    if not model.is_file():
        raise FileNotFoundError(f"Kokoro model not found: {model}")
    if not voices.is_file():
        raise FileNotFoundError(f"Kokoro voices file not found: {voices}")
    if not voice.strip():
        raise ValueError("Kokoro voice name must not be blank")
    try:
        from kokoro_onnx import Kokoro
    except ImportError as exc:
        raise RuntimeError("install the Kokoro text-to-speech dependency first") from exc
    return KokoroVoice(Kokoro(str(model), str(voices)), voice.strip(), lang.strip() or "en-us")
