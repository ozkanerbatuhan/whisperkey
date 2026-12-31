"""--transcribe: one JSON line per file on stdout, status text on stderr."""

import json
import struct
import sys
import wave
from pathlib import Path
from types import SimpleNamespace

import pytest

from whisperkey import __main__ as cli
from whisperkey import engine as engine_mod


def test_speak_writes_cleaned_sentences_with_configured_voice(monkeypatch, tmp_path):
    source = tmp_path / "notes.md"
    source.write_text("Hello **there**. Next sentence!", encoding="utf-8")
    voice_path = tmp_path / "voice.onnx"
    voice_path.touch()
    output = tmp_path / "notes.wav"
    calls = []
    pcm = struct.pack("=h", 140)

    def synthesize(part, *, syn_config):
        calls.append((part, syn_config.length_scale))
        yield SimpleNamespace(audio_int16_array=SimpleNamespace(tobytes=lambda: pcm))

    def load(path):
        assert Path(path) == voice_path
        return SimpleNamespace(config=SimpleNamespace(sample_rate=16_000), synthesize=synthesize)

    monkeypatch.setitem(sys.modules, "piper", SimpleNamespace(
        PiperVoice=SimpleNamespace(load=load), SynthesisConfig=SimpleNamespace
    ))
    monkeypatch.setattr(cli.Config, "load", classmethod(
        lambda cls: cls(tts_voice=str(voice_path), tts_speed=2.0)
    ))

    args = ["--speak", str(source), "--output", str(output)]
    assert cli.main(args) == 0
    assert calls == [("Hello there.", 0.5), ("Next sentence!", 0.5)]
    with wave.open(str(output), "rb") as wav:
        assert (wav.getnchannels(), wav.getsampwidth(), wav.getframerate()) == (1, 2, 16_000)
        samples = wav.readframes(wav.getnframes())
    sample = struct.pack("<h", 140)
    assert samples == sample + bytes(960 * 2) + sample
    before = output.read_bytes()
    assert cli.main(args) == 1
    assert output.read_bytes() == before


def test_speak_keeps_previous_file_when_synthesis_fails(monkeypatch, tmp_path):
    source = tmp_path / "notes.md"
    source.write_text("Hello there.", encoding="utf-8")
    output = tmp_path / "notes.wav"
    output.write_bytes(b"previous")
    voice_path = tmp_path / "voice.onnx"
    voice_path.touch()

    def fail(text, *, syn_config):
        raise RuntimeError("synthesis failed")

    voice = SimpleNamespace(config=SimpleNamespace(sample_rate=16_000), synthesize=fail)
    monkeypatch.setitem(sys.modules, "piper", SimpleNamespace(
        PiperVoice=SimpleNamespace(load=lambda path: voice), SynthesisConfig=SimpleNamespace
    ))
    monkeypatch.setattr(cli.Config, "load", classmethod(
        lambda cls: cls(tts_voice=str(voice_path))
    ))

    assert cli.main(["--speak", str(source), "--output", str(output), "--force"]) == 1
    assert output.read_bytes() == b"previous"
    assert set(tmp_path.iterdir()) == {source, output, voice_path}


@pytest.mark.parametrize(("content", "message"), [
    (None, "input file not found"),
    ("\n", "nothing to read"),
    ("Hello.", "Piper voice not found"),
])
def test_speak_reports_invalid_inputs(monkeypatch, tmp_path, capsys, content, message):
    source = tmp_path / "notes.md"
    output = tmp_path / "notes.wav"
    if content is not None:
        source.write_text(content, encoding="utf-8")
    monkeypatch.setattr(cli.Config, "load", classmethod(
        lambda cls: cls(tts_voice=str(tmp_path / "missing.onnx"))
    ))

    assert cli.main(["--speak", str(source), "--output", str(output)]) == 1
    assert message in capsys.readouterr().err
    assert not output.exists()


def test_speak_kokoro_writes_24khz_wav_and_respects_force(monkeypatch, tmp_path):
    np = pytest.importorskip("numpy")
    source = tmp_path / "notes.md"
    source.write_text("Hello **there**. Next sentence!", encoding="utf-8")
    model = tmp_path / "kokoro-v1.0.onnx"
    voices = tmp_path / "voices-v1.0.bin"
    model.touch()
    voices.touch()
    output = tmp_path / "notes.wav"
    calls = []

    class FakeKokoro:
        def __init__(self, model_path, voices_path):
            assert Path(model_path) == model
            assert Path(voices_path) == voices

        def create(self, text, *, voice, speed, lang):
            calls.append((text, voice, speed, lang))
            return np.array([0.5, 1.5, -1.5], dtype=np.float32), 24_000

    monkeypatch.setitem(sys.modules, "piper", None)
    monkeypatch.setitem(sys.modules, "kokoro_onnx", SimpleNamespace(Kokoro=FakeKokoro))
    monkeypatch.setattr(cli.Config, "load", classmethod(lambda cls: cls(
        tts_engine="kokoro",
        tts_kokoro_model=str(model),
        tts_kokoro_voices=str(voices),
        tts_kokoro_voice="af_heart",
        tts_kokoro_lang="en-us",
        tts_speed=2.5,  # Kokoro caps both synthesis and the pause between sentences at 2x.
    )))

    args = ["--speak", str(source), "--output", str(output)]
    assert cli.main(args) == 0
    assert calls == [
        ("Hello there.", "af_heart", 2.0, "en-us"),
        ("Next sentence!", "af_heart", 2.0, "en-us"),
    ]
    with wave.open(str(output), "rb") as wav:
        assert (wav.getnchannels(), wav.getsampwidth(), wav.getframerate()) == (1, 2, 24_000)
        samples = wav.readframes(wav.getnframes())
    pcm = struct.pack("<3h", 16383, 32767, -32767)
    assert samples == pcm + bytes(1440 * 2) + pcm
    before = output.read_bytes()
    assert cli.main(args) == 1
    assert output.read_bytes() == before


def test_speak_kokoro_keeps_previous_file_when_synthesis_fails(monkeypatch, tmp_path):
    source = tmp_path / "notes.md"
    source.write_text("Hello there.", encoding="utf-8")
    output = tmp_path / "notes.wav"
    output.write_bytes(b"previous")
    model = tmp_path / "kokoro-v1.0.onnx"
    voices = tmp_path / "voices-v1.0.bin"
    model.touch()
    voices.touch()

    class FailingKokoro:
        def __init__(self, model_path, voices_path):
            pass

        def create(self, text, *, voice, speed, lang):
            raise RuntimeError("synthesis failed")

    monkeypatch.setitem(sys.modules, "kokoro_onnx", SimpleNamespace(Kokoro=FailingKokoro))
    monkeypatch.setattr(cli.Config, "load", classmethod(lambda cls: cls(
        tts_engine="kokoro",
        tts_kokoro_model=str(model),
        tts_kokoro_voices=str(voices),
    )))

    assert cli.main(["--speak", str(source), "--output", str(output), "--force"]) == 1
    assert output.read_bytes() == b"previous"
    assert set(tmp_path.iterdir()) == {source, output, model, voices}


@pytest.mark.parametrize(("have_model", "have_voices", "message"), [
    (False, False, "Kokoro model not found"),
    (True, False, "Kokoro voices file not found"),
    (True, True, "Kokoro text-to-speech dependency"),
])
def test_speak_kokoro_reports_missing_assets_and_dependency(
    monkeypatch, tmp_path, capsys, have_model, have_voices, message
):
    source = tmp_path / "notes.md"
    source.write_text("Hello.", encoding="utf-8")
    output = tmp_path / "notes.wav"
    model = tmp_path / "kokoro-v1.0.onnx"
    voices = tmp_path / "voices-v1.0.bin"
    if have_model:
        model.touch()
    if have_voices:
        voices.touch()
    monkeypatch.setitem(sys.modules, "kokoro_onnx", None)
    monkeypatch.setattr(cli.Config, "load", classmethod(lambda cls: cls(
        tts_engine="kokoro",
        tts_kokoro_model=str(model),
        tts_kokoro_voices=str(voices),
    )))

    assert cli.main(["--speak", str(source), "--output", str(output)]) == 1
    assert message in capsys.readouterr().err
    assert not output.exists()


class FakeEngine:
    def __init__(self, cfg):
        print("[whisperkey] model ready: fake")

    def transcribe(self, audio, language=None, *, word_timestamps=False):
        return SimpleNamespace(text=f"said {audio}", language=language or "en",
                               audio_sec=1.0, elapsed=0.1, segments=[(0.25, 1.0, " Hello")], words=[])

    def close(self):
        print("[whisperkey] model released")


def _run(monkeypatch, capsys, argv, *, transcript=None, replacements=None):
    monkeypatch.setattr(engine_mod, "Engine", FakeEngine)
    monkeypatch.setattr(cli.Config, "load", classmethod(
        lambda cls: cls(replacements=replacements or {})
    ))
    if transcript is not None:
        monkeypatch.setattr(FakeEngine, "transcribe", lambda self, audio, language=None, **kwargs:
                            SimpleNamespace(text=transcript, language=language or "en"))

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
    assert "--format" in out and "txt" in out
    assert not err


def test_translate_opts_in_only_for_the_selected_file(monkeypatch, capsys):
    tasks = []

    class RecordingEngine(FakeEngine):
        def transcribe(self, audio, language=None, **kwargs):
            tasks.append(kwargs.get("task", "transcribe"))
            return super().transcribe(audio, language)

    monkeypatch.setattr(engine_mod, "Engine", RecordingEngine)
    monkeypatch.setattr(cli.Config, "load", classmethod(lambda cls: cls(model="tiny")))
    monkeypatch.setattr(cli, "_load_mono", lambda path, rate: path)

    assert cli.main(["--transcribe", "--translate", "--language", "tr", "speech.wav"]) == 0
    assert cli.main(["--transcribe", "speech.wav"]) == 0
    assert tasks == ["translate", "transcribe"]
    assert len(capsys.readouterr().out.splitlines()) == 2


def test_translate_requires_file_transcription(capsys):
    assert cli.main(["--translate"]) == 2
    assert "--transcribe" in capsys.readouterr().err


def test_translate_rejects_turbo_before_loading_audio(monkeypatch, capsys):
    monkeypatch.setattr(cli.Config, "load", classmethod(
        lambda cls: cls(model="large-v3-turbo")
    ))

    def unexpected(*args, **kwargs):
        pytest.fail("The engine and recording should not be opened.")

    monkeypatch.setattr(engine_mod, "Engine", unexpected)
    monkeypatch.setattr(cli, "_load_mono", unexpected)
    assert cli.main(["--transcribe", "--translate", "speech.wav"]) == 1
    out, err = capsys.readouterr()
    assert not out
    assert "turbo" in err and "medium" in err


def test_version_prints_and_does_not_load_config_or_the_model(monkeypatch, capsys):
    monkeypatch.setattr(
        cli.Config, "load",
        classmethod(lambda cls: (_ for _ in ()).throw(AssertionError("config loaded"))),
    )
    monkeypatch.setattr(
        engine_mod, "Engine",
        lambda cfg: (_ for _ in ()).throw(AssertionError("model loaded")),
    )
    from whisperkey import __version__

    code = cli.main(["--version"])
    out, err = capsys.readouterr()
    assert code == 0
    assert out == f"whisperkey {__version__}\n"
    assert err == ""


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


def test_patterns_expand_in_place_and_keep_unmatched_errors(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    for name in ("b.wav", "a.wav", "other.mp3"):
        (tmp_path / name).touch()
    code, out, err = _run(monkeypatch, capsys, [
        "--transcribe", "missing.wav", "*.wav", "*.flac", "other.mp3",
    ])
    assert code == 0
    assert [json.loads(line) for line in out.splitlines()] == [
        {"file": "missing.wav", "error": "cannot open"},
        {"file": "a.wav", "text": "said a.wav", "language": "en"},
        {"file": "b.wav", "text": "said b.wav", "language": "en"},
        {"file": "*.flac", "error": "no files match"},
        {"file": "other.mp3", "text": "said other.mp3", "language": "en"},
    ]
    assert err.count("model ready") == 1


def test_pattern_with_one_bad_match_still_succeeds(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    for name in ("message.wav", "missing.wav"):
        (tmp_path / name).touch()
    code, out, _ = _run(monkeypatch, capsys, ["--transcribe", "m[ei]ss???.wav"])
    assert code == 0
    assert [json.loads(line) for line in out.splitlines()] == [
        {"file": "message.wav", "text": "said message.wav", "language": "en"},
        {"file": "missing.wav", "error": "cannot open"},
    ]


def test_unmatched_pattern_is_nonzero(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    code, out, _ = _run(monkeypatch, capsys, ["--transcribe", "take?.wav"])
    assert code == 1
    assert json.loads(out) == {"file": "take?.wav", "error": "no files match"}


def test_existing_file_with_brackets_is_not_a_pattern(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    for name in ("take [1].wav", "take 1.wav"):
        (tmp_path / name).touch()
    code, out, _ = _run(monkeypatch, capsys, ["--transcribe", "take [1].wav"])
    assert code == 0
    assert json.loads(out)["file"] == "take [1].wav"


@pytest.mark.parametrize("error", [FileNotFoundError("missing file"), ValueError("invalid audio")])
def test_selftest_reports_input_errors(monkeypatch, capsys, error):
    def fail(path, rate):
        raise error

    monkeypatch.setattr(cli, "_load_mono", fail)
    assert cli._selftest("bad.wav", cli.Config()) == 1
    out, err = capsys.readouterr()
    assert not out
    assert err == f"cannot read bad.wav: {error}\n"


def test_selftest_reports_a_file_without_audio(monkeypatch, capsys):
    def decode_audio(path, sampling_rate):
        raise IndexError("tuple index out of range")

    monkeypatch.setitem(sys.modules, "faster_whisper", SimpleNamespace(decode_audio=decode_audio))
    assert cli._selftest("picture.png", cli.Config()) == 1
    assert capsys.readouterr().err == "cannot read picture.png: no audio in this file\n"


def test_selftest_propagates_model_errors(monkeypatch, capsys):
    def fail(self, audio):
        raise OSError("model unavailable")

    monkeypatch.setattr(FakeEngine, "transcribe", fail)
    with pytest.raises(OSError, match="model unavailable"):
        _run(monkeypatch, capsys, ["--selftest", "example.wav"])


def test_selftest_uses_shared_loader(monkeypatch, capsys):
    code, out, _ = _run(monkeypatch, capsys, ["--selftest", "example.wav"])
    assert code == 0
    assert "said example.wav" in out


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


@pytest.mark.parametrize("raw", [False, True])
def test_txt_matches_json_in_utf8(raw, tmp_path, monkeypatch, capsys):
    audio = tmp_path / "talk.wav"
    original = "Café jason. Thanks for watching!"
    args = ["--transcribe", "--format", "txt", str(audio)]
    code, out, _ = _run(monkeypatch, capsys, args + (["--raw"] if raw else []),
                        transcript=original, replacements={"jason": "JSON"})
    assert code == 0
    line = json.loads(out)
    assert line["text"] == (original if raw else "Café JSON.")
    assert line["output"] == str(tmp_path / "talk.txt")
    assert Path(line["output"]).read_bytes() == (line["text"] + "\n").encode("utf-8")


def test_txt_translation_needs_no_word_times_or_segments(tmp_path, monkeypatch, capsys):
    def translate(self, audio, language, *, word_timestamps, task):
        assert (language, word_timestamps, task) == ("tr", False, "translate")
        return SimpleNamespace(text="Hello.\r\n\n", language=language)

    monkeypatch.setattr(engine_mod, "Engine", FakeEngine)
    monkeypatch.setattr(FakeEngine, "transcribe", translate)
    monkeypatch.setattr(cli.Config, "load", classmethod(lambda cls: cls(model="tiny")))
    monkeypatch.setattr(cli, "_load_mono", lambda path, rate: path)
    audio = tmp_path / "talk.wav"
    assert cli.main(["--transcribe", "--translate", "--language", "tr",
                     "--format", "txt", str(audio)]) == 0
    assert json.loads(capsys.readouterr().out)["text"] == "Hello."
    assert audio.with_suffix(".txt").read_bytes() == b"Hello.\n"


@pytest.mark.parametrize("transcript", ["", "Thanks for watching!"])
def test_txt_without_speech_creates_empty_file(transcript, tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    code, out, _ = _run(monkeypatch, capsys, ["--transcribe", "--format", "txt", "quiet.wav"],
                        transcript=transcript)
    assert code == 0
    line = json.loads(out)
    assert line["text"] == "" and line["output"] == "quiet.txt"
    assert Path("quiet.txt").read_bytes() == b""


@pytest.mark.parametrize("fmt", ["srt", "txt"])
def test_transcribe_output_and_overwrite(fmt, tmp_path, monkeypatch, capsys):
    audio = tmp_path / "talk.en.wav"
    audio.touch()
    output = audio.with_suffix("." + fmt)
    args = ["--transcribe", "--format", fmt, str(audio)]
    output.write_text("original", encoding="utf-8")
    code, out, _ = _run(monkeypatch, capsys, args)
    assert code == 1 and "--force" in json.loads(out)["error"]
    assert output.read_text(encoding="utf-8") == "original"

    code, out, _ = _run(monkeypatch, capsys, [*args, "--force"])
    assert code == 0
    assert json.loads(out) == {"file": str(audio), "text": f"said {audio}",
                               "language": "en", "output": str(output)}
    expected = f"said {audio}\n" if fmt == "txt" else "1\n00:00:00,250 --> 00:00:01,000\nHello\n\n"
    assert output.read_bytes() == expected.encode("utf-8")


def test_txt_force_keeps_first_output_for_same_stem(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    code, out, _ = _run(monkeypatch, capsys, [
        "--transcribe", "--format", "txt", "--force", "talk.wav", "talk.mp3", "later.wav",
    ])
    first, collision, later = map(json.loads, out.splitlines())
    assert code == 0 and first["output"] == "talk.txt"
    assert "already written in this run" in collision["error"]
    assert Path("talk.txt").read_bytes() == b"said talk.wav\n"
    assert later["output"] == "later.txt"


def test_force_does_not_replace_subtitles_written_earlier_in_the_batch(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.chdir(tmp_path)
    normcase = cli.os.path.normcase
    monkeypatch.setattr(cli.os.path, "normcase", lambda path: normcase(path).casefold())

    def transcribe(self, audio, language=None, *, word_timestamps=False):
        label = Path(audio).name
        return SimpleNamespace(
            text=label, language=language or "en", audio_sec=1.0, elapsed=0.1,
            segments=[(0.25, 1.0, label)], words=[],
        )

    monkeypatch.setattr(FakeEngine, "transcribe", transcribe)
    code, out, _ = _run(monkeypatch, capsys, [
        "--transcribe", "--format", "srt", "--force",
        "Talk.wav", "talk.mp3", "later.wav",
    ])

    first, collision, later = [json.loads(line) for line in out.splitlines()]
    assert code == 0
    assert first["output"] == "Talk.srt"
    assert "already written in this run" in collision["error"]
    assert later["output"] == "later.srt"
    subtitles = (tmp_path / "Talk.srt").read_text(encoding="utf-8")
    assert "Talk.wav" in subtitles
    assert "talk.mp3" not in subtitles
    assert (tmp_path / "later.srt").is_file()


def test_vtt_continues_after_collision(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "a.vtt").touch()
    code, out, _ = _run(monkeypatch, capsys, ["--transcribe", "a.wav", "--format", "vtt", "b.wav"])
    first, second = map(json.loads, out.splitlines())
    assert code == 0 and "error" in first
    assert second["output"] == "b.vtt"
    assert (tmp_path / "b.vtt").read_text(encoding="utf-8").startswith("WEBVTT\n\n")


def test_force_cannot_replace_input(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    source = tmp_path / "talk.srt"
    source.write_bytes(b"recording")
    code, out, _ = _run(monkeypatch, capsys, ["--transcribe", "--format", "srt", "--force", "talk.srt"])
    assert code == 1 and "error" in json.loads(out)
    assert source.read_bytes() == b"recording"


@pytest.mark.parametrize("fmt", ["srt", "vtt"])
@pytest.mark.parametrize("raw", [False, True])
def test_subtitle_cleanup_across_segments(fmt, raw, tmp_path, monkeypatch, capsys):
    # The pause and the segment boundary both fall inside "get hub".
    groups = [
        [(0.1, 0.5, "Use"), (1.6, 2.0, " get")],
        [(3.2, 3.6, " hub."), (4.0, 4.8, " JS.")],
        [(5.0, 6.0, " Thanks for watching!")],
    ]
    segments = [(g[0][0], g[-1][1], "".join(w[2] for w in g)) for g in groups]
    result = SimpleNamespace(text="".join(s[2] for s in segments), language="en",
                             audio_sec=6.0, segments=segments, words=groups)
    monkeypatch.setattr(FakeEngine, "transcribe", lambda *args, **kwargs: result)
    source = tmp_path / "talk.wav"
    argv = ["--transcribe", "--format", fmt, str(source)]
    code, out, _ = _run(monkeypatch, capsys, argv + (["--raw"] if raw else []),
                        replacements={"get hub": "GitHub", "JS": "Java Script"})
    assert code == 0
    text = json.loads(out)["text"]
    cues = source.with_suffix("." + fmt).read_text(encoding="utf-8").replace(",", ".")
    if raw:
        assert text == result.text
        assert "\nget\n" in cues and "\nhub.\n" in cues
        assert "JS." in cues and "Thanks for watching!" in cues
    else:
        assert text == "Use GitHub. Java Script."
        assert "00:00:01.600 --> 00:00:03.600\nGitHub." in cues
        assert "00:00:04.000 --> 00:00:04.800\nJava Script." in cues
        assert "Thanks" not in cues


@pytest.mark.parametrize("fmt", [None, "txt", "srt", "vtt"])
def test_subtitle_mode_requests_word_timestamps_and_uses_them(
    fmt, tmp_path, monkeypatch, capsys
):
    seen = []

    def transcribe(self, audio, language=None, *, word_timestamps=False):
        seen.append(word_timestamps)
        return SimpleNamespace(
            text="First. Second.", language="en", audio_sec=5.0,
            segments=[(0, 5.5, "First. Second.")],
            words=[[(0.1, 0.6, "First."), (1.8, 5.5, " Second.")]],
        )

    source = tmp_path / "speech.wav"
    monkeypatch.setattr(FakeEngine, "transcribe", transcribe)
    args = ["--transcribe", str(source)]
    if fmt:
        args += ["--format", fmt]

    code, out, _ = _run(monkeypatch, capsys, args)

    assert code == 0
    assert seen == [fmt in ("srt", "vtt")]
    assert json.loads(out)["text"] == "First. Second."
    if fmt in ("srt", "vtt"):
        subtitles = source.with_suffix(f".{fmt}").read_text(encoding="utf-8")
        sep = "," if fmt == "srt" else "."
        assert subtitles.count("-->") == 2
        assert f"00:00:00{sep}100 --> 00:00:00{sep}600\nFirst." in subtitles
        assert f"00:00:01{sep}800 --> 00:00:05{sep}000\nSecond." in subtitles


def test_unknown_language_stops_before_transcription(monkeypatch, capsys):
    monkeypatch.setattr(cli, "_transcribe", lambda *a, **kw: pytest.fail("started transcription"))
    assert cli.main(["--transcribe", "--language", "english", "talk.wav"]) == 2
    out, err = capsys.readouterr()
    assert not out
    assert "--language" in err and "english" in err


@pytest.mark.parametrize(("code", "expected"), [("EN", "en"), ("auto", "auto")])
def test_language_code_normalization(monkeypatch, capsys, code, expected):
    status, out, _ = _run(monkeypatch, capsys, ["--transcribe", "--language", code, "talk.wav"])
    assert status == 0
    assert json.loads(out)["language"] == expected
