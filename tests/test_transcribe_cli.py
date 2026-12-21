"""--transcribe: one JSON line per file on stdout, status text on stderr."""

import json
import struct
import sys
import wave
from types import SimpleNamespace

import pytest

from whisperkey import __main__ as cli
from whisperkey import engine as engine_mod


class FakeEngine:
    def __init__(self, cfg):
        print("[whisperkey] model ready: fake")

    def transcribe(self, audio, language=None):
        return SimpleNamespace(text=f"said {audio}", language=language or "en")

    def close(self):
        print("[whisperkey] model released")


def _run(monkeypatch, capsys, argv):
    monkeypatch.setattr(engine_mod, "Engine", FakeEngine)

    def load(path, rate):
        if path == "missing.wav":
            raise OSError("cannot open")
        return path

    monkeypatch.setattr(cli, "_load_mono", load)
    code = cli.main(argv)
    out, err = capsys.readouterr()
    return code, out, err


def test_stdout_is_only_json_lines(monkeypatch, capsys):
    code, out, err = _run(monkeypatch, capsys,
                          ["--transcribe", "--language", "tr", "a.wav", "missing.wav", "b.wav"])
    lines = [json.loads(line) for line in out.splitlines()]
    assert code == 0
    assert lines == [
        {"file": "a.wav", "text": "said a.wav", "language": "tr"},
        {"file": "missing.wav", "error": "cannot open"},
        {"file": "b.wav", "text": "said b.wav", "language": "tr"},
    ]
    assert "model ready" in err and "model released" in err
    assert sys.stdout is not sys.stderr


def test_all_failed_is_nonzero(monkeypatch, capsys):
    code, out, _ = _run(monkeypatch, capsys, ["--transcribe", "missing.wav"])
    assert code == 1
    assert json.loads(out)["error"] == "cannot open"


def test_usage_without_files(monkeypatch, capsys):
    code, _, _ = _run(monkeypatch, capsys, ["--transcribe", "--language", "tr"])
    assert code == 2


def test_load_mono_resamples_without_aliasing(tmp_path):
    pytest.importorskip("faster_whisper")
    path = tmp_path / "high-tone.wav"
    with wave.open(str(path), "wb") as wav:
        wav.setparams((2, 2, 48_000, 0, "NONE", "not compressed"))
        # A 12 kHz tone would alias into the speech band at 16 kHz.
        wav.writeframes(struct.pack("<8h", 0, 0, 20_000, 20_000, 0, 0, -20_000, -20_000) * 1_200)

    audio = cli._load_mono(str(path), 16_000)
    assert audio.shape == (1_600,)
    assert audio.dtype.name == "float32"
    # Ignore the filter transients at both ends of the file.
    assert abs(audio[100:-100]).max() < 0.02
