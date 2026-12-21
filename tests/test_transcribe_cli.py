"""--transcribe: one JSON line per file on stdout, status text on stderr."""

import json
import sys
from types import SimpleNamespace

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
