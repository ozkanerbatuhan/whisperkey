"""Entry point.

  python -m whisperkey              run normally
  python -m whisperkey --devices    list microphones
  python -m whisperkey --selftest X transcribe a file (no GUI, no microphone)
  python -m whisperkey --warmup     download/load the model and exit
  python -m whisperkey --transcribe [--raw] [--language xx] A.wav B.wav ...
                                    one JSON line per file, one model load
"""

from __future__ import annotations

import io
import os
import sys

from .config import Config


def _fix_streams() -> None:
    """Keep print alive without a console (pythonw) and keep UTF-8 with one.

    Under pythonw `sys.stdout` is None and the first print raises
    AttributeError; under a console the default cp1252 cannot encode many
    characters.
    """
    for name in ("stdout", "stderr"):
        stream = getattr(sys, name)
        if stream is None:
            setattr(sys, name, open(os.devnull, "w", encoding="utf-8"))
        elif isinstance(stream, io.TextIOWrapper):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def _devices() -> int:
    from .audio import list_devices

    for idx, name, channels in list_devices():
        print(f"  [{idx}] {name}  ({channels} channels)")
    return 0


def _selftest(path: str, cfg: Config) -> int:
    import numpy as np
    import soundfile as sf

    from .engine import Engine

    audio, rate = sf.read(path, dtype="float32", always_2d=True)
    audio = audio.mean(axis=1)
    if rate != cfg.samplerate:
        # crude resampling; this test is about the end-to-end path, not quality
        idx = np.linspace(0, len(audio) - 1, int(len(audio) * cfg.samplerate / rate))
        audio = np.interp(idx, np.arange(len(audio)), audio).astype("float32")
    engine = Engine(cfg)
    result = engine.transcribe(audio)
    print(f"language: {result.language}   {result.audio_sec:.1f} s audio / "
          f"{result.elapsed:.1f} s processing")
    print(result.text or "(empty)")
    engine.close()
    return 0 if result.text else 1


def _load_mono(path: str, samplerate: int):
    import numpy as np
    import soundfile as sf

    audio, rate = sf.read(path, dtype="float32", always_2d=True)
    audio = audio.mean(axis=1)
    if rate != samplerate:
        idx = np.linspace(0, len(audio) - 1, int(len(audio) * samplerate / rate))
        audio = np.interp(idx, np.arange(len(audio)), audio).astype("float32")
    return audio


def _transcribe(paths: list[str], language: str | None, cfg: Config, *, raw: bool = False) -> int:
    """Transcribe files with one model load; one JSON line per file on stdout.

    For other programs (for example a meeting recorder) that want text only:
    {"file": ..., "text": ..., "language": ...} or {"file": ..., "error": ...}.
    Text uses dictation cleanup unless raw is requested. Status messages go to
    stderr, so stdout holds nothing but JSON lines.
    """
    import contextlib
    import json

    from .engine import Engine
    from .reading import apply_replacements, drop_hallucinations

    out = sys.stdout
    failed = 0
    with contextlib.redirect_stdout(sys.stderr):
        engine = Engine(cfg)
        try:
            for path in paths:
                try:
                    result = engine.transcribe(_load_mono(path, cfg.samplerate), language)
                    text = result.text
                    if not raw:
                        text = apply_replacements(drop_hallucinations(text), cfg.replacements)
                    line = {"file": path, "text": text, "language": result.language}
                except Exception as exc:  # one bad file must not stop the batch
                    failed += 1
                    line = {"file": path, "error": str(exc)}
                print(json.dumps(line, ensure_ascii=False), file=out, flush=True)
        finally:
            engine.close()
    return 1 if failed == len(paths) else 0


def _warmup(cfg: Config) -> int:
    from .engine import Engine

    engine = Engine(cfg)
    engine.load()
    print(f"ready: {engine.backend}")
    engine.close()
    return 0


def main(argv: list[str] | None = None) -> int:
    _fix_streams()
    argv = list(sys.argv[1:] if argv is None else argv)
    cfg = Config.load()

    if "--devices" in argv:
        return _devices()
    if "--warmup" in argv:
        return _warmup(cfg)
    if "--selftest" in argv:
        i = argv.index("--selftest")
        if i + 1 >= len(argv):
            print("usage: --selftest <audio-file>")
            return 2
        return _selftest(argv[i + 1], cfg)
    if "--transcribe" in argv:
        raw = "--raw" in argv
        rest = [a for a in argv if a not in ("--transcribe", "--raw")]
        language = None
        if "--language" in rest:
            i = rest.index("--language")
            if i + 1 >= len(rest):
                print("usage: --transcribe [--raw] [--language xx] <audio-file>...")
                return 2
            language = rest[i + 1]
            del rest[i:i + 2]
        if not rest:
            print("usage: --transcribe [--raw] [--language xx] <audio-file>...")
            return 2
        return _transcribe(rest, language, cfg, raw=raw)

    from .app import App
    from .hotkeys import conflicts

    for message in conflicts(cfg):
        print(f"Warning: {message}", file=sys.stderr)
    App(cfg).run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
