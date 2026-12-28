"""Minimal Kokoro ONNX adapter for local 24 kHz read-aloud synthesis."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

KOKORO_SAMPLE_RATE = 24_000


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
