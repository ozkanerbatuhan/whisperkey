import importlib.util
import sys
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))

from whisperkey.config import Config  # noqa: E402


def load_ui(name, monkeypatch):
    path = SRC / "whisperkey" / "ui" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"whisperkey.ui.{name}", path)
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, module)
    spec.loader.exec_module(module)
    return module


def field(value):
    return Mock(get=Mock(return_value=value))


@pytest.fixture
def window(monkeypatch):
    # Exercise the real Save handler without importing Tk or audio on CI.
    monkeypatch.setitem(sys.modules, "tkinter", SimpleNamespace(Frame=object, ttk=Mock()))
    monkeypatch.setitem(sys.modules, "whisperkey.audio", Mock())
    monkeypatch.setitem(sys.modules, "whisperkey.ui.keyfield", Mock())
    vocabulary = load_ui("vocabulary", monkeypatch)
    settings = load_ui("settings", monkeypatch)
    win = settings.SettingsWindow.__new__(settings.SettingsWindow)
    win.cfg = Config()
    win.cfg.save = Mock()
    win.app, win.note, win.tabs = Mock(), Mock(), Mock()
    win.app.tts_restart_required.return_value = False
    win.keyfields = {}
    win.vars = {k: field(str(v) if type(v) in (int, float) else v)
                for k, v in vars(win.cfg).items()}
    win.vars["sound_volume"] = field(50)
    # Not a config.json field. Save reads it after the other checks pass.
    win.vars["start_with_windows"] = field(False)
    win._lang = "tr"
    win._defaults = {}
    for action, _ in settings.VOICE_ACTIONS:
        win._defaults[action] = ["test"]
        win.vars[f"phrase:{action}"] = field("test")
    editor = vocabulary.Vocabulary.__new__(vocabulary.Vocabulary)
    editor.prompt = field(win.cfg.initial_prompt)
    editor.rows = []
    editor.update_idletasks = Mock()
    editor.after_idle = Mock()
    win.vocabulary = editor
    return win


@pytest.mark.parametrize("bad", ["number", "phrase"])
def test_rejected_save_leaves_the_running_config_unchanged(window, bad):
    before = asdict(window.cfg)
    window.vars["model"] = field("tiny")
    if bad == "number":
        window.vars["idle_unload_sec"] = field("abc")
    else:
        window.vars["phrase:dictate"] = field("")
    window.save()
    assert asdict(window.cfg) == before
    window.cfg.save.assert_not_called()
    window.app.apply_settings.assert_not_called()


@pytest.mark.parametrize("name", [
    "hotkey", "lang_key", "repaste_key", "tts_key", "tts_prev_key", "tts_next_key",
])
@pytest.mark.parametrize("key", ["ctrl+v", "ctrl+c", "shift+a", "alt+tab", "shift+insert"])
def test_reserved_shortcuts_are_rejected_on_capture_and_save(window, name, key):
    window.vars["paste_keys"] = field("shift+insert")
    shortcut = field(key)
    window.keyfields[name] = shortcut
    window._captured(shortcut, key)
    shortcut.apply.assert_called_once_with(None)
    assert "talk key" not in window.note.configure.call_args.kwargs["text"]

    window.save()
    window.cfg.save.assert_not_called()
    window.app.apply_settings.assert_not_called()


@pytest.mark.parametrize("key", ["", "play/pause media", "ctrl+shift+tab"])
def test_save_accepts_default_shortcuts_and_optional_read_key(window, key):
    for name in ("hotkey", "lang_key", "repaste_key"):
        window.keyfields[name] = field(getattr(window.cfg, name))
    window.keyfields["tts_key"] = field(key)
    window.keyfields["tts_key"].optional = True
    window.save()
    window.cfg.save.assert_called_once()
    assert window.cfg.tts_key == key


def test_save_refuses_a_phrase_shared_by_two_commands(window):
    window.vars["phrase:done"] = field("sam over")
    window.vars["phrase:send"] = field("Sam over!")
    window.save()
    assert "two commands (done, send)" in window.note.configure.call_args.kwargs["text"]
    window.cfg.save.assert_not_called()
    window.app.apply_settings.assert_not_called()


def test_rejected_save_does_not_change_windows_startup(window):
    window.vars["idle_unload_sec"] = field("abc")
    window.vars["start_with_windows"] = field(True)
    window.save()
    window.app.set_start_with_windows.assert_not_called()
    window.cfg.save.assert_not_called()


def test_save_writes_the_startup_checkbox_after_the_config(window):
    window.vars["start_with_windows"] = field(True)
    window.save()
    window.cfg.save.assert_called_once()
    window.app.set_start_with_windows.assert_called_once_with(True)


def test_spoken_punctuation_applies_without_reloading(window):
    # The worker reads cfg.spoken_punctuation on every dictation, so Save must
    # update the running config and must not reload the model.
    window.vars["spoken_punctuation"] = field(True)
    window.save()
    assert window.cfg.spoken_punctuation is True
    window.app.apply_settings.assert_called_once_with(reload_model=False, rebind=False)


def test_replacements_apply_without_reloading(window):
    window.vocabulary.rows = [(field("get hub"), field("GitHub")), (field("um"), field(""))]
    window.save()
    assert window.cfg.replacements == {"get hub": "GitHub", "um": ""}
    window.app.apply_settings.assert_called_once_with(reload_model=False, rebind=False)
    window.vocabulary.rows.clear()
    window.save()
    assert window.cfg.replacements == {}


def test_spaces_around_heard_are_dropped(window):
    window.vocabulary.rows = [(field(" fpga "), field("FPGA "))]
    window.save()
    assert window.cfg.replacements == {"fpga": "FPGA "}


@pytest.mark.parametrize("text", ["FPGA\nGitHub", ""])
def test_prompt_change_only_reloads_once(window, text):
    window.vocabulary.prompt = field(text)
    window.save()
    assert window.cfg.initial_prompt == text
    window.app.apply_settings.assert_called_once_with(reload_model=True, rebind=False)
    window.save()
    window.app.apply_settings.assert_called_with(reload_model=False, rebind=False)


def test_history_size_save_rejects_a_negative_and_keeps_zero(window):
    window.vars["history_size"] = field("-1")
    window.save()
    assert window.cfg.history_size == 10
    window.cfg.save.assert_not_called()
    window.vars["history_size"] = field("0")
    window.save()
    assert window.cfg.history_size == 0
    window.cfg.save.assert_called_once()


@pytest.mark.parametrize("heard", ["", "   ", "existing", "Existing", "existing "])
def test_bad_row_does_not_change_running_config(window, heard):
    window.vocabulary.rows = [(field("existing"), field("one")), (field(heard), field("two"))]
    window.vocabulary.prompt = field("changed")
    window.save()
    window.cfg.save.assert_not_called()
    window.app.apply_settings.assert_not_called()
    assert window.cfg.initial_prompt == Config().initial_prompt
    assert window.cfg.replacements == {}
    assert "Replacement 2" in window.note.configure.call_args.kwargs["text"]


def test_startup_registry_error_is_shown_and_the_checkbox_follows_the_registry(window, monkeypatch):
    settings = sys.modules["whisperkey.ui.settings"]
    window.vars["start_with_windows"] = field(True)
    window.vars["start_with_windows"].set = Mock()
    window.app.set_start_with_windows.side_effect = OSError("access denied")
    # The write failed, so the registry still says off.
    monkeypatch.setattr(settings, "starts_with_windows", lambda: False)
    window.save()
    window.cfg.save.assert_called_once()
    text = window.note.configure.call_args.kwargs["text"]
    assert "access denied" in text
    assert text != "Saved"
    window.vars["start_with_windows"].set.assert_called_once_with(False)
