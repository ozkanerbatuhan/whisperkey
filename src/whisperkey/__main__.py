"""Entry point.

  python -m whisperkey              run normally
  python -m whisperkey --devices    list microphones
  python -m whisperkey --doctor     print a short setup report for bug reports
  python -m whisperkey --selftest X transcribe a file (no GUI, no microphone)
  python -m whisperkey --warmup     download/load the model and exit
  python -m whisperkey --transcribe [--raw] [--language xx] [--translate] [--format srt|vtt|txt] [--force] A.wav B.wav ...
                                    one JSON line per file, one model load
"""

from __future__ import annotations

import argparse
import io
import os
import sys
from pathlib import Path

from . import __version__
from .config import LANGUAGES, Config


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


def _doctor() -> int:
    from .doctor import report

    return report()


def _selftest(path: str, cfg: Config) -> int:
    from .engine import Engine

    try:
        audio = _load_mono(path, cfg.samplerate)
    except (OSError, ValueError) as exc:
        reason = getattr(exc, "strerror", None) or str(exc)
        print(f"cannot read {path}: {reason}", file=sys.stderr)
        return 1

    engine = Engine(cfg)
    result = engine.transcribe(audio)
    print(f"language: {result.language}   {result.audio_sec:.1f} s audio / "
          f"{result.elapsed:.1f} s processing")
    print(result.text or "(empty)")
    engine.close()
    return 0 if result.text else 1


def _load_mono(path: str, samplerate: int):
    from faster_whisper import decode_audio

    try:
        return decode_audio(path, sampling_rate=samplerate)
    except IndexError:
        # The decoder takes the first audio stream without checking that there is one.
        raise ValueError("no audio in this file") from None


def _subtitle_path(source: Path, fmt: str, force: bool) -> Path:
    output = source.with_suffix("." + fmt)
    if output.is_symlink():
        raise ValueError(f"refusing to write through a symbolic link: {output}")
    if output.exists():
        if not force:
            raise FileExistsError(f"{output} exists; use --force to replace it")
        if source.exists() and output.samefile(source):
            raise ValueError("output would overwrite the recording")
    return output


def _subtitle_key(output: Path) -> str:
    """A path identity that also catches case-only aliases on Windows."""
    return os.path.normcase(str(output.resolve()))


def _write_subtitles(output: Path, text: str, force: bool) -> None:
    if not force:
        # Another process may have created the file during transcription.
        with output.open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(text)
        return

    # Finish writing before replacing an existing output file.
    from tempfile import NamedTemporaryFile

    stream = NamedTemporaryFile(dir=output.parent, delete=False)
    temp = Path(stream.name)
    try:
        with stream:
            stream.write(text.encode("utf-8"))
        temp.replace(output)
    finally:
        temp.unlink(missing_ok=True)


def _transcribe(paths: list[str], language: str | None, cfg: Config, *,
                raw: bool = False, fmt: str | None = None, force: bool = False,
                translate: bool = False) -> int:
    """Transcribe files with one model load; one JSON line per file on stdout.

    For other programs (for example a meeting recorder) that want text only:
    {"file": ..., "text": ..., "language": ...} or {"file": ..., "error": ...}.
    Text uses dictation cleanup unless raw is requested. Status messages go to
    stderr, so stdout holds nothing but JSON lines.
    """
    import contextlib
    import glob
    import json

    from .engine import Engine, translate_model_error
    from .reading import apply_replacements, drop_hallucinations
    from .subtitles import build_cues, format_subtitles

    if translate:
        error = translate_model_error(cfg.model)
        if error is not None:
            print(error, file=sys.stderr)
            return 1

    out = sys.stdout
    succeeded = False
    word_timestamps = fmt in ("srt", "vtt")
    written_outputs: set[str] = set()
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
                        candidate = Path(path).with_suffix("." + fmt) if fmt else None
                        output_key = _subtitle_key(candidate) if candidate is not None else None
                        if output_key is not None and output_key in written_outputs:
                            raise FileExistsError(
                                f"output already written in this run: {candidate}"
                            )
                        output = _subtitle_path(Path(path), fmt, force) if fmt else None
                        audio = _load_mono(path, cfg.samplerate)
                        if translate:
                            result = engine.transcribe(
                                audio, language, word_timestamps=word_timestamps, task="translate",
                            )
                        else:
                            result = engine.transcribe(
                                audio, language, word_timestamps=word_timestamps,
                            )
                        text = result.text
                        if not raw:
                            text = apply_replacements(drop_hallucinations(text), cfg.replacements)
                        if fmt == "txt":
                            text = text.rstrip("\r\n")
                        line = {"file": path, "text": text, "language": result.language}
                        if output is not None:
                            if fmt == "txt":
                                content = text + "\n" if text else ""
                            else:
                                cues = build_cues(
                                    result.segments, result.words, result.audio_sec,
                                    replacements=None if raw else cfg.replacements,
                                )
                                content = format_subtitles(cues, fmt)
                            _write_subtitles(output, content, force)
                            assert output_key is not None
                            written_outputs.add(output_key)
                            line["output"] = str(output)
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


def _speak(source: Path, output: Path, cfg: Config, *, force: bool) -> int:
    """Render read-aloud sentences to a WAV without opening an audio device."""
    import wave
    from functools import partial
    from tempfile import NamedTemporaryFile

    from .config import DATA_DIR, clamp_tts_speed
    from .reading import chapters, decode_text, sentences

    temp = None
    try:
        source = source.expanduser()
        output = output.expanduser()
        if not source.is_file():
            raise FileNotFoundError(f"input file not found: {source}")
        if output.is_symlink() or (output.exists() and output.samefile(source)):
            raise ValueError(f"refusing to overwrite the input or a symlink: {output}")
        if output.exists() and not force:
            raise FileExistsError(f"{output} exists; use --force to replace it")
        parts = [
            sentence
            for title, body in chapters(decode_text(source.read_bytes()))
            for sentence in (sentences(body) or [title])
        ]
        if not parts:
            raise ValueError(f"nothing to read in {source}")

        speed = clamp_tts_speed(cfg.tts_speed, cfg.tts_engine)
        if cfg.tts_engine == "kokoro":
            from .kokoro import load_kokoro_voice

            voice = load_kokoro_voice(
                DATA_DIR / Path(cfg.tts_kokoro_model).expanduser(),
                DATA_DIR / Path(cfg.tts_kokoro_voices).expanduser(),
                cfg.tts_kokoro_voice,
                cfg.tts_kokoro_lang,
            )
            render = partial(voice.synthesize, speed=speed)
        else:
            voice_path = DATA_DIR / Path(cfg.tts_voice).expanduser()
            if not voice_path.is_file():
                raise FileNotFoundError(f"Piper voice not found: {voice_path}")
            try:
                from piper import PiperVoice, SynthesisConfig
            except ImportError as exc:
                raise RuntimeError("install the Piper text-to-speech dependency first") from exc

            voice = PiperVoice.load(str(voice_path))
            render = partial(voice.synthesize, syn_config=SynthesisConfig(length_scale=1 / speed))

        rate = voice.config.sample_rate
        breath = bytes(2 * int(rate * 0.12 / speed))

        with NamedTemporaryFile(dir=output.parent, delete=False) as stream:
            temp = Path(stream.name)
            with wave.open(stream, "wb") as wav:
                wav.setparams((1, 2, rate, 0, "NONE", "not compressed"))
                for index, sentence in enumerate(parts):
                    if index:
                        wav.writeframesraw(breath)
                    for chunk in render(sentence):
                        wav.writeframesraw(chunk.audio_int16_array.tobytes())
        if force:
            temp.replace(output)
        elif os.name == "nt":
            temp.rename(output)  # Windows rename refuses an existing destination.
        else:
            os.link(temp, output)  # Publish without replacing a concurrent writer's file.
    except Exception as exc:
        print(f"Cannot render speech: {exc}", file=sys.stderr)
        return 1
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)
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
    commands.add_argument("--doctor", action="store_true", help="print a short setup report")
    commands.add_argument("--warmup", action="store_true", help="load the model and exit")
    commands.add_argument("--selftest", metavar="FILE", help="transcribe a test recording")
    commands.add_argument("--transcribe", action="store_true", help="write one JSON line per file")
    commands.add_argument("--speak", type=Path, metavar="FILE", help="render text to speech")
    parser.add_argument("--language", type=str.lower, metavar="CODE", help="language for --transcribe")
    parser.add_argument("--translate", action="store_true",
                        help="translate speech to English for --transcribe")
    parser.add_argument("--raw", action="store_true",
                        help="print the engine text of --transcribe without cleanup")
    parser.add_argument("--format", choices=("srt", "vtt", "txt"),
                        help="write subtitles (srt, vtt) or plain text (txt) beside each recording")
    parser.add_argument("--output", type=Path, metavar="WAV", help="output file for --speak")
    parser.add_argument("--force", action="store_true", help="replace an existing subtitle, text or WAV file")
    parser.add_argument("files", nargs="*", metavar="FILE", help="recordings for --transcribe")

    # Keep literal filenames out of both passes of parse_intermixed_args.
    tokens = sys.argv[1:] if argv is None else argv
    end = tokens.index("--") if "--" in tokens else len(tokens)
    try:
        args = parser.parse_intermixed_args(tokens[:end])
        args.files.extend(tokens[end + 1:])
        if args.transcribe and not args.files:
            parser.error("--transcribe requires at least one file")
        if args.format and not args.transcribe:
            parser.error("--format requires --transcribe")
        if args.translate and not args.transcribe:
            parser.error("--translate requires --transcribe")
        if args.speak is not None and args.output is None:
            parser.error("--speak requires --output")
        if args.output is not None and args.speak is None:
            parser.error("--output requires --speak")
        if args.force and not args.format and args.speak is None:
            parser.error("--force requires --format or --speak")
        if not args.transcribe and (args.files or args.raw or args.language is not None):
            parser.error("files, --language and --raw require --transcribe")
        if args.language is not None and args.language not in LANGUAGES:
            parser.error(f"unknown --language {args.language!r}; use a code such as en or auto")
    except SystemExit as exc:
        # Keep main() callable by returning argparse's help and usage status codes.
        return int(exc.code)

    if args.devices:
        return _devices()
    if args.doctor:
        return _doctor()
    cfg = Config.load()
    if args.warmup:
        return _warmup(cfg)
    if args.selftest is not None:
        return _selftest(args.selftest, cfg)
    if args.transcribe:
        return _transcribe(args.files, args.language, cfg, raw=args.raw,
                           fmt=args.format, force=args.force, translate=args.translate)
    if args.speak is not None:
        return _speak(args.speak, args.output, cfg, force=args.force)

    # Commands above stay usable while a copy is already in the tray.
    # The engine child is a separate target and does not call this.
    from .single_instance import acquire

    holder = acquire()
    if holder is None:
        print("whisperkey is already running in the tray.", file=sys.stderr)
        return 1

    # Set the process mode before importing Tk or creating any windows.
    from .platform import enable_dpi_awareness

    enable_dpi_awareness()

    from .app import App
    from .hotkeys import conflicts

    for message in conflicts(cfg):
        print(f"Warning: {message}", file=sys.stderr)
    app = App(cfg)
    # Keep the mutex handle reachable until the process exits.
    app._instance_lock = holder
    app.run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
