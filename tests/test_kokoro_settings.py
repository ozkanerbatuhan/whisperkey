"""Voice-pack discovery must not load ONNX, numpy or the GUI."""

import importlib.util
import sys
import tempfile
import unittest
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from zipfile import ZipFile

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))

from whisperkey.config import Config, clamp_tts_speed  # noqa: E402
from whisperkey.kokoro import (  # noqa: E402
    kokoro_voice_choices,
    kokoro_voice_language,
)


class KokoroSettingsTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.model = Path(folder.name) / "model.onnx"
        self.pack = Path(folder.name) / "voices.bin"

    def write_pack(self):
        self.model.touch()
        with ZipFile(self.pack, "w") as archive:
            for name in ("bm_george.npy", "af_heart.npy", "README", "dir/hidden.npy"):
                archive.writestr(name, b"not loaded")

    def test_names_are_sorted_from_zip_metadata_only(self):
        self.write_pack()
        with patch("whisperkey.kokoro.find_spec", return_value=object()):
            self.assertEqual(
                kokoro_voice_choices(self.model, self.pack),
                (["af_heart", "bm_george"], ""),
            )

    def test_missing_files_and_extra_are_reported(self):
        with patch("whisperkey.kokoro.find_spec", return_value=None):
            names, reason = kokoro_voice_choices(self.model, self.pack)
        self.assertEqual(names, [])
        self.assertIn("model file missing", reason)
        self.assertIn("voice pack missing", reason)
        self.assertIn("install the kokoro extra", reason)

    def test_missing_extra_does_not_hide_known_voices(self):
        self.write_pack()
        with patch("whisperkey.kokoro.find_spec", return_value=None):
            names, reason = kokoro_voice_choices(self.model, self.pack)
        self.assertEqual(names, ["af_heart", "bm_george"])
        self.assertIn("install the kokoro extra", reason)

    def test_invalid_or_empty_pack(self):
        self.model.touch()
        with patch("whisperkey.kokoro.find_spec", return_value=object()):
            self.pack.write_bytes(b"invalid")
            self.assertEqual(
                kokoro_voice_choices(self.model, self.pack), ([], "voice pack cannot be read"),
            )
            with ZipFile(self.pack, "w"):
                pass
            self.assertEqual(
                kokoro_voice_choices(self.model, self.pack), ([], "voice pack is empty"),
            )

    def test_language_follows_known_prefix_and_preserves_custom_language(self):
        for voice, language in (("af_heart", "en-us"), ("bm_george", "en-gb"),
                                ("ff_siwis", "fr-fr"), ("custom", "custom-lang")):
            with self.subTest(voice=voice):
                self.assertEqual(kokoro_voice_language(voice, "custom-lang"), language)


class SettingsSelectionTests(unittest.TestCase):
    def setUp(self):
        # Run the real handlers without Tk, sounddevice or keyboard hooks.
        modules = patch.dict(sys.modules, {
            "tkinter": SimpleNamespace(Frame=object, ttk=Mock()),
            "whisperkey.audio": Mock(),
            "whisperkey.ui.keyfield": Mock(),
        })
        modules.start()
        self.addCleanup(modules.stop)
        source = SRC / "whisperkey" / "ui"
        for name in ("vocabulary", "settings"):
            spec = importlib.util.spec_from_file_location(f"whisperkey.ui.{name}",
                                                          source / f"{name}.py")
            module = importlib.util.module_from_spec(spec)
            sys.modules[spec.name] = module
            spec.loader.exec_module(module)
        self.settings = module
        win = self.window = module.SettingsWindow.__new__(module.SettingsWindow)
        win.cfg = Config()
        win.cfg.save = Mock()
        win.app, win.note, win.tabs = Mock(), Mock(), Mock()
        win.app.tts_restart_required.return_value = False
        win.keyfields = {}
        win.vars = {key: self.field(str(value) if type(value) in (int, float) else value)
                    for key, value in vars(win.cfg).items()}
        win.vars["sound_volume"] = self.field(50)
        win.vars["start_with_windows"] = self.field(False)
        win._lang = "tr"
        win._defaults = {}
        for action, _ in module.VOICE_ACTIONS:
            win._defaults[action] = ["test"]
            win.vars[f"phrase:{action}"] = self.field("test")
        win.vocabulary = Mock()
        win.vocabulary.replacements.return_value = {}
        win.vocabulary.prompt.get.return_value = win.cfg.initial_prompt

    @staticmethod
    def field(value):
        return Mock(get=Mock(return_value=value))

    def test_voice_picker_follows_engine(self):
        win = self.window
        win._kokoro_choices = Mock(return_value=(["af_heart", "bm_george"], ""))
        win._tts_voice, win._tts_note = Mock(), Mock()
        win.vars["tts_voice"] = self.field("voices/piper.onnx")
        win.vars["tts_kokoro_voice"] = self.field("bm_george")
        with patch.object(self.settings, "list_voices", return_value=["voices/piper.onnx"]):
            win._tts_engine_changed()
            win._tts_voice.configure.assert_called_with(
                textvariable=win.vars["tts_voice"], values=["voices/piper.onnx"],
            )
            self.assertIn("0.8-2.5x", win._tts_note.configure.call_args.kwargs["text"])

            win.vars["tts_engine"] = self.field("kokoro")
            win._tts_engine_changed()
            win._tts_voice.configure.assert_called_with(
                textvariable=win.vars["tts_kokoro_voice"], values=["af_heart", "bm_george"],
            )
            self.assertIn("0.8-2x", win._tts_note.configure.call_args.kwargs["text"])

            win.vars["tts_engine"] = self.field("piper")
            win._tts_engine_changed()
            win._tts_voice.configure.assert_called_with(
                textvariable=win.vars["tts_voice"], values=["voices/piper.onnx"],
            )

    def test_save_selection_preserves_piper_speed_and_voice(self):
        win = self.window
        old_voice = win.cfg.tts_voice
        win.vars["tts_engine"] = self.field("kokoro")
        win.vars["tts_kokoro_voice"] = self.field("bm_george")
        win.vars["tts_speed"] = self.field("2.5")
        win._kokoro_choices = Mock(return_value=(["af_heart", "bm_george"], ""))
        win.app.tts_restart_required.return_value = True
        win.save()

        self.assertEqual(win.cfg.tts_engine, "kokoro")
        self.assertEqual(win.cfg.tts_kokoro_voice, "bm_george")
        self.assertEqual(win.cfg.tts_kokoro_lang, "en-gb")
        self.assertEqual(win.cfg.tts_voice, old_voice)
        self.assertEqual(win.cfg.tts_speed, 2.5)
        self.assertEqual(clamp_tts_speed(win.cfg.tts_speed, win.cfg.tts_engine), 2.0)
        self.assertIn("restart", win.note.configure.call_args.kwargs["text"])
        win.cfg.save.assert_called_once()

        win.vars["tts_engine"] = self.field("piper")
        win.vars["tts_voice"] = self.field("voices/another.onnx")
        win.save()
        self.assertEqual(win.cfg.tts_engine, "piper")
        self.assertEqual(win.cfg.tts_voice, "voices/another.onnx")
        self.assertEqual(win.cfg.tts_speed, 2.5)
        self.assertEqual(win.cfg.tts_kokoro_voice, "bm_george")

    def test_missing_assets_do_not_save_a_new_selection(self):
        win = self.window
        before = asdict(win.cfg)
        win.vars["tts_engine"] = self.field("kokoro")
        win._kokoro_choices = Mock(return_value=([], "voice pack missing"))
        win.save()

        self.assertEqual(asdict(win.cfg), before)
        self.assertIn("voice pack missing", win.note.configure.call_args.kwargs["text"])
        win.cfg.save.assert_not_called()
        win.app.apply_settings.assert_not_called()

    def test_existing_missing_kokoro_can_still_save_other_settings(self):
        win = self.window
        win.cfg.tts_engine = "kokoro"
        win.vars["tts_engine"] = self.field("kokoro")
        win.vars["overlay"] = self.field(False)
        win._kokoro_choices = Mock(return_value=([], "voice pack missing"))
        win.save()
        self.assertFalse(win.cfg.overlay)
        win.cfg.save.assert_called_once()

    def test_picker_warns_when_selected_voice_is_missing(self):
        win = self.window
        win.vars["tts_engine"] = self.field("kokoro")
        win.vars["tts_kokoro_voice"] = self.field("custom")
        win._kokoro_choices = Mock(return_value=(["af_heart"], ""))
        win._tts_voice, win._tts_note = Mock(), Mock()
        win._tts_engine_changed()
        self.assertIn("selected voice not in pack", win._tts_note.configure.call_args.kwargs["text"])
        win.vars["tts_kokoro_voice"] = self.field("af_heart")
        win._tts_engine_changed()
        self.assertNotIn("unavailable", win._tts_note.configure.call_args.kwargs["text"])
