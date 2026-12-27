"""Route a transcript to the selected output without requiring a GUI."""

import os
import sys
import webbrowser
from collections.abc import Callable
from typing import NamedTuple
from urllib.parse import quote

from .config import Config
from .ui.monitors import foreground_process

# Bound the encoded URI, since protocol handlers may impose their own limits.
MAX_CLAUDE_URL_LENGTH = 2000


def claude_url(text: str, folder: str = "") -> str:
    url = "claude://code/new?prompt=" + quote(text, safe="")
    if folder:
        url += "&folder=" + quote(folder, safe="")
    return url


class Delivery(NamedTuple):
    ok: bool
    label: str
    foreground_pasted: bool = False


def open_url(url: str, protocol_check: bool = True) -> None:
    if sys.platform == "win32":
        import winreg

        if protocol_check:
            try:
                with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, "claude") as key:
                    winreg.QueryValueEx(key, "URL Protocol")
            except OSError:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Classes\claude") as key:
                    winreg.QueryValueEx(key, "URL Protocol")
        os.startfile(url)
    elif not webbrowser.open(url):
        raise OSError("no URL handler")


def app_rule(rules: dict[str, dict], app: str | None) -> dict:
    """The settings that `rules` changes for the program `app`, whatever its case."""
    wanted = (app or "").lower()
    return next((rule for name, rule in rules.items() if name.lower() == wanted), {})


def deliver(
    text: str,
    cfg: Config,
    paste: Callable[[str, str, bool], bool],
    copy: Callable[[str], bool],
    session: Callable[[str, bool], tuple[bool, str]],
    *,
    voice: bool = False,
    send: bool = False,
    copy_only: bool = False,
) -> Delivery:
    voice_session = voice and cfg.voice_target
    if copy_only and (cfg.output_target == "claude" or not voice_session):
        ok = copy(text)
        return Delivery(ok, "copied" if ok else "clipboard locked")

    warning = ""
    if cfg.output_target == "claude":
        try:
            url = claude_url(text, cfg.claude_folder)
            if len(url) > MAX_CLAUDE_URL_LENGTH:
                warning = "Claude link too long"
            else:
                open_url(url, cfg.claude_protocol_check)
                return Delivery(True, "Claude draft opened")
        except Exception:
            # The handler's error may contain the full transcript URL.
            warning = "could not open Claude"
        print(f"[warning] {warning}; falling back to paste")

    if voice_session:
        # The session may disappear while transcribing; let session delivery
        # handle that without typing into the focused window.
        ok, label = session(text, send)
    else:
        # The window in front now gets the text, not the one the recording started in.
        rule = app_rule(cfg.app_rules, foreground_process()) if cfg.app_rules else {}
        copy_only = rule.get("copy_only", False)
        if copy_only:
            ok = copy(text)
        else:
            ok = paste(text, rule.get("paste_keys", cfg.paste_keys), cfg.restore_clipboard)
        label = ("copied" if copy_only else "") if ok else "clipboard locked"
    if warning:
        label = f"{warning} - {label or 'pasted'}"
    return Delivery(ok, label, foreground_pasted=bool(ok and not voice_session and not copy_only))
