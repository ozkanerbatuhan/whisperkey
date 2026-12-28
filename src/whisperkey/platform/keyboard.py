"""The keyboard hook library is needed only when a shortcut is used."""


def _backend():
    import keyboard

    return keyboard


def hook(callback, *, suppress: bool = False):
    return _backend().hook(callback, suppress=suppress)


def unhook(remove) -> None:
    _backend().unhook(remove)


def unhook_all() -> None:
    _backend().unhook_all()


def is_pressed(key: str) -> bool:
    return _backend().is_pressed(key)


def on_press_key(key: str, callback, *, suppress: bool = False):
    return _backend().on_press_key(key, callback, suppress=suppress)


def on_release_key(key: str, callback, *, suppress: bool = False):
    return _backend().on_release_key(key, callback, suppress=suppress)


def add_hotkey(hotkey: str, callback, *, suppress: bool = False):
    return _backend().add_hotkey(hotkey, callback, suppress=suppress)


def parse_hotkey(hotkey: str):
    return _backend().parse_hotkey(hotkey)


def send(hotkey: str) -> None:
    _backend().send(hotkey)


def release(hotkey: str) -> None:
    _backend().release(hotkey)
