"""Entry point.

  python -m whisperkey              run normally
  python -m whisperkey --devices    list microphones
  python -m whisperkey --selftest X transcribe a file (no GUI, no microphone)
  python -m whisperkey --warmup     download/load the model and exit
  python -m whisperkey --transcribe [--raw] [--language xx] A.wav B.wav ...
                                    one JSON line per file, one model load
"""

from __future__ import annotations

import argparse
import io
import os
import sys

from . import __version__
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
    from .engine import Engine

    audio = _load_mono(path, cfg.samplerate)
    engine = Engine(cfg)
    result = engine.transcribe(audio)
    print(f"language: {result.language}   {result.audio_sec:.1f} s audio / "
          f"{result.elapsed:.1f} s processing")
    print(result.text or "(empty)")
    engine.close()
    return 0 if result.text else 1


def _load_mono(path: str, samplerate: int):
    from faster_whisper import decode_audio

    return decode_audio(path, sampling_rate=samplerate)


def _transcribe(paths: list[str], language: str | None, cfg: Config, *, raw: bool = False) -> int:
    """Transcribe files with one model load; one JSON line per file on stdout.

    For other programs (for example a meeting recorder) that want text only:
    {"file": ..., "text": ..., "language": ...} or {"file": ..., "error": ...}.
    Text uses dictation cleanup unless raw is requested. Status messages go to
    stderr, so stdout holds nothing but JSON lines.
    """
    import contextlib
    import glob
    import json

    from .engine import Engine
    from .reading import apply_replacements, drop_hallucinations

    out = sys.stdout
    succeeded = False
    with contextlib.redirect_stdout(sys.stderr):
        engine = Engine(cfg)
        try:
            for arg in paths:
                # An existing file wins over a pattern: "take [1].wav" is a valid name.
                is_pattern = any(char in arg for char in "*?[") and not os.path.exists(arg)
                matches = sorted(glob.glob(arg)) if is_pattern else [arg]
                if not matches:
                    print(json.dumps({"file": arg, "error": "no files match"}, ensure_ascii=False),
                          file=out, flush=True)
                for path in matches:
                    try:
                        result = engine.transcribe(_load_mono(path, cfg.samplerate), language)
                        text = result.text
                        if not raw:
                            text = apply_replacements(drop_hallucinations(text), cfg.replacements)
                        line = {"file": path, "text": text, "language": result.language}
                        succeeded = True
                    except Exception as exc:  # one bad file must not stop the batch
                        line = {"file": path, "error": str(exc)}
                    print(json.dumps(line, ensure_ascii=False), file=out, flush=True)
        finally:
            engine.close()
    return 0 if succeeded else 1


def _warmup(cfg: Config) -> int:
    from .engine import Engine

    engine = Engine(cfg)
    engine.load()
    print(f"ready: {engine.backend}")
    engine.close()
    return 0


def main(argv: list[str] | None = None) -> int:
    _fix_streams()
    parser = argparse.ArgumentParser(
        prog="python -m whisperkey", allow_abbrev=False,
        description="Run WhisperKey in the tray, or choose a command below.",
    )
    parser.add_argument(
        "--version", action="version", version=f"whisperkey {__version__}",
    )
    commands = parser.add_mutually_exclusive_group()
    commands.add_argument("--devices", action="store_true", help="list microphones")
    commands.add_argument("--warmup", action="store_true", help="load the model and exit")
    commands.add_argument("--selftest", metavar="FILE", help="transcribe a test recording")
    commands.add_argument("--transcribe", action="store_true", help="write one JSON line per file")
    parser.add_argument("--language", metavar="CODE", help="language for --transcribe")
    parser.add_argument("--raw", action="store_true",
                        help="print the engine text of --transcribe without cleanup")
    parser.add_argument("files", nargs="*", metavar="FILE", help="recordings for --transcribe")

    # Keep literal filenames out of both passes of parse_intermixed_args.
    tokens = sys.argv[1:] if argv is None else argv
    end = tokens.index("--") if "--" in tokens else len(tokens)
    try:
        args = parser.parse_intermixed_args(tokens[:end])
        args.files.extend(tokens[end + 1:])
        if args.transcribe and not args.files:
            parser.error("--transcribe requires at least one file")
        if not args.transcribe and (args.files or args.raw or args.language is not None):
            parser.error("files, --language and --raw require --transcribe")
    except SystemExit as exc:
        # Keep main() callable by returning argparse's help and usage status codes.
        return int(exc.code)

    if args.devices:
        return _devices()
    cfg = Config.load()
    if args.warmup:
        return _warmup(cfg)
    if args.selftest is not None:
        return _selftest(args.selftest, cfg)
    if args.transcribe:
        return _transcribe(args.files, args.language, cfg, raw=args.raw)

    from .app import App
    from .hotkeys import conflicts

    for message in conflicts(cfg):
        print(f"Warning: {message}", file=sys.stderr)
    App(cfg).run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
