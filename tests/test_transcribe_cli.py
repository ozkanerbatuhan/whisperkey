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


def _run(monkeypatch, capsys, argv, *, transcript=None, replacements=None):
    monkeypatch.setattr(engine_mod, "Engine", FakeEngine)
    monkeypatch.setattr(cli.Config, "load", classmethod(
        lambda cls: cls(replacements=replacements or {})
    ))
    if transcript is not None:
        monkeypatch.setattr(FakeEngine, "transcribe", lambda self, audio, language=None:
                            SimpleNamespace(text=transcript, language=language or "en"))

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


def test_transcribe_removes_trailing_hallucination(monkeypatch, capsys):
    code, out, _ = _run(monkeypatch, capsys, ["--transcribe", "a.wav"],
                         transcript="Hello. Thanks for watching!")
    assert code == 0
    assert json.loads(out)["text"] == "Hello."


def test_transcribe_raw_preserves_engine_text(monkeypatch, capsys):
    original = "jason. Thanks for watching!"
    code, out, _ = _run(monkeypatch, capsys,
                         ["--transcribe", "--raw", "--language", "tr", "a.wav"],
                         transcript=original, replacements={"jason": "JSON"})
    assert code == 0
    assert [json.loads(line) for line in out.splitlines()] == [
        {"file": "a.wav", "text": original, "language": "tr"},
    ]


def test_transcribe_applies_replacements_after_cleanup(monkeypatch, capsys):
    code, out, _ = _run(monkeypatch, capsys, ["--transcribe", "a.wav"],
                         transcript="jason. Thanks for watching!",
                         replacements={"jason": "JSON", "Thanks for watching": "unwanted"})
    assert code == 0
    assert json.loads(out)["text"] == "JSON."


def test_raw_without_files_is_usage_error(monkeypatch, capsys):
    code, _, _ = _run(monkeypatch, capsys, ["--transcribe", "--raw"])
    assert code == 2
