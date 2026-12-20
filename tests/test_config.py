import importlib
import json
from pathlib import Path

import pytest


@pytest.fixture
def config_cls(tmp_path, monkeypatch):
    with monkeypatch.context() as patch:
        patch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "src"))
        patch.setenv("WHISPERKEY_HOME", str(tmp_path))
        from whisperkey import config

        # load and save bind their default paths when the class is defined.
        importlib.reload(config)
        assert config.CONFIG_PATH == tmp_path / "config.json"
        yield config.Config
    importlib.reload(config)


def test_missing_file_uses_defaults(config_cls):
    assert config_cls.load() == config_cls()


def test_invalid_json_uses_defaults(config_cls, tmp_path):
    (tmp_path / "config.json").write_text('{"language":', encoding="utf-8")
    assert config_cls.load() == config_cls()


@pytest.mark.parametrize("value", [[], "text", None, 1, False])
def test_non_object_json_warns_and_uses_defaults(config_cls, tmp_path, capsys, value):
    path = tmp_path / "config.json"
    original = json.dumps(value)
    path.write_text(original, encoding="utf-8")

    assert config_cls.load() == config_cls()
    assert "using defaults" in capsys.readouterr().out
    assert path.read_text(encoding="utf-8") == original


def test_unknown_setting_survives_edit(config_cls, tmp_path):
    path = tmp_path / "config.json"
    path.write_text('{"language": "fr", "future": {"enabled": true}}', encoding="utf-8")
    settings = config_cls.load()
    assert settings.language == "fr"

    settings.language = "de"
    settings.save()
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["language"] == "de"
    assert saved["future"] == {"enabled": True}


def test_wrong_type_does_not_discard_other_settings(config_cls, tmp_path):
    path = tmp_path / "config.json"
    path.write_text('{"beam_size": "bad", "language": "fr"}', encoding="utf-8")
    assert config_cls.load().language == "fr"


def test_save_and_reload(config_cls, tmp_path):
    settings = config_cls(language="tr", voice_phrases={"stop": ["dur", "bitir"]})
    settings.save()

    saved = json.loads((tmp_path / "config.json").read_text(encoding="utf-8"))
    assert saved["voice_phrases"] == settings.voice_phrases
    assert config_cls.load() == settings


def test_wake_word_defaults_and_round_trip(config_cls):
    settings = config_cls.load()
    assert settings.wake_word == {"enabled": False, "phrase": ""}
    settings.wake_word = {"enabled": True, "phrase": "hey whisper"}
    settings.save()
    assert config_cls.load().wake_word == settings.wake_word


def test_wake_window_defaults_and_saved_values(config_cls):
    settings = config_cls.load()
    assert (settings.wake_initial_timeout, settings.wake_silence,
            settings.wake_max_duration) == (8.0, 1.5, 60.0)
    settings.wake_initial_timeout = 5
    settings.wake_silence = 2
    settings.wake_max_duration = 30
    settings.save()
    assert config_cls.load() == settings


def test_wake_verification_and_limit_defaults(config_cls, tmp_path):
    cfg = config_cls.load()
    assert (cfg.wake_verify, cfg.wake_similarity, cfg.wake_limit, cfg.wake_window) == (
        True, 0.6, 3, 600.0,
    )
    cfg.wake_verify = False
    cfg.wake_similarity = 0.8
    cfg.wake_limit = 5
    cfg.wake_window = 120
    cfg.save()
    assert config_cls.load() == cfg
    (tmp_path / "config.json").write_text(
        '{"wake_verify": null, "wake_similarity": 2, "wake_limit": true, "wake_window": -1}',
        encoding="utf-8",
    )
    assert config_cls.load() == config_cls()
