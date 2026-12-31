import importlib
import json
import sys
from pathlib import Path
from unittest.mock import patch

import pytest


@pytest.fixture
def config_module(tmp_path, monkeypatch):
    with monkeypatch.context() as patch:
        patch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "src"))
        patch.setenv("WHISPERKEY_HOME", str(tmp_path))
        if sys.platform.startswith("linux"):
            # Linux's dumpkeys needs a privileged console. Keep the shortcut
            # parser and config validation real, replacing just the key map.
            scan_codes = {
                "ctrl": (29,), "control": (29,), "left ctrl": (29,), "alt": (56,),
                "shift": (42,), "v": (47,), "insert": (110,),
            }

            def lookup(key):
                if key not in scan_codes:
                    raise ValueError(f"Unknown key {key!r}")
                return scan_codes[key]

            patch.setattr("keyboard.key_to_scan_codes", lookup)
        from whisperkey import config

        # load and save bind their default paths when the class is defined.
        importlib.reload(config)
        assert config.CONFIG_PATH == tmp_path / "config.json"
        yield config
    importlib.reload(config)


@pytest.fixture
def config_cls(config_module):
    return config_module.Config


def test_missing_file_uses_defaults(config_cls):
    assert config_cls.load() == config_cls()


def test_macos_package_data_dir_and_overrides(config_module, tmp_path, monkeypatch):
    home = tmp_path / "home"
    with monkeypatch.context() as env:
        env.setattr("sys.platform", "darwin")
        env.setattr(Path, "home", staticmethod(lambda: home))
        env.delenv("WHISPERKEY_HOME")
        env.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
        package = tmp_path / "site-packages" / "whisperkey" / "config.py"
        env.setattr(config_module, "__file__", str(package))
        assert config_module._data_dir() == home / "Library" / "Application Support" / "whisperkey"

        (tmp_path / "pyproject.toml").touch()
        env.setattr(config_module, "__file__", str(tmp_path / "src" / "whisperkey" / "config.py"))
        assert config_module._data_dir() == tmp_path.resolve()
        env.setenv("WHISPERKEY_HOME", str(tmp_path / "custom"))
        assert config_module._data_dir() == tmp_path / "custom"


def test_invalid_json_uses_defaults(config_cls, tmp_path):
    (tmp_path / "config.json").write_text('{"language":', encoding="utf-8")
    assert config_cls.load() == config_cls()


def test_broken_config_survives_the_next_save(config_cls, tmp_path, capsys):
    path = tmp_path / "config.json"
    original = '{"hotkey": "f7" "language": "fr"}'
    path.write_text(original, encoding="utf-8")

    settings = config_cls.load()
    settings.save()

    copy = tmp_path / "config.json.broken"
    assert copy.read_text(encoding="utf-8") == original
    assert str(copy) in capsys.readouterr().out


def test_broken_config_copy_never_overwrites_an_older_copy(config_cls, tmp_path):
    path = tmp_path / "config.json"
    original = '{"hotkey": "f7" "language": "fr"}'
    path.write_text(original, encoding="utf-8")
    older = tmp_path / "config.json.broken"
    older.write_text("older copy", encoding="utf-8")

    config_cls.load()

    assert older.read_text(encoding="utf-8") == "older copy"
    assert (tmp_path / "config.json.broken.1").read_text(encoding="utf-8") == original


def test_starting_again_with_the_same_broken_config_makes_one_copy(config_cls, tmp_path, capsys):
    path = tmp_path / "config.json"
    path.write_text('{"hotkey": "f7" "language": "fr"}', encoding="utf-8")

    for _ in range(3):
        config_cls.load()
        assert str(tmp_path / "config.json.broken") in capsys.readouterr().out

    assert sorted(p.name for p in tmp_path.iterdir()) == ["config.json", "config.json.broken"]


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


def test_unknown_setting_names_are_warned_and_kept(config_cls, tmp_path, capsys):
    path = tmp_path / "config.json"
    path.write_text(
        json.dumps({"hotkye": "f7", "beam_sise": 3, "zzz": 1, "language": "fr"}),
        encoding="utf-8",
    )
    settings = config_cls.load()
    assert settings.language == "fr"
    assert settings.hotkey == config_cls().hotkey
    warnings = capsys.readouterr().out
    assert "[warning] unknown setting 'hotkye', did you mean 'hotkey'?" in warnings
    assert "[warning] unknown setting 'beam_sise', did you mean 'beam_size'?" in warnings
    assert "[warning] unknown setting 'zzz'" in warnings
    settings.language = "de"
    settings.save()
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["hotkye"] == "f7"
    assert saved["beam_sise"] == 3
    assert saved["zzz"] == 1
    assert saved["language"] == "de"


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


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("sound_volume", -0.1),
        ("sound_volume", 1.1),
        ("tts_speed", 0),
        ("tts_speed", 0.7),
        ("tts_speed", 2.6),
        ("tts_speed", 3.5),
        ("beam_size", 0),
        ("voice_silence", 0),
        ("double_tap", -1),
        ("tap_threshold", 0),
        ("min_duration", -1),
        ("max_duration", -1),
        ("max_duration", float("nan")),
        ("max_duration", float("inf")),
        ("idle_unload_sec", -1),
        ("history_size", -1),
        ("min_duration", float("nan")),
        ("idle_unload_sec", float("inf")),
        ("samplerate", 0),
        ("overlay_offset", -5000),
        ("voice_start_timeout", -1),
        ("voice_start_timeout", 0),
        ("voice_max_duration", 0),
        ("voice_start_limit", -3),
        ("voice_rejection_limit", -1),
        ("voice_limit_window", -10),
    ],
)
def test_out_of_range_setting_warns_and_keeps_default(config_cls, tmp_path, capsys, key, value):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({key: value, "language": "fr"}), encoding="utf-8")

    settings = config_cls.load()

    assert getattr(settings, key) == getattr(config_cls(), key)
    assert settings.language == "fr"
    assert f"[warning] {key}" in capsys.readouterr().out


@pytest.mark.parametrize("volume", [0, 1])
@pytest.mark.parametrize("speed", [0.8, 2.5])
def test_numeric_range_boundaries_are_accepted(config_cls, tmp_path, capsys, volume, speed):
    path = tmp_path / "config.json"
    values = {"sound_volume": volume, "tts_speed": speed, "beam_size": 1, "idle_unload_sec": 0}
    path.write_text(json.dumps(values), encoding="utf-8")

    assert config_cls.load() == config_cls(**values)
    assert capsys.readouterr().out == ""


@pytest.mark.parametrize("duration", [0, 3.5, 60])
def test_key_duration_limit_loads_and_round_trips(config_cls, tmp_path, capsys, duration):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"max_duration": duration}), encoding="utf-8")
    settings = config_cls.load()
    assert settings.max_duration == duration
    assert capsys.readouterr().out == ""
    settings.save()
    assert config_cls.load().max_duration == duration


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("idle_unload_sec", 0),
        ("idle_unload_sec", 300),
        ("history_size", 0),
        ("tap_threshold", 0.4),
        ("tts_speed", 0.8),
        ("tts_speed", 2.5),
        ("voice_silence", 2.5),
        ("overlay_offset", 90),
        ("language", "fr"),  # not numeric at all
    ],
)
def test_check_number_accepts_in_range_values(config_module, key, value):
    assert config_module.check_number(key, value) is None


@pytest.mark.parametrize(
    ("key", "value", "message"),
    [
        ("idle_unload_sec", -5, "idle_unload_sec must be at least 0"),
        ("history_size", -1, "history_size must be at least 0"),
        ("tap_threshold", 0, "tap_threshold must be above 0"),
        ("voice_silence", -1, "voice_silence must be above 0"),
        ("tts_speed", 0.7, "tts_speed must be between 0.8 and 2.5"),
        ("tts_speed", 3.5, "tts_speed must be between 0.8 and 2.5"),
        ("sound_volume", 1.1, "sound_volume must be between 0 and 1"),
        ("tts_speed", float("nan"), "tts_speed must be between 0.8 and 2.5"),
        ("tap_threshold", float("inf"), "tap_threshold must be above 0"),
    ],
)
def test_check_number_rejects_out_of_range_values(config_module, key, value, message):
    # The Settings window shows this message and does not save.
    assert config_module.check_number(key, value) == message


def test_zero_is_kept_where_it_means_off_or_unlimited(config_cls, tmp_path, capsys):
    path = tmp_path / "config.json"
    values = {"overlay_offset": 0, "voice_start_limit": 0, "voice_rejection_limit": 0,
              "voice_limit_window": 0}
    path.write_text(json.dumps(values), encoding="utf-8")

    assert config_cls.load() == config_cls(**values)
    assert capsys.readouterr().out == ""


def test_save_and_reload(config_cls, tmp_path):
    settings = config_cls(language="tr", voice_phrases={"stop": ["dur", "bitir"]},
                          output_target="claude", claude_folder="projects",
                          claude_protocol_check=False,
                          voice_start_timeout=10.0, voice_max_duration=90.0)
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


@pytest.mark.parametrize("key,value", [
    ("sound_volume", "loud"), ("sound_volume", True), ("beam_size", "5"),
    ("beam_size", True), ("language_cycle", "en"), ("hotkey", None),
    ("voice", 1), ("voice_phrases", []),
])
def test_wrong_type_warns_and_keeps_default(config_cls, tmp_path, capsys, key, value):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({key: value, "language": "fr"}), encoding="utf-8")

    assert config_cls.load() == config_cls(language="fr")
    assert key in capsys.readouterr().out


def test_integer_volume_is_valid(config_cls, tmp_path, capsys):
    path = tmp_path / "config.json"
    path.write_text('{"sound_volume": 1}', encoding="utf-8")

    assert config_cls.load().sound_volume == 1
    assert not capsys.readouterr().out


def test_replacements_round_trip(config_cls):
    cfg = config_cls()
    cfg.replacements["get hub"] = "GitHub"
    cfg.save()
    assert config_cls.load().replacements == {"get hub": "GitHub"}
    assert config_cls().replacements == {}


def test_invalid_replacements_keep_other_settings(config_cls, tmp_path):
    path = tmp_path / "config.json"
    for table in (None, ["word"], {"": "insert"}, {"word": 123}):
        path.write_text(json.dumps({"replacements": table, "beam_size": 3}), encoding="utf-8")
        cfg = config_cls.load()
        assert cfg.replacements == {}
        assert cfg.beam_size == 3


@pytest.mark.parametrize("key,value", [
    ("device", "gpu"), ("compute_type", "fp16"), ("output_target", "unknown"),
    ("paste_keys", ""), ("paste_keys", " "), ("paste_keys", "  "), ("language", "english"),
    ("language_cycle", ["en", 2]), ("language_cycle", [""]), ("language_cycle", ["tr", " "]),
    ("language_cycle", ["auto", "english"]), ("language_cycle", [{}]),
])
def test_invalid_choice_or_blank_setting_warns_and_keeps_default(
    config_cls, tmp_path, capsys, key, value
):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({key: value, "beam_size": 3}), encoding="utf-8")

    assert config_cls.load() == config_cls(beam_size=3)
    assert f"[warning] {key}" in capsys.readouterr().out


@pytest.mark.parametrize("language,cycle", [
    ("az", []),
    ("auto", ["auto", "en", "tr"]),
    ("pt", ["pt", "zh", "ja", "es", "ar"]),
])
def test_valid_language_codes_are_accepted(config_cls, tmp_path, capsys, language, cycle):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"language": language, "language_cycle": cycle}), encoding="utf-8")

    assert config_cls.load() == config_cls(language=language, language_cycle=cycle)
    assert not capsys.readouterr().out


def test_every_offered_language_loads(config_cls, tmp_path, capsys):
    from whisperkey.config import LANGUAGE_CHOICES, LANGUAGES

    common = ("auto", "en", "es", "fr", "de", "it", "pt", "nl", "pl", "ru", "tr",
              "ar", "hi", "zh", "ja", "ko")
    assert LANGUAGE_CHOICES[:len(common)] == common
    assert set(LANGUAGE_CHOICES) == LANGUAGES
    path = tmp_path / "config.json"
    for code in LANGUAGE_CHOICES:
        path.write_text(json.dumps({"language": code}), encoding="utf-8")
        assert config_cls.load().language == code
    assert capsys.readouterr().out == ""


def test_load_normalizes_only_fixed_choices(config_cls, tmp_path, capsys):
    values = {
        "device": "CUDA", "compute_type": "Int8_Float16", "output_target": "Claude",
        "model": "Local/Custom", "language": "pt", "language_cycle": ["auto", "pt"],
        "paste_keys": "ctrl+shift+v",
    }
    (tmp_path / "config.json").write_text(json.dumps(values), encoding="utf-8")

    values.update(device="cuda", compute_type="int8_float16", output_target="claude")
    assert config_cls.load() == config_cls(**values)
    assert not capsys.readouterr().out


def test_invalid_paste_shortcut_uses_default(config_cls, tmp_path, capsys):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"paste_keys": "ctrl+vv", "beam_size": 3}), encoding="utf-8")

    assert config_cls.load() == config_cls(beam_size=3)
    assert "[warning] paste_keys" in capsys.readouterr().out


@pytest.mark.parametrize("modifier", ["strg", "shfit", "ctrl+shfit", "ctrl, shift"])
def test_unknown_copy_modifier_warns_and_uses_ctrl(config_cls, tmp_path, capsys, modifier):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"copy_modifier": modifier, "beam_size": 3}), encoding="utf-8")

    assert config_cls.load() == config_cls(copy_modifier="ctrl", beam_size=3)
    assert f"[warning] copy_modifier is invalid ({modifier!r}); using default" in capsys.readouterr().out


@pytest.mark.parametrize("modifier", ["", "shift", "control", "left ctrl", "ctrl+shift"])
def test_valid_copy_modifier_is_preserved(config_cls, tmp_path, capsys, modifier):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"copy_modifier": modifier}), encoding="utf-8")

    assert config_cls.load().copy_modifier == modifier
    assert "copy_modifier" not in capsys.readouterr().out


@pytest.mark.parametrize("modifier", ["strg", "shfit", "ctrl+shfit", "ctrl, shift"])
def test_unknown_translate_modifier_warns_and_stays_off(config_cls, tmp_path, capsys, modifier):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"translate_modifier": modifier, "beam_size": 3}), encoding="utf-8")

    assert config_cls.load() == config_cls(translate_modifier="", beam_size=3)
    assert f"[warning] translate_modifier is invalid ({modifier!r}); using default" in capsys.readouterr().out


@pytest.mark.parametrize("modifier", ["", "shift", "control", "left ctrl", "ctrl+shift"])
def test_valid_translate_modifier_is_preserved(config_cls, tmp_path, capsys, modifier):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"translate_modifier": modifier}), encoding="utf-8")

    assert config_cls.load().translate_modifier == modifier
    assert "translate_modifier" not in capsys.readouterr().out


def test_discover_only_paired_piper_voices(config_module, tmp_path):
    assert config_module.list_voices(tmp_path) == []
    voices = tmp_path / "voices"
    voices.mkdir()
    assert config_module.list_voices(tmp_path) == []
    for name in ("b.onnx", "b.onnx.json", "a.onnx", "a.onnx.json", "unpaired.onnx"):
        (voices / name).touch()
    assert config_module.list_voices(tmp_path) == ["voices/a.onnx", "voices/b.onnx"]


def test_single_voice_phrase_round_trips_as_one_item(config_cls, tmp_path, capsys):
    phrases = {"dictate": "hey there", "pause": ["wait", "hold on"], "send": []}
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"voice_phrases": phrases}), encoding="utf-8")

    cfg = config_cls.load()
    assert cfg.voice_phrases == {**phrases, "dictate": ["hey there"]}
    assert not capsys.readouterr().out
    cfg.save()
    assert json.loads(path.read_text(encoding="utf-8"))["voice_phrases"] == cfg.voice_phrases


def test_invalid_voice_overrides_warn_without_losing_valid_actions(config_cls, tmp_path, capsys):
    phrases = {"listen": "hey", "next": None, "read": ["ok", 3], "pause": " ", "done": "finish"}
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"voice_phrases": phrases, "beam_size": 3}), encoding="utf-8")

    cfg = config_cls.load()
    assert cfg.voice_phrases == {"listen": ["hey"], "done": ["finish"]}
    assert cfg.beam_size == 3
    warnings = capsys.readouterr().out
    assert "unknown action 'listen'" in warnings
    for action in ("next", "read", "pause"):
        assert f"for {action}" in warnings


def test_save_keeps_external_edits_made_after_load(config_cls, tmp_path):
    path = tmp_path / "config.json"
    path.write_text(
        json.dumps({"language": "auto", "language_cycle": ["auto", "en"]}),
        encoding="utf-8",
    )

    settings = config_cls.load()

    path.write_text(
        json.dumps({
            "language": "auto",
            "language_cycle": ["auto", "en", "tr"],
            "max_duration": 30,
            "future_flag": True,
        }),
        encoding="utf-8",
    )

    settings.language = "en"
    settings.save()
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["language"] == "en"
    assert saved["language_cycle"] == ["auto", "en", "tr"]
    assert saved["max_duration"] == 30
    assert saved["future_flag"] is True

    # A follow-up save must keep those external edits as well.
    settings.language = "auto"
    settings.save()
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["language"] == "auto"
    assert saved["language_cycle"] == ["auto", "en", "tr"]
    assert saved["max_duration"] == 30
    assert saved["future_flag"] is True


def test_save_keeps_external_key_deletions_made_after_load(config_cls, tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({
        "initial_prompt": "custom vocab", "max_duration": 30, "future_flag": True,
    }), encoding="utf-8")
    settings = config_cls.load()
    path.write_text('{"future_flag": true}', encoding="utf-8")

    # Changing the language twice must not restore the values removed on disk.
    for language in ("en", "auto"):
        settings.language = language
        settings.save()
        saved = json.loads(path.read_text(encoding="utf-8"))
        assert saved["language"] == language
        assert "initial_prompt" not in saved
        assert "max_duration" not in saved
        assert saved["beam_size"] == config_cls().beam_size
        assert saved["future_flag"] is True

    settings.max_duration = 45
    settings.save()
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["max_duration"] == 45
    assert "initial_prompt" not in saved


def test_save_prefers_in_memory_change_when_same_key_changed_in_both_places(config_cls, tmp_path):
    path = tmp_path / "config.json"
    path.write_text(
        json.dumps({"language": "auto", "language_cycle": ["auto", "en"]}),
        encoding="utf-8",
    )

    settings = config_cls.load()

    path.write_text(
        json.dumps({"language": "fr", "language_cycle": ["auto", "en", "tr"]}),
        encoding="utf-8",
    )

    settings.language = "en"
    settings.save()

    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["language"] == "en"
    assert saved["language_cycle"] == ["auto", "en", "tr"]


def test_save_keeps_external_edits_when_file_was_created_after_load(config_cls, tmp_path):
    path = tmp_path / "config.json"
    settings = config_cls.load()

    path.write_text(
        json.dumps({"max_duration": 45, "copy_modifier": "alt"}),
        encoding="utf-8",
    )

    settings.language = "tr"
    settings.save()

    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["language"] == "tr"
    assert saved["max_duration"] == 45
    assert saved["copy_modifier"] == "alt"


def test_save_preserves_file_broken_after_load_before_replacing(config_cls, tmp_path, capsys):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"language": "auto"}), encoding="utf-8")
    settings = config_cls.load()

    broken = '{"language": "auto", "language_cycle":'
    path.write_text(broken, encoding="utf-8")

    settings.language = "en"
    settings.save()

    copy = tmp_path / "config.json.broken"
    assert copy.read_text(encoding="utf-8") == broken
    assert str(copy) in capsys.readouterr().out
    assert json.loads(path.read_text(encoding="utf-8"))["language"] == "en"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["config.json", "config.json.broken"]


def test_save_preserves_non_object_file_written_after_load(config_cls, tmp_path, capsys):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"language": "auto"}), encoding="utf-8")
    settings = config_cls.load()

    path.write_text("[]", encoding="utf-8")

    settings.language = "en"
    settings.save()

    copy = tmp_path / "config.json.broken"
    assert copy.read_text(encoding="utf-8") == "[]"
    assert str(copy) in capsys.readouterr().out
    assert json.loads(path.read_text(encoding="utf-8"))["language"] == "en"


def test_save_refuses_to_overwrite_broken_file_if_backup_fails(config_module, config_cls, tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"language": "auto"}), encoding="utf-8")
    settings = config_cls.load()

    broken = '{"language":'
    path.write_text(broken, encoding="utf-8")

    with patch.object(config_module, "_preserve_broken", return_value=None):
        with pytest.raises(OSError):
            settings.save()

    assert path.read_text(encoding="utf-8") == broken
    assert list(tmp_path.iterdir()) == [path]


def test_failed_replace_during_merge_preserves_external_edits_and_allows_retry(config_cls, tmp_path):
    path = tmp_path / "config.json"
    path.write_text(
        json.dumps({"language": "auto", "language_cycle": ["auto", "en"]}),
        encoding="utf-8",
    )
    settings = config_cls.load()

    edited = json.dumps({"language": "auto", "language_cycle": ["auto", "en", "tr"]})
    path.write_text(edited, encoding="utf-8")

    settings.language = "en"
    with patch("os.replace", side_effect=PermissionError("file locked")):
        with pytest.raises(PermissionError, match="file locked"):
            settings.save()

    assert path.read_text(encoding="utf-8") == edited
    assert list(tmp_path.iterdir()) == [path]

    # Retrying after the lock clears must still merge both changes.
    settings.save()
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["language"] == "en"
    assert saved["language_cycle"] == ["auto", "en", "tr"]


def test_app_rules_round_trip(config_cls, tmp_path, capsys):
    rules = {
        "WindowsTerminal.exe": {"paste_keys": "shift+insert"},
        "notepad.exe": {"copy_only": True},
    }
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"app_rules": rules}), encoding="utf-8")

    cfg = config_cls.load()
    assert cfg.app_rules == rules
    assert capsys.readouterr().out == ""

    cfg.language = "de"
    cfg.save()
    assert json.loads(path.read_text(encoding="utf-8"))["app_rules"] == rules
    assert config_cls.load().app_rules == rules


@pytest.mark.parametrize("value", [[], "term.exe", None, 1, True])
def test_non_dict_app_rules_warns_and_keeps_default(config_cls, tmp_path, capsys, value):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"app_rules": value, "beam_size": 3}), encoding="utf-8")

    cfg = config_cls.load()
    assert cfg.app_rules == {}
    assert cfg.beam_size == 3
    assert "[warning] app_rules must be dict" in capsys.readouterr().out


def test_invalid_app_rules_drop_bad_entries_without_losing_valid_ones(config_cls, tmp_path, capsys):
    rules = {
        " ": {"paste_keys": "shift+insert"},
        "not-a-dict.exe": "shift+insert",
        "bad-key.exe": {"paste_keys": "ctrl+vv", "copy_only": True},
        "blank-paste.exe": {"paste_keys": "   "},
        "bad-paste-type.exe": {"paste_keys": 123},
        "bad-copy.exe": {"copy_only": "yes"},
        "int-copy.exe": {"copy_only": 1},
        "unknown.exe": {"restore_clipboard": False, "paste_keys": "shift+insert"},
        "only-unknown.exe": {"bogus": True},
        "term.exe": {"paste_keys": "shift+insert", "copy_only": False},
    }
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"app_rules": rules, "beam_size": 3}), encoding="utf-8")

    cfg = config_cls.load()
    assert cfg.app_rules == {
        "bad-key.exe": {"copy_only": True},
        "unknown.exe": {"paste_keys": "shift+insert"},
        "term.exe": {"paste_keys": "shift+insert", "copy_only": False},
    }
    assert cfg.beam_size == 3
    warnings = capsys.readouterr().out
    for text in (
        "program name",
        "not-a-dict.exe",
        "bad-key.exe",
        "blank-paste.exe",
        "bad-paste-type.exe",
        "bad-copy.exe",
        "int-copy.exe",
        "restore_clipboard",
        "bogus",
    ):
        assert text in warnings
