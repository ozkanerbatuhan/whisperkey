import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from whisperkey import commands  # noqa: E402
from whisperkey.commands import accept, echoed, grammar, phrases, strip_tail  # noqa: E402

commands.configure(name="dayı", lang="tr")


def test_norm_keeps_combining_marks_attached_to_words():
    assert commands.norm("सुनो, रुको।") == "सुनो रुको"
    assert commands.norm("किताब") != commands.norm("कतब")
    assert commands.norm("İSTANBUL, IŞIK!") == "istanbul ışık"
    assert commands.norm("e\u0301coute\tarrête") == "écoute arrête"
    assert commands.norm("\u0301 ... ⭐️") == ""


def test_hindi_closing_command_matches_and_leaves_original_text_intact():
    commands.configure({"done": ["सुनो रुको"]})
    try:
        assert phrases("dictating")["सुनो रुको"] == "done"
        assert strip_tail("मेरा संदेश। सुनो, रुको।") == "मेरा संदेश।"
    finally:
        commands.configure(name="dayı", lang="tr")


def test_reading_words_only_while_reading():
    assert "sonraki" not in phrases("idle")
    assert "sonraki" in phrases("reading")
    assert set(phrases("dictating")) == {"dayı tamam", "dayı gönder", "dayı iptal"}
    assert grammar("idle")[-1] == "[unk]"


def test_free_transcript_must_agree():
    # forced matches seen in testing: the free recognizer heard something else
    assert not accept("dayı gönder", [1.0, 1.0], "dayım geldi")
    assert not accept("sonraki", [1.0], "sonra bakarız")
    # near misses of the free recognizer still count
    assert accept("dur", [1.0], "dür")
    assert accept("dayı dinle", [0.98, 1.0], "dayı dinle")
    assert accept("dayı tamam", [0.9, 1.0], "bunu yarın yaparız dayı tamam")


def test_low_confidence_is_rejected():
    assert not accept("sonraki", [0.4], "sonraki")


def test_echo_of_our_own_reading():
    assert echoed("sonraki", "Şimdi sonraki bölüme geçiyoruz.")
    assert not echoed("sonraki", "Bölüm bitti.")
    assert not echoed("dur", "Durum iyi.")


def test_strip_closing_command():
    assert strip_tail("Bunu yarın yaparız. Dayı, tamam.") == "Bunu yarın yaparız."
    assert strip_tail("mesajı yolla dayı gönder") == "mesajı yolla"
    assert strip_tail("tamam dedim ona") == "tamam dedim ona"


def test_phrases_are_configurable():
    from whisperkey import commands

    commands.configure({"dictate": ["hey listen"], "done": ["over"]})
    try:
        assert phrases("idle")["hey listen"] == "dictate"
        assert "dayı dinle" not in phrases("idle")
        assert phrases("dictating")["over"] == "done"
        assert strip_tail("see you tomorrow, over") == "see you tomorrow"
    finally:
        commands.configure(name="dayı", lang="tr")


def test_wake_name_fills_the_templates():
    try:
        commands.configure(name="Jarvis", lang="en")
        assert phrases("idle")["jarvis listen"] == "dictate"
        assert phrases("dictating")["jarvis send"] == "send"
        commands.configure(name="", lang="tr")
        assert phrases("idle") == {}            # no name, no wake phrases
        assert "sonraki" in phrases("reading")  # name-free ones stay
    finally:
        commands.configure(name="dayı", lang="tr")


def test_close_session_phrase():
    assert phrases("idle")["dayı kapat"] == "close"
    assert phrases("reading")["dayı oturumu kapat"] == "close"
    assert "dayı kapat" not in phrases("dictating")
    assert accept("dayı kapat", [1.0, 1.0], "da iyi kapat")
    assert not accept("dayı kapat", [1.0, 1.0], "kapıyı kapat")


def test_language_from_model_folder():
    assert commands.language_of("voices/vosk-model-small-tr-0.3") == "tr"
    assert commands.language_of("voices/vosk-model-small-en-us-0.15") == "en"
    assert commands.language_of("voices/vosk-model-small-pl-0.22") == "pl"
    assert commands.language_of("voices/vosk-model-small-de-0.15") == "de"
    assert commands.language_of("voices/vosk-model-small-es-0.42") == "es"
    assert commands.language_of("voices/vosk-model-small-fr-0.22") == "fr"
    assert commands.language_of("voices/vosk-model-small-pt-0.3") == "pt"
    assert commands.language_of("voices/vosk-model-small-ru-0.22") == "en"


def test_polish_commands_and_normal_sentence():
    from whisperkey import commands
    from whisperkey.commands import intent

    commands.configure(name="komputer", lang="pl")
    try:
        assert phrases("idle")["komputer dyktuj"] == "dictate"
        assert phrases("idle")["komputer przeczytaj"] == "read"
        assert phrases("idle")["komputer zamknij"] == "close"
        assert phrases("dictating")["komputer gotowe"] == "done"
        assert phrases("dictating")["komputer wyślij"] == "send"
        assert phrases("dictating")["komputer anuluj"] == "cancel"
        assert phrases("reading")["następny"] == "next"
        assert phrases("reading")["poprzedni"] == "prev"
        assert phrases("reading")["zatrzymaj"] == "pause"
        assert phrases("reading")["wznów"] == "resume"

        assert intent("następny", "reading") == "next"
        assert intent("komputer dyktuj", "idle") == "dictate"
        assert intent("komputer przeczytaj", "idle") == "read"
        assert intent("komputer zamknij sesję", "idle") == "close"
        assert intent("komputer gotowe", "dictating") == "done"
        assert intent("komputer wyślij", "dictating") == "send"
        assert intent("komputer anuluj", "dictating") == "cancel"
        assert intent("następny fragment", "reading") == "next"
        assert intent("poprzedni rozdział", "reading") == "prev"
        assert intent("zatrzymaj czytanie", "reading") == "pause"
        assert intent("wznów czytanie", "reading") == "resume"
        assert intent("następny przystanek jest za pięć minut", "reading") is None
        assert intent("poprzedni autobus już odjechał", "reading") is None
        assert intent("następny", "idle") is None
        assert intent("dzisiejsza pogoda jest dobra", "idle") is None
    finally:
        commands.configure(name="dayı", lang="tr")


def test_german_commands_and_normal_sentence():
    from whisperkey import commands
    from whisperkey.commands import intent

    commands.configure(name="computer", lang="de")
    try:
        assert phrases("idle")["computer hör zu"] == "dictate"
        assert phrases("idle")["computer lies vor"] == "read"
        assert phrases("idle")["computer schließen"] == "close"
        assert phrases("dictating")["computer fertig"] == "done"
        assert phrases("dictating")["computer abschicken"] == "send"
        assert phrases("dictating")["computer abbrechen"] == "cancel"
        assert phrases("reading")["nächster"] == "next"
        assert phrases("reading")["vorheriger"] == "prev"
        assert phrases("reading")["anhalten"] == "pause"
        assert phrases("reading")["weiter"] == "resume"
        assert commands.clashes(None, "computer", "de") == []

        assert intent("computer hör zu", "idle") == "dictate"
        assert intent("computer lies vor", "idle") == "read"
        assert intent("computer sitzung schließen", "idle") == "close"
        assert intent("computer fertig", "dictating") == "done"
        assert intent("computer abschicken", "dictating") == "send"
        assert intent("computer abbrechen", "dictating") == "cancel"
        assert intent("nächster abschnitt", "reading") == "next"
        assert intent("vorheriger abschnitt", "reading") == "prev"
        assert intent("bitte anhalten", "reading") == "pause"
        assert intent("lies weiter", "reading") == "resume"
        assert intent("der nächste zug kommt in fünf minuten", "reading") is None
        assert intent("der vorherige bus ist schon weg", "reading") is None
        assert intent("nächster", "idle") is None
        assert intent("das wetter ist heute schön", "idle") is None
    finally:
        commands.configure(name="dayı", lang="tr")


def test_spanish_commands_and_normal_sentence():
    from whisperkey import commands
    from whisperkey.commands import intent

    commands.configure(name="ordenador", lang="es")
    try:
        assert phrases("idle")["ordenador escucha"] == "dictate"
        assert phrases("idle")["ordenador lee"] == "read"
        assert phrases("idle")["ordenador cierra"] == "close"
        assert phrases("dictating")["ordenador listo"] == "done"
        assert phrases("dictating")["ordenador envía"] == "send"
        assert phrases("dictating")["ordenador cancela"] == "cancel"
        assert phrases("reading")["siguiente"] == "next"
        assert phrases("reading")["anterior"] == "prev"
        assert phrases("reading")["detente"] == "pause"
        assert phrases("reading")["sigue"] == "resume"
        assert commands.clashes(None, "ordenador", "es") == []

        assert intent("ordenador escucha", "idle") == "dictate"
        assert intent("ordenador lee", "idle") == "read"
        assert intent("ordenador cierra la sesión", "idle") == "close"
        assert intent("ordenador listo", "dictating") == "done"
        assert intent("ordenador envía", "dictating") == "send"
        assert intent("ordenador cancela", "dictating") == "cancel"
        assert intent("siguiente parte", "reading") == "next"
        assert intent("parte anterior", "reading") == "prev"
        assert intent("por favor detente", "reading") == "pause"
        assert intent("sigue leyendo", "reading") == "resume"
        assert intent("el siguiente tren llega en cinco minutos", "reading") is None
        assert intent("el autobús anterior ya salió", "reading") is None
        assert intent("siguiente", "idle") is None
        assert intent("hoy hace buen tiempo", "idle") is None
    finally:
        commands.configure(name="dayı", lang="tr")


def test_french_commands_and_normal_sentence():
    from whisperkey import commands
    from whisperkey.commands import intent

    commands.configure(name="ordinateur", lang="fr")
    try:
        assert phrases("idle")["ordinateur écoute"] == "dictate"
        assert phrases("idle")["ordinateur lis"] == "read"
        assert phrases("idle")["ordinateur ferme"] == "close"
        assert phrases("dictating")["ordinateur terminé"] == "done"
        assert phrases("dictating")["ordinateur envoie"] == "send"
        assert phrases("dictating")["ordinateur annule"] == "cancel"
        assert phrases("reading")["suivant"] == "next"
        assert phrases("reading")["précédent"] == "prev"
        assert phrases("reading")["arrête"] == "pause"
        assert phrases("reading")["continue"] == "resume"
        assert commands.clashes(None, "ordinateur", "fr") == []

        assert intent("ordinateur écoute", "idle") == "dictate"
        assert intent("ordinateur lis", "idle") == "read"
        assert intent("ordinateur ferme la session", "idle") == "close"
        assert intent("ordinateur terminé", "dictating") == "done"
        assert intent("ordinateur envoie", "dictating") == "send"
        assert intent("ordinateur annule", "dictating") == "cancel"
        assert intent("partie suivante", "reading") == "next"
        assert intent("partie précédente", "reading") == "prev"
        assert intent("arrête la lecture", "reading") == "pause"
        assert intent("continue la lecture", "reading") == "resume"
        assert intent("le train suivant arrive dans cinq minutes", "reading") is None
        assert intent("le bus précédent est déjà parti", "reading") is None
        assert intent("suivant", "idle") is None
        assert intent("il fait beau aujourd'hui", "idle") is None
    finally:
        commands.configure(name="dayı", lang="tr")


def test_portuguese_commands_and_normal_sentence():
    from whisperkey import commands
    from whisperkey.commands import intent

    commands.configure(name="computador", lang="pt")
    try:
        assert phrases("idle")["computador escute"] == "dictate"
        assert phrases("idle")["computador leia"] == "read"
        assert phrases("idle")["computador feche"] == "close"
        assert phrases("dictating")["computador pronto"] == "done"
        assert phrases("dictating")["computador envie"] == "send"
        assert phrases("dictating")["computador cancele"] == "cancel"
        assert phrases("reading")["próximo"] == "next"
        assert phrases("reading")["anterior"] == "prev"
        assert phrases("reading")["pare"] == "pause"
        assert phrases("reading")["continue"] == "resume"
        assert commands.clashes(None, "computador", "pt") == []

        assert intent("computador escute", "idle") == "dictate"
        assert intent("computador leia", "idle") == "read"
        assert intent("computador feche a sessão", "idle") == "close"
        assert intent("computador pronto", "dictating") == "done"
        assert intent("computador envie", "dictating") == "send"
        assert intent("computador cancele", "dictating") == "cancel"
        assert intent("próxima parte", "reading") == "next"
        assert intent("parte anterior", "reading") == "prev"
        assert intent("por favor pare", "reading") == "pause"
        assert intent("continue lendo", "reading") == "resume"
        assert intent("o próximo trem chega em cinco minutos", "reading") is None
        assert intent("o ônibus anterior já saiu", "reading") is None
        assert intent("próximo", "idle") is None
        assert intent("hoje o tempo está bom", "idle") is None
    finally:
        commands.configure(name="dayı", lang="tr")


def test_whole_utterance_template_rule_is_language_agnostic(monkeypatch):
    template = {action: list(items) for action, items in commands.TEMPLATES["en"].items()}
    template["next"] = [
        {"phrase": "advance", "whole_utterance": True},
        "next part",
    ]
    monkeypatch.setitem(commands.TEMPLATES, "xx", template)
    commands.configure(name="Jarvis", lang="xx")
    try:
        from whisperkey.commands import intent

        assert intent("advance", "reading") == "next"
        assert intent("please advance", "reading") is None
        assert intent("please read the next part", "reading") == "next"
    finally:
        commands.configure(name="dayı", lang="tr")


def test_turkish_and_english_intent_matching_is_unchanged():
    from whisperkey.commands import intent

    try:
        commands.configure(name="dayı", lang="tr")
        assert intent("dayı bir önceki bölüme dön", "reading") == "prev"
        assert intent("sonraki bölüm", "reading") == "next"
        assert intent("sonraki", "idle") is None

        commands.configure(name="Jarvis", lang="en")
        assert intent("Jarvis go back one chapter", "reading") == "prev"
        assert intent("please read the next part", "reading") == "next"
        assert intent("the weather is nice", "idle") is None
    finally:
        commands.configure(name="dayı", lang="tr")


def test_split_wake_word_still_counts():
    # the free model writes "dayı" as "da iyi" or "da"
    assert accept("dayı dinle", [1.0, 1.0], "da iyi dinle")
    assert accept("dayı dinle", [1.0, 1.0], "da dinle")
    assert not accept("dayı oku", [1.0, 1.0], "daha iyi oku")


def test_send_is_heard_outside_dictation():
    assert phrases("idle")["dayı gönder"] == "send"
    assert phrases("reading")["dayı gönder"] == "send"
    assert "dayı tamam" not in phrases("idle")


def test_sure_grammar_hit_alone():
    from whisperkey.commands import trusted_alone

    assert trusted_alone([1.0])
    assert not trusted_alone([0.59, 1.0])


def test_addresses_me_only_with_the_name():
    from whisperkey.commands import addresses_me

    assert addresses_me("dayı kapat")
    assert addresses_me("dayı gönder")
    assert not addresses_me("sonraki")


def test_second_stage_intent_from_free_sentence():
    from whisperkey.commands import intent

    assert intent("dayı oturmuk kapat.", "idle") == "close"       # Whisper's typo
    assert intent("dayı bir önceki bölümede.", "reading") == "prev"
    assert intent("dahi bunu oku.", "idle") == "read"
    assert intent("dayı okumayı durdur", "reading") == "pause"
    assert intent("bugün hava güzel", "idle") is None
    assert intent("sonraki", "idle") is None                      # reading words only while reading


def test_two_commands_with_the_same_phrase_are_reported():
    found = commands.clashes({"done": ["sam over"], "send": ["sam over"]}, "Sam", "en")
    assert found == [("sam over", "done", "send")]


def test_clash_is_found_after_norm_so_case_and_punctuation_do_not_hide_it():
    found = commands.clashes({"done": ["Sam, over"], "send": ["sam over"]}, "Sam", "en")
    assert found == [("sam over", "done", "send")]


def test_a_phrase_repeated_within_one_command_is_not_a_clash():
    assert commands.clashes({"done": ["sam over", "Sam, over"]}, "Sam", "en") == []


def test_the_same_phrase_in_commands_heard_in_different_states_is_not_a_clash():
    # "next" is only heard while reading, "done" only while dictating
    assert commands.clashes({"next": ["bitir"], "done": ["bitir"]}, "dayı", "tr") == []


def test_defaults_do_not_clash():
    assert commands.clashes(None, "dayı", "tr") == []
    assert commands.clashes(None, "sam", "en") == []


def test_configure_keeps_the_later_command_for_a_repeated_phrase():
    # documents why the check exists: the first command silently stops firing
    commands.configure({"done": ["sam over"], "send": ["sam over"]}, "Sam", "en")
    try:
        assert phrases("dictating")["sam over"] == "send"
    finally:
        commands.configure()
