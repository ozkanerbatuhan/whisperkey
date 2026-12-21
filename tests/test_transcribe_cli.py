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


def test_help_does_not_start_app(monkeypatch, capsys):
    code, out, err = _run(monkeypatch, capsys, ["--help"])
    assert code == 0
    assert "--transcribe" in out and "--language" in out
    assert not err


def test_unknown_option_is_not_abbreviated(monkeypatch, capsys):
    code, out, err = _run(monkeypatch, capsys, ["--device"])
    assert code == 2
    assert not out
    assert "--device" in err


def test_missing_selftest_file_uses_stderr(monkeypatch, capsys):
    code, out, err = _run(monkeypatch, capsys, ["--selftest"])
    assert code == 2
    assert not out
    assert "--selftest" in err


def test_language_before_transcribe_and_literal_option_filename(monkeypatch, capsys):
    code, out, _ = _run(monkeypatch, capsys, [
        "--language", "tr", "--transcribe", "--", "--language",
    ])
    assert code == 0
    assert json.loads(out) == {"file": "--language", "text": "said --language", "language": "tr"}


def test_language_between_files(monkeypatch, capsys):
    code, out, _ = _run(monkeypatch, capsys, [
        "--transcribe", "a.wav", "--language", "de", "b.wav",
    ])
    assert code == 0
    lines = [json.loads(line) for line in out.splitlines()]
    assert [(row["file"], row["language"]) for row in lines] == [("a.wav", "de"), ("b.wav", "de")]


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
