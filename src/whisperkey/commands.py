"""Voice commands: which phrases are listened for, and whether a hit is real.

Pure and dependency free, like `states.py`. The audio side is `listener.py`.

Two recognizers hear the same audio. The grammar one only knows the command
phrases, so it maps *anything* to the nearest command ("dayım geldi" became
"dayı gönder" in testing). The free one transcribes normally. A command counts
only when the free transcript sounds like it too.
"""

from __future__ import annotations

import re
import threading
import unicodedata
from collections.abc import Iterator
from difflib import SequenceMatcher
from typing import TypedDict


class PhraseRule(TypedDict):
    phrase: str
    whole_utterance: bool


TemplatePhrase = str | PhraseRule

# action -> phrase templates per language; {name} is the wake name the user
# picks on first start. The language must match the Vosk model's.
TEMPLATES = {
    "pl": {
        "dictate": ["{name} dyktuj"],
        "read": ["{name} przeczytaj"],
        "next": [
            {"phrase": "następny", "whole_utterance": True},
            "następny fragment",
        ],
        "prev": [
            "poprzedni rozdział",
            {"phrase": "poprzedni", "whole_utterance": True},
            {"phrase": "wróć", "whole_utterance": True},
        ],
        "pause": ["zatrzymaj", "pauza", "{name} zatrzymaj"],
        "resume": ["wznów", "kontynuuj"],
        "done": ["{name} gotowe"],
        "send": ["{name} wyślij"],
        "cancel": ["{name} anuluj"],
        "close": ["{name} zamknij", "{name} zamknij sesję"],
    },
    "tr": {
        "dictate": ["{name} dinle"],
        "read": ["{name} oku"],
        "next": ["sonraki", "bir sonraki"],
        "prev": ["önceki", "bir önceki"],
        "pause": ["dur", "okumayı durdur", "{name} dur"],
        "resume": ["devam", "devam et", "okumayı başlat"],
        "done": ["{name} tamam"],
        "send": ["{name} gönder"],
        "cancel": ["{name} iptal"],
        "close": ["{name} kapat", "{name} oturumu kapat"],
    },
    "de": {
        "dictate": ["{name} hör zu"],
        "read": ["{name} lies vor"],
        "next": [
            {"phrase": "nächster", "whole_utterance": True},
            "nächster abschnitt",
        ],
        "prev": [
            "vorheriger abschnitt",
            {"phrase": "vorheriger", "whole_utterance": True},
            {"phrase": "zurück", "whole_utterance": True},
        ],
        "pause": ["anhalten", "pause", "{name} anhalten"],
        "resume": [{"phrase": "weiter", "whole_utterance": True}, "lies weiter"],
        "done": ["{name} fertig"],
        "send": ["{name} abschicken"],
        "cancel": ["{name} abbrechen"],
        "close": ["{name} schließen", "{name} sitzung schließen"],
    },
    "es": {
        "dictate": ["{name} escucha"],
        "read": ["{name} lee"],
        "next": [
            {"phrase": "siguiente", "whole_utterance": True},
            "siguiente parte",
        ],
        "prev": [
            "parte anterior",
            {"phrase": "anterior", "whole_utterance": True},
            {"phrase": "regresa", "whole_utterance": True},
        ],
        "pause": [
            "detente",
            {"phrase": "pausa", "whole_utterance": True},
            "{name} detente",
        ],
        "resume": [{"phrase": "sigue", "whole_utterance": True}, "sigue leyendo"],
        "done": ["{name} listo"],
        "send": ["{name} envía"],
        "cancel": ["{name} cancela"],
        "close": ["{name} cierra", "{name} cierra la sesión"],
    },
    "fr": {
        "dictate": ["{name} écoute"],
        "read": ["{name} lis"],
        "next": [
            {"phrase": "suivant", "whole_utterance": True},
            "partie suivante",
        ],
        "prev": [
            "partie précédente",
            {"phrase": "précédent", "whole_utterance": True},
            {"phrase": "reviens", "whole_utterance": True},
        ],
        "pause": [
            "arrête",
            {"phrase": "pause", "whole_utterance": True},
            "{name} arrête",
        ],
        "resume": [
            {"phrase": "continue", "whole_utterance": True},
            "continue la lecture",
        ],
        "done": ["{name} terminé"],
        "send": ["{name} envoie"],
        "cancel": ["{name} annule"],
        "close": ["{name} ferme", "{name} ferme la session"],
    },
    "pt": {
        "dictate": ["{name} escute"],
        "read": ["{name} leia"],
        "next": [
            {"phrase": "próximo", "whole_utterance": True},
            "próxima parte",
        ],
        "prev": [
            "parte anterior",
            {"phrase": "anterior", "whole_utterance": True},
            {"phrase": "volte", "whole_utterance": True},
        ],
        "pause": [
            "pare",
            {"phrase": "pausa", "whole_utterance": True},
            "{name} pare",
        ],
        "resume": [
            {"phrase": "continue", "whole_utterance": True},
            "continue lendo",
        ],
        "done": ["{name} pronto"],
        "send": ["{name} envie"],
        "cancel": ["{name} cancele"],
        "close": ["{name} feche", "{name} feche a sessão"],
    },
    "en": {
        "dictate": ["{name} listen"],
        "read": ["{name} read"],
        "next": ["next", "next part"],
        "prev": ["previous", "go back"],
        "pause": ["stop", "pause", "{name} stop"],
        "resume": ["resume", "continue"],
        "done": ["{name} done"],
        "send": ["{name} send"],
        "cancel": ["{name} cancel"],
        "close": ["{name} close", "{name} exit"],
    },
}
WAKE_ACTIONS = ("dictate", "read", "close")
READING_ACTIONS = ("next", "prev", "pause", "resume")
DICTATING_ACTIONS = ("done", "send", "cancel")

WAKE: dict[str, str] = {}
READING: dict[str, str] = {}
DICTATING: dict[str, str] = {}
_WHOLE_UTTERANCE: set[tuple[str, str]] = set()


def language_of(model_path: str) -> str:
    """Template language from the Vosk model folder name (vosk-model-small-tr-0.3)."""
    parts = re.split(r"[-_./\\]", model_path.lower())
    return next((p for p in parts if p in TEMPLATES), "en")


def _expanded(items: list[TemplatePhrase], name: str) -> list[tuple[str, bool]]:
    name = norm(name)
    expanded = []
    for item in items:
        if isinstance(item, str):
            template, whole_utterance = item, False
        else:
            template, whole_utterance = item["phrase"], item["whole_utterance"]
        if not name and "{name}" in template:
            continue
        expanded.append((norm(template.format(name=name)), whole_utterance))
    return expanded


def defaults(name: str, lang: str = "tr") -> dict[str, list[str]]:
    """Phrases for a wake name. Without a name, phrases that need one are left
    out - a bare "listen" would fire on every sentence that contains it."""
    table = TEMPLATES.get(lang, TEMPLATES["en"])
    return {action: [phrase for phrase, _ in _expanded(items, name)]
            for action, items in table.items()}


_grammar_lock = threading.Lock()


def table(mapping: dict | None = None, name: str = "", lang: str = "tr") -> dict[str, list[str]]:
    """The phrases `configure()` would listen for, without touching the live state."""
    result = defaults(name, lang)
    for action, items in (mapping or {}).items():
        if action in result:
            result[action] = [norm(p) for p in items if norm(p)]
    return result


def configure(mapping: dict | None = None, name: str = "", lang: str = "tr") -> None:
    """Load phrases: the language's templates with `name`, then overrides
    (action -> list of phrases) from the config."""
    global _WHOLE_UTTERANCE

    template = TEMPLATES.get(lang, TEMPLATES["en"])
    heard = table(mapping, name, lang)
    whole_utterance = {
        (phrase, action)
        for action, items in template.items()
        for phrase, required in _expanded(items, name) if required
    }
    configured = {
        (phrase, action) for action, items in heard.items() for phrase in items
    }
    with _grammar_lock:
        _WHOLE_UTTERANCE = whole_utterance & configured
        for target, actions in ((WAKE, WAKE_ACTIONS), (READING, READING_ACTIONS),
                                (DICTATING, DICTATING_ACTIONS)):
            target.clear()
            target.update({p: a for a in actions for p in heard[a]})

MIN_SIMILARITY = 0.65
MIN_JOINED = 0.8
MIN_CONFIDENCE = 0.7
MIN_CONFIDENCE_ALONE = 0.95


def phrases(state: str) -> dict[str, str]:
    """Commands that make sense in a state: idle | reading | dictating.

    "send" is heard everywhere: people pause before saying it, the silence
    ends the dictation first, and the send must still go through (the app
    only honours it right after a dictation was typed).
    """
    send = {p: a for p, a in DICTATING.items() if a == "send"}
    if state == "dictating":
        return dict(DICTATING)
    if state == "reading":
        return {**WAKE, **READING, **send}
    return {**WAKE, **send}


def grammar(state: str) -> list[str]:
    # the bare name too: "dayı ... (pause) ... kapat" is caught by the second
    # stage, which listens on after the name
    with _grammar_lock:
        names = sorted(wake_names()) if state != "dictating" else []
        return [*phrases(state), *names, "[unk]"]


# the actions heard in each state; keep in step with phrases()
STATE_ACTIONS = {
    "idle": (*WAKE_ACTIONS, "send"),
    "reading": (*WAKE_ACTIONS, *READING_ACTIONS, "send"),
    "dictating": DICTATING_ACTIONS,
}


def clashes(mapping: dict | None = None, name: str = "", lang: str = "tr"
            ) -> list[tuple[str, str, str]]:
    """Phrases two commands share where both can be heard: (phrase, action, action).

    `configure()` keeps the last action for a repeated phrase, so the other
    command can never fire and nothing says so. Settings refuses such a table
    and the app warns about one loaded from config.json.
    """
    heard = table(mapping, name, lang)
    found: dict[tuple[str, tuple[str, ...]], None] = {}
    for actions in STATE_ACTIONS.values():
        owners: dict[str, list[str]] = {}
        for action in dict.fromkeys(actions):
            for phrase in dict.fromkeys(heard.get(action, [])):
                owners.setdefault(phrase, []).append(action)
        for phrase, pair in owners.items():
            if len(pair) > 1:
                found.setdefault((phrase, tuple(pair)), None)
    return [(phrase, pair[0], pair[1]) for phrase, pair in sorted(found)]


def _words(text: str) -> Iterator[tuple[int, str]]:
    """Yield each word with its starting offset so strip_tail can slice the original."""
    start = None
    for i, char in enumerate(text):
        if char.isalnum() or char == "_":
            if start is None:
                start = i
        elif start is not None:
            # Vowel signs can continue a word but should not start one on their own.
            if unicodedata.category(char).startswith("M"):
                continue
            yield start, text[start:i]
            start = None
    if start is not None:
        yield start, text[start:]


def norm(text: str) -> str:
    """Lowercase, Turkish-aware, punctuation and accents of i folded."""
    text = text.replace("İ", "i").replace("I", "ı").lower()
    text = unicodedata.normalize("NFC", text)
    text = text.replace("i̇", "i")
    return " ".join(word for _, word in _words(text))


def similar(a: str, b: str) -> float:
    return SequenceMatcher(None, norm(a), norm(b)).ratio()


def accept(command: str, confidences: list[float], free_text: str) -> bool:
    """Is a grammar hit real? The free transcript's tail must sound alike."""
    if command not in {**WAKE, **READING, **DICTATING}:
        return False
    if confidences and min(confidences) < MIN_CONFIDENCE:
        return False
    said = norm(free_text).split()
    want = norm(command).split()
    if not said:
        return False
    # word by word against the end of what was said: "dayım geldi" shares
    # letters with "dayı gönder" as a whole, but "geldi" is no "gönder"
    if len(said) >= len(want):
        tail = said[-len(want):]
        if all(similar(w, s) >= MIN_SIMILARITY for w, s in zip(want, tail, strict=True)):
            return True
    # the free model splits words it does not know: "dayı dinle" -> "da iyi
    # dinle". Compare without spaces against one word more, more strictly.
    # The start must match too: "kapıyı kapat" is close to "dayıkapat" as a
    # whole, but it does not begin like the wake name.
    joined = "".join(want)
    for k in (len(want) + 1, len(want) + 2):
        if k > len(said):
            continue
        tail = "".join(said[-k:])
        if tail[:2] == joined[:2] and similar(joined, tail) >= MIN_JOINED:
            return True
    return False


def trusted_alone(confidences: list[float]) -> bool:
    """While reading, the speaker drowns the free recognizer; a very sure
    grammar hit is enough there (the echo check still applies)."""
    return bool(confidences) and min(confidences) >= MIN_CONFIDENCE_ALONE


def wake_names() -> set[str]:
    return {p.split()[0] for p in WAKE if len(p.split()) > 1}


def intent(text: str, state: str) -> str | None:
    """Second stage: the action in a free sentence Whisper wrote after the
    wake name - "dayı bir önceki bölüme dön" -> prev, "dayı bunu oku" -> read.

    Each phrase minus the wake name is a pattern; its words must appear in
    the sentence in order (each one fuzzily). The pattern covering the most
    words wins, so "okumayı durdur" beats a bare "dur".
    """
    words = norm(text).split()
    names = wake_names()
    words = [w for w in words if not any(similar(w, n) >= 0.75 for n in names)]
    best, best_len = None, 0
    for phrase, action in phrases(state).items():
        want = [w for w in phrase.split() if w not in names]
        if not want or len(want) <= best_len:
            continue
        whole_utterance = (phrase, action) in _WHOLE_UTTERANCE
        if whole_utterance and len(words) != len(want):
            continue
        i = 0
        for w in words:
            if i < len(want) and similar(want[i], w) >= 0.75:
                i += 1
        if i == len(want) and (not whole_utterance or i == len(words)):
            best, best_len = action, len(want)
    return best


def addresses_me(phrase: str) -> bool:
    """A phrase that starts with the wake name ("dayı kapat", not "sonraki")."""
    words = norm(phrase).split()
    return bool(words) and words[0] in wake_names()


def sounds_like_wake(text: str) -> bool:
    """Free transcript that resembles a wake phrase - worth logging for tuning."""
    words = norm(text).split()
    for phrase in WAKE:
        first = phrase.split()[0]
        if any(similar(first, w) >= MIN_SIMILARITY for w in words):
            return True
    return False


def echoed(command: str, playing_text: str) -> bool:
    """The command word is in what the speaker is saying right now: our own echo."""
    return bool(playing_text) and f" {norm(command)} " in f" {norm(playing_text)} "


def strip_tail(text: str) -> str:
    """Drop the closing command ("Dayı tamam") that Whisper also transcribed."""
    words = list(_words(text))
    for phrase in sorted(DICTATING, key=lambda p: -len(p.split())):
        want = phrase.split()
        if len(words) < len(want):
            continue
        tail = words[-len(want):]
        if all(similar(w, word) >= MIN_SIMILARITY
               for w, (_, word) in zip(want, tail, strict=True)):
            return text[:tail[0][0]].rstrip(" \t,;:-")
    return text


configure()
