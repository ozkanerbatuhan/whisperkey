"""--doctor: a short, safe setup report that survives broken parts."""

import json
import sys
from types import SimpleNamespace

import pytest

from whisperkey import __main__ as cli
from whisperkey import __version__, doctor
from whisperkey import engine as engine_mod
from whisperkey import model_download as download_mod


@pytest.fixture
def data(monkeypatch, tmp_path):
    home = tmp_path / "Alice"
    base = home / "AppData" / "Local" / "whisperkey"
    base.mkdir(parents=True)
    models = base / "models"
    models.mkdir()
    config = base / "config.json"
    monkeypatch.setattr(doctor.Path, "home", classmethod(lambda cls: home))
    monkeypatch.setattr(doctor, "CONFIG_PATH", config)
    monkeypatch.setattr(doctor, "DATA_DIR", base)
    monkeypatch.setattr(doctor, "MODEL_DIR", models)
    monkeypatch.setattr(doctor, "gpu_status", lambda cfg: "CUDA available (1 device(s); compute float16)")
    monkeypatch.setattr(doctor, "model_downloaded", lambda name, model_dir=models: "downloaded")
    return SimpleNamespace(home=home, base=base, models=models, config=config)


def _audio(monkeypatch, devices):
    monkeypatch.setitem(sys.modules, "whisperkey.audio", SimpleNamespace(list_devices=devices))


def test_doctor_reports_everything_present(data, monkeypatch, capsys):
    data.config.write_text(json.dumps({
        "model": "large-v3-turbo",
        "input_device": "USB Mic",
        "tts_voice": "voices/en.onnx",
        "voice_model": "voices/vosk-model-small-en-us-0.15",
        "voice_command_model": "base",
    }), encoding="utf-8")
    voices = data.base / "voices"
    voices.mkdir()
    (voices / "en.onnx").touch()
    (voices / "vosk-model-small-en-us-0.15").mkdir()
    _audio(monkeypatch, lambda: [(0, "USB Mic", 1), (1, "Realtek Audio", 2)])

    assert cli.main(["--doctor"]) == 0
    out, err = capsys.readouterr()
    assert not err
    assert f"whisperkey {__version__}" in out
    assert "Python" in out
    assert "data folder: ~/AppData/Local/whisperkey" in out
    assert str(data.home) not in out
    assert "config.json: read without warnings" in out
    assert "whisper model: large-v3-turbo (downloaded)" in out
    assert "GPU: CUDA available (1 device(s); compute float16)" in out
    assert "microphones:" in out
    assert "  [0] USB Mic (1 channels)" in out
    assert "  [1] Realtek Audio (2 channels)" in out
    assert "selected microphone: USB Mic [0]" in out
    assert "read-aloud voice: voices/en.onnx (found)" in out
    assert "voice-command model: voices/vosk-model-small-en-us-0.15 (found)" in out
    assert "voice-command Whisper model: base (downloaded)" in out


def test_doctor_reports_no_model_and_missing_assets(data, monkeypatch, capsys):
    data.config.write_text(json.dumps({
        "model": "large-v3-turbo",
        "tts_voice": "voices/missing.onnx",
        "voice_model": "voices/missing-vosk",
        "voice_command_model": "base",
    }), encoding="utf-8")
    monkeypatch.setattr(doctor, "model_downloaded", lambda name, model_dir=None: "not downloaded")
    monkeypatch.setattr(doctor, "gpu_status", lambda cfg: "unavailable (no CUDA device found; CPU will be used)")
    _audio(monkeypatch, lambda: [])

    assert cli.main(["--doctor"]) == 0
    out = capsys.readouterr().out
    assert "config.json: read without warnings" in out
    assert "whisper model: large-v3-turbo (not downloaded)" in out
    assert "GPU: unavailable (no CUDA device found; CPU will be used)" in out
    assert "microphones: none found" in out
    assert "read-aloud voice: voices/missing.onnx (missing)" in out
    assert "voice-command model: voices/missing-vosk (missing)" in out
    assert "voice-command Whisper model: base (not downloaded)" in out


def test_doctor_reports_no_microphone_and_missing_selection(data, monkeypatch, capsys):
    data.config.write_text(json.dumps({"input_device": "Broken Mic"}), encoding="utf-8")
    _audio(monkeypatch, lambda: [])

    assert cli.main(["--doctor"]) == 0
    assert "microphones: none found" in capsys.readouterr().out

    _audio(monkeypatch, lambda: [(0, "Realtek Audio", 2)])
    assert cli.main(["--doctor"]) == 0
    assert 'selected microphone: "Broken Mic" (not found; using system default)' in capsys.readouterr().out

    _audio(monkeypatch, lambda: (_ for _ in ()).throw(RuntimeError("PortAudio init failed")))
    assert cli.main(["--doctor"]) == 0
    assert "microphones: could not list (RuntimeError: PortAudio init failed)" in capsys.readouterr().out


def test_doctor_survives_broken_config_json(data, monkeypatch, capsys):
    data.config.write_text("{not valid json", encoding="utf-8")
    _audio(monkeypatch, lambda: [(0, "Realtek Audio", 2)])

    assert cli.main(["--doctor"]) == 0
    out = capsys.readouterr().out
    assert "config.json: 1 warning(s)" in out
    assert "could not read config.json" in out
    assert "using defaults" in out
    assert "whisper model: large-v3-turbo (downloaded)" in out
    assert "GPU: CUDA available" in out
    assert "microphones:" in out
    assert "selected microphone: system default" in out


def test_doctor_reports_config_warnings_and_continues(data, monkeypatch, capsys):
    data.config.write_text(json.dumps({"model": "tiny", "modle": "base", "beam_size": 0}), encoding="utf-8")
    _audio(monkeypatch, lambda: [])

    assert cli.main(["--doctor"]) == 0
    out = capsys.readouterr().out
    assert "config.json: 2 warning(s)" in out
    assert "unknown setting 'modle'" in out
    assert "beam_size is out of range" in out
    assert "whisper model: tiny (downloaded)" in out
    assert "microphones: none found" in out


def test_doctor_does_not_print_private_settings(data, monkeypatch, capsys):
    secrets = [
        "SECRET_PROMPT_TEXT", "SECRET_HEARD", "SECRET_WRITTEN", "SECRET_WAKE_NAME",
        "SECRET_PHRASE", "SECRET_SOURCE.txt", "SECRET_TARGET.json", "SECRET_FOLDER",
        "SECRET_APP.exe",
    ]
    data.config.write_text(json.dumps({
        "initial_prompt": "SECRET_PROMPT_TEXT",
        "replacements": {"SECRET_HEARD": "SECRET_WRITTEN"},
        "voice_name": "SECRET_WAKE_NAME",
        "voice_phrases": {"dictate": ["SECRET_PHRASE"]},
        "tts_source": "SECRET_SOURCE.txt",
        "voice_target": "SECRET_TARGET.json",
        "claude_folder": "SECRET_FOLDER",
        "app_rules": {"SECRET_APP.exe": {"copy_only": True}},
    }), encoding="utf-8")
    _audio(monkeypatch, lambda: [])

    assert cli.main(["--doctor"]) == 0
    out, err = capsys.readouterr()
    for secret in secrets:
        assert secret not in out
        assert secret not in err
    assert "config.json: read without warnings" in out


def test_doctor_continues_after_a_failing_check(data, monkeypatch, capsys):
    monkeypatch.setattr(doctor, "gpu_status", lambda cfg: (_ for _ in ()).throw(RuntimeError("boom_cuda")))
    _audio(monkeypatch, lambda: [])

    assert cli.main(["--doctor"]) == 0
    out = capsys.readouterr().out
    assert "GPU: error (RuntimeError: boom_cuda)" in out
    assert "microphones: none found" in out
    assert "read-aloud voice:" in out


def test_doctor_explains_why_cuda_is_unavailable(monkeypatch):
    cfg = doctor.Config(device="auto")
    monkeypatch.setitem(sys.modules, "ctranslate2", None)
    assert "unavailable" in doctor.gpu_status(cfg)

    monkeypatch.setitem(sys.modules, "ctranslate2", SimpleNamespace(get_cuda_device_count=lambda: 0))
    assert "no CUDA device found" in doctor.gpu_status(cfg)

    monkeypatch.setitem(sys.modules, "ctranslate2", SimpleNamespace(get_cuda_device_count=lambda: 1))
    monkeypatch.setattr(engine_mod, "free_vram_mb", lambda: 5000)
    assert "CUDA available" in doctor.gpu_status(cfg)
    assert "compute float16" in doctor.gpu_status(cfg)

    cfg.device = "cpu"
    assert "config device is cpu" in doctor.gpu_status(cfg)


def test_model_downloaded_inspects_the_hub_cache_without_importing_models(tmp_path):
    cache = tmp_path / "models"
    snapshot = cache / "models--Systran--faster-whisper-tiny" / "snapshots" / "abc123"
    snapshot.mkdir(parents=True)
    for name in ("model.bin", "config.json", "tokenizer.json", "vocabulary.json"):
        (snapshot / name).touch()
    assert doctor.model_downloaded("tiny", cache) == "downloaded"
    assert doctor.model_downloaded("medium", cache) == "not downloaded"

    local = tmp_path / "custom-model"
    local.mkdir()
    (local / "model.bin").touch()
    (local / "config.json").touch()
    assert doctor.model_downloaded(str(local), cache) == "downloaded (local folder)"


def test_doctor_works_while_tray_running_and_loads_no_model(data, monkeypatch, capsys):
    def forbidden(*args, **kwargs):
        pytest.fail("--doctor must not take the tray lock or load a model")

    monkeypatch.setitem(sys.modules, "whisperkey.single_instance", SimpleNamespace(acquire=forbidden))
    monkeypatch.setitem(sys.modules, "whisperkey.app", SimpleNamespace(App=forbidden))
    monkeypatch.setattr(engine_mod, "Engine", forbidden)
    monkeypatch.setattr(download_mod, "model_path", forbidden)
    _audio(monkeypatch, lambda: [])

    assert cli.main(["--doctor"]) == 0
    assert "whisper model:" in capsys.readouterr().out


def test_doctor_flag_is_exclusive(data, capsys):
    assert cli.main(["--doctor", "--devices"]) == 2
    assert "--doctor" in capsys.readouterr().err
