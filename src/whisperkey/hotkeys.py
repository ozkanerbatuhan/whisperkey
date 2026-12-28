"""Global shortcuts and key capture.

Callbacks run on the `keyboard` library's hook thread - they must stay short;
anything heavy is pushed onto the app's queue.
"""

from __future__ import annotations

import threading

from .config import Config
from .platform import keyboard

# Modifiers are always written in this order in a combination; the keyboard
# library expects the "ctrl+shift+f9" form and will not match an inconsistent one.
MODIFIERS = ("ctrl", "alt", "shift", "windows")

# captured name -> the name the library expects (left/right does not matter here)
ALIASES = {
    "left ctrl": "ctrl", "right ctrl": "ctrl",
    "left alt": "alt", "right alt": "alt", "alt gr": "alt",
    "left shift": "shift", "right shift": "shift",
    "left windows": "windows", "right windows": "windows",
}


def format_hotkey(names) -> str:
    """Turn pressed key names into a single shortcut string.

    Modifiers move to the front in a fixed order, duplicates are dropped and
    the main key stays last: ('shift', 'ctrl', 'f9') -> 'ctrl+shift+f9'.
    """
    seen: list[str] = []
    for raw in names:
        name = ALIASES.get(raw, raw)
        if name and name not in seen:
            seen.append(name)
    mods = [m for m in MODIFIERS if m in seen]
    rest = [n for n in seen if n not in MODIFIERS]
    return "+".join(mods + rest)


def conflicts(cfg) -> list[str]:
    """Report each pair of settings that share a shortcut."""
    bindings: dict[str, list[str]] = {}
    messages = []
    for name in ("hotkey", "lang_key", "repaste_key", "tts_key", "tts_prev_key", "tts_next_key"):
        value = getattr(cfg, name)
        if not isinstance(value, str):
            continue
        key = format_hotkey(part.strip() for part in value.lower().split("+"))
        if not key:
            continue
        previous = bindings.setdefault(key, [])
        for other in previous:
            messages.append(f"{other} and {name} both use {key}")
        previous.append(name)
    return messages


def split_hotkey(hotkey: str) -> tuple[list[str], str]:
    """'ctrl+shift+f9' -> (['ctrl', 'shift'], 'f9'). Empty if there is no main key."""
    raw = (p.strip().lower() for p in (hotkey or "").split("+"))
    parts = [ALIASES.get(p, p) for p in raw if p]
    mods = list(dict.fromkeys(p for p in parts if p in MODIFIERS))
    rest = [p for p in parts if p not in MODIFIERS]
    return mods, (rest[-1] if rest else "")


def check_hotkey(hotkey: str, *, paste_keys: str | None = None) -> str | None:
    """Is the shortcut safe? If not, return the reason.

    The talk key is suppressed globally, so a bare typing or editing key
    would stop working in every other application. Pass the configured paste
    shortcut to apply the additional checks for the talk key.
    """
    # split_hotkey drops empty parts, so "+f9" would look like "f9" here
    raw = [p.strip().lower() for p in (hotkey or "").split("+")]
    if hotkey and any(not p for p in raw):
        return "empty key in the shortcut"
    parts = [ALIASES.get(p, p) for p in raw if p]
    main_keys = [p for p in parts if p not in MODIFIERS]
    if not main_keys:
        return "no main key"
    # split_hotkey keeps only the last main key; the earlier ones would be lost
    if len(main_keys) > 1:
        return "one main key only (f9 or f10)"
    mods = [p for p in parts if p in MODIFIERS]
    main = main_keys[0]
    # Lowercasing can expand a single printable character (e.g. Turkish İ).
    original = hotkey.strip()
    printable = len(original) == 1 and original.isprintable()
    if not mods and (printable or main in {"space", "enter", "tab", "backspace"}):
        return f"'{main}' alone will not do - it gets swallowed while typing, add a modifier"
    if paste_keys is not None:
        paste = format_hotkey(part.strip() for part in paste_keys.lower().split("+"))
        if format_hotkey(parts) == paste:
            return f"'{pretty(hotkey)}' matches the paste shortcut - choose another talk key"
        original_parts = (part.strip() for part in hotkey.split("+"))
        printable = any(len(part) == 1 and part.isprintable() for part in original_parts)
        modifiers = set(mods)
        if modifiers == {"shift"} and (
            printable or main in {"space", "enter", "tab", "backspace", "delete"}
        ):
            return f"'{pretty(hotkey)}' interferes with typing - choose another talk key"
        if modifiers == {"ctrl"} and main in {"c", "v", "x", "z"}:
            return f"'{pretty(hotkey)}' is a standard editing shortcut - choose another talk key"
        if modifiers == {"alt"} and main in {"tab", "f4"}:
            return f"'{pretty(hotkey)}' is a system window shortcut - choose another talk key"
    return None


def copy_only_modifier(hotkey: str, copy_modifier: str) -> str | None:
    """The key that turns the talk key into copy-only, or None if there is none.

    None when the setting is empty or the key is already part of the talk key:
    with "ctrl+f9" Ctrl is held on every press, so it cannot also mean "copy".
    """
    name = (copy_modifier or "").strip().lower()
    name = ALIASES.get(name, name)
    if not name:
        return None
    mods, main = split_hotkey(hotkey)
    if name in mods or name == main:
        return None
    return name


def _is_function_key(part: str) -> bool:
    low = part.lower()
    return low.startswith("f") and low[1:].isdigit() and 1 <= int(low[1:]) <= 24


def pretty(hotkey: str) -> str:
    """For display: 'ctrl+shift+f9' -> 'Ctrl + Shift + F9'."""
    if not hotkey:
        return "-"
    parts = []
    for part in hotkey.split("+"):
        part = part.strip()
        parts.append(part.upper() if len(part) == 1 or _is_function_key(part) else part.title())
    return " + ".join(parts)


class KeyCapture:
    """Reads the next key press and returns it as a shortcut string.

    Not `keyboard.read_hotkey`: that one does not return until a key is
    pressed and cannot be cancelled - closing the window would leave the hook
    dangling. Here `cancel()` removes the hook.
    """

    def __init__(self):
        self._hook = None
        self._done = None
        self._pressed: list[str] = []
        self._lock = threading.Lock()

    @property
    def active(self) -> bool:
        return self._hook is not None

    def start(self, on_done) -> None:
        """on_done(hotkey|None) - called on the hook thread, keep it short."""
        self.cancel()
        with self._lock:
            self._done = on_done
            self._pressed = []
            try:
                self._hook = keyboard.hook(self._handle, suppress=True)
            except Exception as exc:
                self._hook = None
                self._done = None
                print(f"[warning] could not capture the key: {exc}")
                on_done(None)

    def cancel(self) -> None:
        self._finish(None)

    def _handle(self, event) -> None:
        name = ALIASES.get(event.name or "", event.name or "")
        if not name:
            return
        if event.event_type == "down":
            if name not in self._pressed:
                self._pressed.append(name)
            return
        # release: a lone modifier is not a shortcut, wait for a main key
        combo = [n for n in self._pressed if n not in MODIFIERS]
        if not combo:
            if name in self._pressed:
                self._pressed.remove(name)
            return
        self._finish(format_hotkey(self._pressed))

    def _finish(self, value: str | None) -> None:
        with self._lock:
            hook, done = self._hook, self._done
            self._hook = self._done = None
            self._pressed = []
        if hook is not None:
            try:
                keyboard.unhook(hook)
            except Exception:
                pass
        if done is not None:
            done(value)


class Hotkeys:
    def __init__(self, cfg, on_down, on_up, on_cancel, on_lang, on_repaste, extra=None):
        self.cfg = cfg
        self._on_down = on_down
        self._on_up = on_up
        self._on_cancel = on_cancel
        self._on_lang = on_lang
        self._on_repaste = on_repaste
        # () -> {hotkey: callback}, read on every bind so new settings apply;
        # empty keys are skipped
        self._extra = extra or dict
        self._bound = False
        # How the current press of the main key was handled: "swallowed" (the
        # talk key took it) or "passed" (it reached the focused window). None
        # when no press is in progress.
        self._press: str | None = None

    @staticmethod
    def modifier_held(name: str) -> bool:
        """The copy modifier held while talking = copy instead of pasting."""
        try:
            return keyboard.is_pressed(name)
        except Exception:
            return False

    def mods_held(self) -> bool:
        """Are the talk key's modifiers currently held down."""
        mods, _ = split_hotkey(self.cfg.hotkey)
        try:
            return all(keyboard.is_pressed(m) for m in mods)
        except Exception:
            return not mods

    def _validate_bindings(self) -> None:
        defaults = Config()
        for name in ("hotkey", "lang_key", "repaste_key", "tts_key", "tts_prev_key", "tts_next_key"):
            shortcut = getattr(self.cfg, name)
            default = getattr(defaults, name)
            if not shortcut and not default:
                continue
            try:
                steps = keyboard.parse_hotkey(shortcut)
                if name == "hotkey" and (len(steps) != 1 or not split_hotkey(shortcut)[1]):
                    raise ValueError("expected one chord with a main key")
            except ValueError:
                fallback = f"using {default!r}" if default else "disabled"
                print(f"[warning] {name} is invalid ({shortcut!r}); {fallback}")
                setattr(self.cfg, name, default)

    def bind(self) -> None:
        if self._bound:
            return
        self._validate_bindings()
        # The talk key needs both press and release; add_hotkey gives only one
        # of them. So the main key gets a hook and modifiers are checked by hand.
        _, main = split_hotkey(self.cfg.hotkey)
        keyboard.on_press_key(main, self._down_guard, suppress=True)
        keyboard.on_release_key(main, self._up_guard, suppress=True)
        keyboard.add_hotkey(self.cfg.lang_key, self._on_lang, suppress=True)
        keyboard.add_hotkey(self.cfg.repaste_key, self._on_repaste, suppress=True)
        for key, callback in self._extra().items():
            if key:
                keyboard.add_hotkey(key, callback, suppress=True)
        # Esc is deliberately NOT suppressed: swallowing it globally would
        # lock up terminals and editors.
        keyboard.on_press_key("esc", lambda e: self._on_cancel(), suppress=False)
        self._bound = True

    # The keyboard library delivers a suppressed key only when the callback
    # returns a true value, so the guards return True to let the key through.
    # Whether a press is swallowed is decided once, on its first event, and the
    # release follows that decision. Auto-repeat, or a modifier pressed or
    # released during the hold, then cannot split a press from its release.

    def _down_guard(self, _event) -> bool | None:
        if self._press is None:
            self._press = "swallowed" if self.mods_held() else "passed"
        if self._press == "passed":
            return True
        self._on_down()
        return None

    def _up_guard(self, _event) -> bool | None:
        press, self._press = self._press, None
        if press == "swallowed":
            self._on_up()
            return None
        # "passed", or a release whose press we never saw: let it through and
        # do not report a release the talk key never started
        return True

    def unbind(self) -> None:
        if not self._bound:
            return
        try:
            keyboard.unhook_all()
        except Exception:
            pass
        self._bound = False
        self._press = None
