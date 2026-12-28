r"""Loading and saving settings. A broken file never stops the program.

Where the data lives:
  * `WHISPERKEY_HOME` if it is set,
  * otherwise the repository root when running from a source checkout,
  * otherwise `~/Library/Application Support/whisperkey` on macOS,
    `%LOCALAPPDATA%\whisperkey` on Windows, or
    `$XDG_DATA_HOME/whisperkey` (`~/.local/share/whisperkey`) on Linux (a pip install).

`config.json` and the downloaded models both live there.
"""

from __future__ import annotations

import copy
import difflib
import json
import os
import sys
import tempfile
from dataclasses import asdict, dataclass, field, fields
from math import inf, isnan
from pathlib import Path


def _data_dir() -> Path:
    override = os.environ.get("WHISPERKEY_HOME")
    if override:
        return Path(override).expanduser()
    checkout = Path(__file__).resolve().parents[2]
    if (checkout / "pyproject.toml").exists():
        return checkout
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "whisperkey"
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("XDG_DATA_HOME")
    return (Path(base) if base else Path.home() / ".local" / "share") / "whisperkey"


DATA_DIR = _data_dir()
CONFIG_PATH = DATA_DIR / "config.json"
MODEL_DIR = DATA_DIR / "models"


def list_voices(data_dir: Path | None = None) -> list[str]:
    """Discover paired Piper voice files (.onnx + .onnx.json) under DATA_DIR/voices.

    Returns paths relative to `data_dir` using forward slashes (matching
    `Config.tts_voice`), sorted lexicographically.
    """
    base = DATA_DIR if data_dir is None else Path(data_dir)
    return sorted(
        path.relative_to(base).as_posix()
        for path in (base / "voices").glob("*.onnx")
        if path.is_file() and path.with_suffix(".onnx.json").is_file()
    )


DEVICES = ["auto", "cuda", "cpu"]
COMPUTE = ["auto", "int8_float16", "float16", "int8"]
OUTPUT_TARGETS = ["paste", "claude"]
TTS_ENGINES = ["piper", "kokoro"]
_CHOICES = {
    "device": DEVICES,
    "compute_type": COMPUTE,
    "output_target": OUTPUT_TARGETS,
    "tts_engine": TTS_ENGINES,
}

# Mirror faster_whisper.tokenizer._LANGUAGE_CODES without importing the engine at startup.
LANGUAGES = frozenset("""
    auto
    af am ar as az ba be bg bn bo br bs ca cs cy da de el en es
    et eu fa fi fo fr gl gu ha haw he hi hr ht hu hy id is it ja
    jw ka kk km kn ko la lb ln lo lt lv mg mi mk ml mn mr ms mt
    my ne nl nn no oc pa pl ps pt ro ru sa sd si sk sl sn so sq
    sr su sv sw ta te tg th tk tl tr tt uk ur uz vi yi yo zh yue
""".split())

# Settings offers every code. The common ones come first; the tray keeps a
# shorter menu of the same codes.
_COMMON_LANGUAGES = (
    "auto", "en", "es", "fr", "de", "it", "pt", "nl", "pl", "ru", "tr",
    "ar", "hi", "zh", "ja", "ko",
)
LANGUAGE_CHOICES = _COMMON_LANGUAGES + tuple(sorted(LANGUAGES - set(_COMMON_LANGUAGES)))

# Shown to the model as an example of the expected speaking style. Mixing a
# second language into one sentence is exactly what Whisper gets wrong on its
# own, so the default demonstrates it; replace it with your own vocabulary.
DEFAULT_PROMPT = (
    "Today I hit a timing constraint error on the FPGA side, then committed "
    "and pushed. Let's run DRC and ERC before we merge the pull request."
)

# Keep the saved Piper range when switching engines. Kokoro accepts at most 2x.
TTS_SPEED_MIN, TTS_SPEED_MAX = 0.8, 2.5
KOKORO_SPEED_MAX = 2.0


def clamp_tts_speed(speed: float, engine: str) -> float:
    """Clamp and round a read-aloud speed to the effective range for `engine`."""
    maximum = KOKORO_SPEED_MAX if engine == "kokoro" else TTS_SPEED_MAX
    return round(max(TTS_SPEED_MIN, min(maximum, speed)), 2)


# A None minimum means strictly positive. Zero is valid for volume and idle timeout.
_NUMERIC_LIMITS = {
    "sound_volume": (0, 1),
    "tts_speed": (TTS_SPEED_MIN, TTS_SPEED_MAX),
    "beam_size": (1, inf),
    "voice_silence": (None, inf),
    "double_tap": (None, inf),
    "tap_threshold": (None, inf),
    "min_duration": (None, inf),
    "max_duration": (0, inf),
    "idle_unload_sec": (0, inf),
    "history_size": (0, inf),
    "samplerate": (None, inf),
    "overlay_offset": (0, inf),
    "voice_start_timeout": (None, inf),
    "voice_max_duration": (None, inf),
    # 0 keeps its meaning here: no start/rejection limit, or both limits off.
    "voice_start_limit": (0, inf),
    "voice_rejection_limit": (0, inf),
    "voice_limit_window": (0, inf),
}


def check_number(key: str, value: float) -> str | None:
    """Error message if `value` is out of range for `key`, else None.

    Shared by Config.load() and the Settings window, so a value the window
    saves is never one the next start quietly rejects. Keys without limits
    (and non-numeric settings) always pass.
    """
    if key not in _NUMERIC_LIMITS:
        return None
    minimum, maximum = _NUMERIC_LIMITS[key]
    meets_minimum = value > 0 if minimum is None else value >= minimum
    if meets_minimum and value < inf and value <= maximum:
        return None
    if minimum is None:
        bound = "above 0"
    elif maximum == inf:
        bound = f"at least {minimum:g}"
    else:
        bound = f"between {minimum:g} and {maximum:g}"
    return f"{key} must be {bound}"


def _same_value(a: object, b: object) -> bool:
    if type(a) is bool or type(b) is bool:
        return type(a) is type(b) and a == b
    if isinstance(a, float) and isinstance(b, float) and isnan(a) and isnan(b):
        return True
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_same_value(a[k], b[k]) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(_same_value(x, y) for x, y in zip(a, b, strict=True))
    return a == b


def _preserve_broken(path: Path) -> Path | None:
    """Copy an unreadable config aside so the next save cannot erase it.

    An older copy is never overwritten: the next free numbered name is used,
    unless that copy already holds the same text (the program was started again
    before the file was repaired).
    Returns where the copy is, or None if it could not be made.
    """
    try:
        original = path.read_bytes()
    except OSError:
        return None
    for number in range(1, 1000):
        suffix = ".broken" if number == 1 else f".broken.{number - 1}"
        copy = path.with_name(path.name + suffix)
        try:
            with copy.open("xb") as target:
                target.write(original)
        except FileExistsError:
            try:
                if copy.read_bytes() == original:
                    return copy
            except OSError:
                pass  # locked or a folder: leave it and try the next name
            continue
        except OSError:
            return None
        return copy
    return None


def _valid_paste_keys(value: object, name: str, action: str) -> bool:
    if type(value) is not str:
        print(f"[warning] {name} must be str; {action}")
        return False
    if not value.strip():
        print(f"[warning] {name} must not be blank; {action}")
        return False
    from .platform.keyboard import parse_hotkey

    try:
        parse_hotkey(value)
    except ValueError:
        print(f"[warning] {name} is invalid ({value!r}); {action}")
        return False
    return True


def _app_rules(mapping: dict) -> dict[str, dict]:
    rules: dict[str, dict] = {}
    for app, rule in mapping.items():
        if not isinstance(app, str) or not app.strip():
            print("[warning] app_rules: program name must not be blank; ignoring")
            continue
        if not isinstance(rule, dict):
            print(f"[warning] app_rules: rule for {app!r} must be dict; ignoring")
            continue
        cleaned: dict[str, object] = {}
        for key, value in rule.items():
            if key == "paste_keys":
                if _valid_paste_keys(value, f"app_rules: paste_keys for {app!r}", "ignoring"):
                    cleaned[key] = value
            elif key == "copy_only":
                if type(value) is not bool:
                    print(f"[warning] app_rules: copy_only for {app!r} must be bool; ignoring")
                    continue
                cleaned[key] = value
            elif key == "language":
                if type(value) is not str:
                    print(f"[warning] app_rules: language for {app!r} must be str; ignoring")
                    continue
                if value not in LANGUAGES:
                    print(
                        f"[warning] app_rules: language for {app!r} is invalid ({value!r}); "
                        f"ignoring"
                    )
                    continue
                cleaned[key] = value
            elif key == "initial_prompt":
                if type(value) is not str:
                    print(f"[warning] app_rules: initial_prompt for {app!r} must be str; ignoring")
                    continue
                cleaned[key] = value
            else:
                print(f"[warning] app_rules: unknown setting {key!r} for {app!r}; ignoring")
        if cleaned:
            rules[app.strip()] = cleaned
    return rules


def _voice_phrases(mapping: dict) -> dict[str, list[str]]:
    from .commands import DICTATING_ACTIONS, READING_ACTIONS, WAKE_ACTIONS

    actions = WAKE_ACTIONS + READING_ACTIONS + DICTATING_ACTIONS
    phrases = {}
    for action, items in mapping.items():
        if action not in actions:
            # Keep well-formed overrides on save, even if this version cannot use them.
            print(f"[warning] voice_phrases: unknown action {action!r}; command will be inactive")
        # Otherwise commands.configure would register each letter separately.
        if isinstance(items, str):
            items = [items]
        if not isinstance(items, list) or any(
            not isinstance(item, str) or not item.strip() for item in items
        ):
            print(f"[warning] voice_phrases: expected non-blank phrases for {action}; using defaults")
            continue
        phrases[action] = items
    return phrases


@dataclass
class Config:
    # model
    model: str = "large-v3-turbo"
    device: str = "auto"
    compute_type: str = "auto"
    language: str = "auto"          # auto | any Whisper language code
    beam_size: int = 1
    vad: bool = True
    initial_prompt: str = DEFAULT_PROMPT
    spoken_punctuation: bool = False
    replacements: dict[str, str] = field(default_factory=dict)

    # memory
    idle_unload_sec: int = 300      # 0 = never unload
    keep_warm: bool = False
    # transcripts the tray can copy again; 0 turns that list off.
    # It lives in this process only and is cleared on quit.
    history_size: int = 10

    # audio
    samplerate: int = 16000
    input_device: str = ""          # empty = system default
    min_duration: float = 0.35
    max_duration: float = 0.0      # key dictation limit in seconds; 0 = unlimited

    # keys
    hotkey: str = "f9"
    lang_key: str = "f10"
    repaste_key: str = "f8"
    copy_modifier: str = "ctrl"     # holding this turns the hotkey into copy-only
    translate_modifier: str = ""    # holding this translates speech to English
    tap_threshold: float = 0.4

    # pasting
    output_target: str = "paste"
    claude_protocol_check: bool = True
    claude_folder: str = ""        # optional project folder for a new Code draft
    paste_keys: str = "ctrl+v"      # if the terminal swallows it: shift+insert
    restore_clipboard: bool = True
    app_rules: dict[str, dict] = field(default_factory=dict)

    # interface
    overlay: bool = True
    overlay_offset: int = 90        # pixels above the taskbar
    beep: bool = True
    sound_volume: float = 0.7       # 0 = silent, 1 = as recorded

    # read aloud (Piper or Kokoro); empty tts_key turns it off
    tts_engine: str = "piper"       # piper | kokoro (selected at startup)
    tts_key: str = ""               # tap: play / pause, double tap: media play/pause
    tts_prev_key: str = ""          # previous / next chapter
    tts_next_key: str = ""
    tts_prev_idle: str = ""         # sent by those keys when nothing is being read,
    tts_next_idle: str = ""         # e.g. "ctrl+shift+tab" / "ctrl+tab" for a knob
    tts_voice: str = "voices/tr_TR-dfki-medium.onnx"   # Piper voice, relative to the data dir
    tts_kokoro_model: str = "voices/kokoro-v1.0.onnx"  # Kokoro ONNX model, relative to the data dir
    tts_kokoro_voices: str = "voices/voices-v1.0.bin"  # Kokoro voice pack, relative to the data dir
    tts_kokoro_voice: str = "af_heart"                 # voice id inside tts_kokoro_voices
    tts_kokoro_lang: str = "en-us"                     # language code for Kokoro
    tts_source: str = "~/.claude/last-answer.txt"      # the file that is read
    tts_speed: float = 1.5
    double_tap: float = 0.35

    # voice commands (Vosk, always listening); off by default
    voice: bool = False
    voice_name: str = ""            # the wake name, asked on first start ("<name> listen")
    voice_model: str = "voices/vosk-model-small-tr-0.3"  # relative to the data dir
    voice_silence: float = 2.5      # spoken dictation ends after this much silence
    voice_start_timeout: float = 8.0  # cancel if no speech starts within this many seconds
    voice_max_duration: float = 300.0  # finish spoken dictation after this many seconds
    voice_start_limit: int = 0      # 0 = unlimited
    voice_rejection_limit: int = 0  # 0 = unlimited
    voice_limit_window: float = 600.0  # seconds; 0 = disable both limits
    voice_phrases: dict = field(default_factory=dict)   # action -> [phrases]; empty = defaults
    # write everything the listener hears to transcripts/<date>.txt (rough,
    # small-model text; off by default - the microphone is always open)
    voice_transcript: bool = False
    # second stage: after the wake name, this Whisper model (CPU, int8) reads
    # the sentence and the command is taken from it; "" = grammar only
    voice_command_model: str = "base"
    voice_command_device: str = "cpu"   # cpu (~0.9 s, light) | cuda (~0.3 s, +700 MB RAM) | auto
    # spoken dictation is typed into the console of the process named in this
    # file, in the background; empty = paste into the focused window instead
    voice_target: str = "~/.claude/last-session.json"

    # what the language key cycles through; add your own codes here
    language_cycle: list = field(default_factory=lambda: ["auto", "en"])

    _unknown: dict = field(default_factory=dict, repr=False)
    _loaded_values: dict | None = field(default=None, init=False, repr=False, compare=False)
    _loaded_raw: dict | None = field(default=None, init=False, repr=False, compare=False)
    _loaded_path: str | None = field(default=None, init=False, repr=False, compare=False)

    def _known_values(self) -> dict:
        return {k: v for k, v in asdict(self).items() if not k.startswith("_")}

    def _record_baseline(self, path: Path, raw: dict) -> None:
        self._loaded_values = self._known_values()
        self._loaded_raw = copy.deepcopy(raw)
        self._loaded_path = str(path.resolve())

    @classmethod
    def load(cls, path: Path = CONFIG_PATH) -> Config:
        cfg = cls()
        if not path.exists():
            cfg._record_baseline(path, {})
            return cfg
        try:
            raw = json.loads(path.read_text(encoding="utf-8-sig"))
            if not isinstance(raw, dict):
                raise ValueError("expected a JSON object")
        except Exception as exc:
            backup = _preserve_broken(path)
            kept = f"; original kept at {backup}" if backup is not None else ""
            print(f"[warning] could not read config.json ({exc}); using defaults{kept}")
            cfg._record_baseline(path, {})
            return cfg
        known = {f.name for f in fields(cls)}
        for key, value in raw.items():
            if key in known and not key.startswith("_"):
                expected = type(getattr(cfg, key))
                if type(value) is not expected and not (expected is float and type(value) is int):
                    print(f"[warning] {key} must be {expected.__name__}; using default")
                    continue
                if key in _CHOICES:
                    value = value.lower()
                    if value not in _CHOICES[key]:
                        options = ", ".join(_CHOICES[key])
                        print(f"[warning] {key} must be one of {options}; using default")
                        continue
                if key == "paste_keys" and not _valid_paste_keys(value, "paste_keys", "using default"):
                    continue
                if key == "copy_modifier" and value.strip():
                    from .platform.keyboard import parse_hotkey

                    try:
                        steps = parse_hotkey(value.strip().lower())
                    except ValueError:
                        steps = ()
                    # "ctrl+shift" can be held; a sequence such as "a, b" cannot.
                    if len(steps) != 1:
                        print(f"[warning] copy_modifier is invalid ({value!r}); using default")
                        continue
                if key == "language" and value not in LANGUAGES:
                    print(f"[warning] language is invalid ({value!r}); using default")
                    continue
                if key == "language_cycle" and any(
                    not isinstance(code, str) or code not in LANGUAGES for code in value
                ):
                    print("[warning] language_cycle contains an invalid language code; using default")
                    continue
                if key == "voice_phrases":
                    value = _voice_phrases(value)
                if key == "app_rules":
                    value = _app_rules(value)
                if key == "replacements" and any(
                    not heard.strip() or not isinstance(written, str)
                    for heard, written in value.items()
                ):
                    print("[warning] replacements needs a mapping of phrases to strings; using default")
                    continue
                if check_number(key, value) is not None:
                    print(f"[warning] {key} is out of range ({value!r}); using default")
                    continue
                setattr(cfg, key, value)
            else:
                # Keep the value: a file from a newer version must not lose keys
                # this build does not know yet.
                cfg._unknown[key] = value
                names = sorted(name for name in known if not name.startswith("_"))
                match = difflib.get_close_matches(key, names, n=1)
                if match:
                    print(f"[warning] unknown setting {key!r}, did you mean {match[0]!r}?")
                else:
                    print(f"[warning] unknown setting {key!r}")
        cfg._record_baseline(path, raw)
        return cfg

    def save(self, path: Path = CONFIG_PATH) -> None:
        current = self._known_values()
        resolved = str(path.resolve())
        disk: dict | None = None
        if path.exists():
            try:
                parsed = json.loads(path.read_text(encoding="utf-8-sig"))
                if not isinstance(parsed, dict):
                    raise ValueError("expected a JSON object")
                disk = parsed
            except FileNotFoundError:
                disk = None
            except Exception as exc:
                backup = _preserve_broken(path)
                if backup is None:
                    raise OSError(f"could not preserve broken {path.name} before saving") from exc
                print(
                    f"[warning] could not read {path.name} before saving ({exc}); "
                    f"original kept at {backup}"
                )

        merging = (
            disk is not None
            and self._loaded_values is not None
            and self._loaded_raw is not None
            and self._loaded_path == resolved
        )
        data: dict = {}
        preserved_disk_keys: set[str] = set()
        if merging:
            # Keep values edited or removed in the file while whisperkey ran; if
            # the same key changed in memory too, whisperkey's in-memory change wins.
            for key, value in current.items():
                mem_changed = not _same_value(value, self._loaded_values[key])
                disk_removed = key not in disk and key in self._loaded_raw
                disk_changed = key in disk and (
                    key not in self._loaded_raw
                    or not _same_value(disk[key], self._loaded_raw[key])
                )
                if not mem_changed and (disk_changed or disk_removed):
                    if not disk_removed:
                        data[key] = copy.deepcopy(disk[key])
                    preserved_disk_keys.add(key)
                else:
                    data[key] = value
            unknown = {k: copy.deepcopy(v) for k, v in disk.items() if k not in current}
        else:
            data.update(current)
            unknown = copy.deepcopy(self._unknown)
        data.update(unknown)

        path.parent.mkdir(parents=True, exist_ok=True)
        # Keep the old config intact until the new file is complete and closed on Windows.
        temp = tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, prefix=f"{path.name}.",
            suffix=".tmp", delete=False,
        )
        try:
            with temp:
                json.dump(data, temp, indent=2, ensure_ascii=False)
            os.replace(temp.name, path)
        except BaseException:
            Path(temp.name).unlink(missing_ok=True)
            raise

        self._unknown = unknown
        if merging:
            # Keep the pre-edit disk baseline for keys preserved from disk so
            # follow-up saves do not treat them as unchanged and overwrite them.
            next_raw = copy.deepcopy(data)
            for key in preserved_disk_keys:
                if key in self._loaded_raw:
                    next_raw[key] = copy.deepcopy(self._loaded_raw[key])
                else:
                    next_raw.pop(key, None)
            self._loaded_values = current
            self._loaded_raw = next_raw
        else:
            self._loaded_values = current
            self._loaded_raw = copy.deepcopy(data)
            self._loaded_path = resolved
