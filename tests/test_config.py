import importlib
import json
from pathlib import Path
from unittest.mock import patch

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


def test_load_utf8_bom_and_save_plain_utf8(config_cls, tmp_path):
    path = tmp_path / "config.json"
    path.write_text('{"language": "fr"}', encoding="utf-8-sig")

    settings = config_cls.load()
    assert settings.language == "fr"
    settings.save()
    assert json.loads(path.read_text(encoding="utf-8"))["language"] == "fr"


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


def test_save_twice_replaces_config_without_temp_files(config_cls, tmp_path):
    path = tmp_path / "nested" / "settings.json"
    settings = config_cls(language="en")
    settings.save(path)
    settings.language = "tr"
    settings.save(path)

    assert config_cls.load(path) == settings
    assert list(path.parent.iterdir()) == [path]


def test_failed_replace_preserves_previous_config(config_cls, tmp_path):
    path = tmp_path / "config.json"
    config_cls(language="fr").save()
    original = path.read_bytes()

    with patch("os.replace", side_effect=PermissionError("file locked")):
        with pytest.raises(PermissionError, match="file locked"):
            config_cls(language="de").save()

    assert path.read_bytes() == original
    assert list(tmp_path.iterdir()) == [path]


def test_incomplete_write_preserves_previous_config(config_cls, tmp_path):
    path = tmp_path / "config.json"
    config_cls(language="fr").save()
    original = path.read_bytes()

    def fail_write(data, stream, **kwargs):
        stream.write('{"language":')
        raise OSError("disk full")

    with patch("json.dump", side_effect=fail_write):
        with pytest.raises(OSError, match="disk full"):
            config_cls(language="de").save()

    assert path.read_bytes() == original
    assert list(tmp_path.iterdir()) == [path]
