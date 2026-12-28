"""The glue: hotkey -> record -> transcribe -> paste, and feeding the UI.

Thread layout:
  main thread  tkinter (overlay, settings) - all UI work goes through it
  tray thread  pystray
  hook thread  capture key state and enqueue work
  shortcuts    ordered key actions, independent of slow transcription and paste
  worker       single consumer: transcription and pasting, keeps speech order

No other thread touches the UI; everything is handed to the main thread
through `ui_q`.
"""

from __future__ import annotations

import queue
import sys
import threading
import time
import tkinter as tk
from functools import partial
from pathlib import Path
from typing import NamedTuple

from . import commands, output
from .audio import MicError, Recorder
from .config import DATA_DIR, MODEL_DIR, Config
from .engine import translate_model_error
from .engine_proc import EngineProxy
from .history import History
from .hotkeys import Hotkeys, KeyCapture, copy_only_modifier, pretty
from .listener import Listener
from .model_download import DownloadError
from .platform import console, paste, send_keys
from .platform import set_clipboard as clip_only
from .punctuation import spoken_punctuation
from .reading import apply_replacements, drop_hallucinations
from .sounds import Sounds
from .speaker import Speaker
from .states import Action, Mode, PttMachine
from .ui import theme as T
from .ui.onboarding import CommandsDialog, NameDialog
from .ui.overlay import Overlay
from .ui.panel import Panel
from .ui.settings import SettingsWindow
from .ui.tray import Tray


def _log(message: str) -> None:
    # The worker thread must survive a console that stopped taking output:
    # a dictation is more important than its log line.
    try:
        print(message)
    except (OSError, ValueError):
        pass


class _TranscriptionRequest(NamedTuple):
    # Keep per-recording overrides with the audio, including while queued for a retry.
    samples: object
    translate: bool = False
    language: str | None = None
    initial_prompt: str | None = None


class App:
    _app_language: str | None = None
    _app_prompt: str | None = None

    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.ui_q: queue.Queue = queue.Queue()
        self.jobs: queue.Queue = queue.Queue()
        self.last_text = ""
        self.history = History(cfg.history_size)
        self._failed_job = None          # (audio, copy_only, voice, spoken_stop) or None
        self._failed_token = 0           # bumped so a queued retry of an older failure is dropped
        self._copy_only = False
        self._translate = False
        self._settings = None
        self._quitting = False

        self.root = tk.Tk()
        self.root.withdraw()
        try:
            # default=: every Toplevel (settings, dialogs) inherits it
            self.root.iconbitmap(default=str(Path(__file__).parent / "assets" / "whisperkey.ico"))
        except tk.TclError:
            pass

        self.overlay = Overlay(self.root, cfg.overlay_offset)
        self.overlay.set_language(cfg.language)
        self.panel = Panel(self.root, self)
        self.sounds = Sounds(cfg.beep, cfg.sound_volume)

        self.machine = PttMachine(cfg.tap_threshold)
        self.recorder = Recorder(cfg.samplerate, cfg.input_device)
        self.engine = EngineProxy(cfg, on_state=self._engine_state,
                                  is_recording=lambda: self.recorder.receiving)
        self.tray = Tray(self)
        # the voice itself loads lazily (warm()), so an unused speaker costs nothing
        self._tts_engine = cfg.tts_engine
        voice_path, loader = self._tts_loader(cfg)
        self.speaker = Speaker(voice_path, cfg.tts_source, cfg.tts_speed,
                               on_error=lambda msg: self._ui(self._show, msg, T.FAIL, 3000),
                               on_voice_rejected=lambda failed, previous: self._ui(
                                   self._restore_voice, failed, previous),
                               loader=loader, engine=self._tts_engine)
        self.listener: Listener | None = None
        self.voice_failure = ""         # why the listener stopped by itself; cfg.voice is kept
        self._voice_dictation = False   # the running dictation was started by voice
        self._voice_started = 0.0
        self._recording_lock = threading.RLock()
        self._voice_send = False
        self._onboarding = False        # the wake-name dialog is open
        self._voice_ended = 0.0         # when the last spoken dictation stopped
        self._send_pending = False      # "send" heard while still transcribing
        self._typed_pid = None          # session typed into without Enter...
        self._typed_at = 0.0            # ...and when
        self._tap_timer: threading.Timer | None = None
        self.overlay.on_seek = lambda f: self._off_ui(self._seek, f)
        self.overlay.on_speed = lambda step: self._off_ui(self._speed, step)
        self._shortcuts = queue.SimpleQueue()
        self._mic_failed_at = 0.0
        self._key_limit_reached = False
        self.keys = Hotkeys(cfg, self._on_down, self._on_up,
                            lambda: self._enqueue(self._on_cancel),
                            lambda: self._enqueue(self.cycle_language),
                            self.repaste, self._speaker_keys)
        self.capture = KeyCapture()

        threading.Thread(target=self._shortcut_worker, daemon=True).start()
        threading.Thread(target=self._worker, daemon=True).start()

    # ---------------------------------------------------------------- helpers

    def _beep(self, kind: str) -> None:
        self.sounds.play(kind)

    def _ui(self, fn, *args) -> None:
        """Queue a UI call for the main thread."""
        self.ui_q.put((fn, args))

    # the public face of the UI queue: used by the tray and hook threads
    post_ui = _ui

    _show_id = 0    # the newest message shown; a restore timer acts only if it still is

    def _show(self, text: str, color: str, hide_after: int | None = None,
              busy: bool = False) -> None:
        self._ui(self._apply_show, text, color, hide_after, busy)

    def _apply_show(self, text: str, color: str, hide_after: int | None,
                    busy: bool) -> None:
        # UI thread, in queue order: each message gets a newer id than the one before
        self._show_id += 1
        if self.cfg.overlay:
            self.overlay.show(text, color, hide_after, busy)
        self.tray.set_accent(color)
        self.tray.set_tooltip(text)
        self.panel.set_status(text, color)
        if hide_after:
            # the tray and panel must not keep the last text or colour after it
            self.root.after(hide_after, partial(self._restore_idle, self._show_id))

    def _restore_idle(self, show_id: int) -> None:
        # a message shown since this timer was armed wins over it
        if show_id != self._show_id:
            return
        # a timed message can appear while the microphone is on (F10, or the
        # previous dictation finishing): never say "ready" during a recording
        if self.recorder.active:
            text, color = self._recording_label(), T.LIVE
        else:
            text, color = "ready", T.INK_DIM
        self.tray.set_accent(color)
        self.tray.set_tooltip(text)
        self.panel.set_status(text, color)

    def _hide(self) -> None:
        self._ui(self.overlay.hide)
        self._ui(self.tray.set_accent, T.INK_DIM)
        self._ui(self.tray.set_tooltip, "ready")
        self._ui(self.panel.set_status, "ready", T.INK_DIM)

    def status_line(self) -> str:
        state = self._recording_label() if self.recorder.active else "ready"
        memory = self.engine.backend
        return f"{state} - language {self.cfg.language}, engine {memory}"

    # ---------------------------------------------------------------- hotkeys

    def _enqueue(self, fn, *args) -> None:
        self._shortcuts.put((fn, args))

    def _shortcut_worker(self) -> None:
        while True:
            action = self._shortcuts.get()
            if action is None or self._quitting:
                return
            fn, args = action
            try:
                fn(*args)
            except Exception as exc:
                self._fail(f"shortcut failed: {exc}")

    def _on_down(self) -> None:
        # Opening the mic can outlast a tap or modifier press.
        now = time.monotonic()
        copy_mod = copy_only_modifier(self.cfg.hotkey, self.cfg.copy_modifier)
        translate_mod = copy_only_modifier(self.cfg.hotkey, self.cfg.translate_modifier)
        if translate_mod == copy_mod:
            translate_mod = None
        self._enqueue(
            self._press,
            now,
            copy_mod is not None and Hotkeys.modifier_held(copy_mod),
            translate_mod is not None and Hotkeys.modifier_held(translate_mod),
        )

    def _on_up(self) -> None:
        self._enqueue(self._release, time.monotonic())

    def _press(self, now: float, copy_only: bool, translate: bool = False) -> None:
        with self._recording_lock:
            if self._key_limit_reached:
                return  # a held key must be released after a timeout or rejected start
            if now < self._mic_failed_at:
                return  # auto-repeat queued while the microphone failed to open
            action = self.machine.key_down(now)
            if action is Action.START:
                if translate and (error := translate_model_error(self.cfg.model)):
                    self.machine.cancel()
                    self._key_limit_reached = True  # ignore auto-repeat until key up
                    self._ui(self.tray.notify, error)
                    self._fail("use medium or large-v3 to translate")
                    return
                self._copy_only = copy_only
                self._translate = translate
                self._start()
            elif action is Action.STOP:
                self._stop()

    def _release(self, now: float) -> None:
        with self._recording_lock:
            self._key_limit_reached = False
            action = self.machine.key_up(now)
            if action is Action.STOP:
                self._stop()
            elif self.machine.mode is Mode.TOGGLE:
                self._show_recording(self._recording_label(toggle=True))

    def _on_cancel(self) -> None:
        with self._recording_lock:
            if self.machine.cancel() is Action.CANCEL:
                self._voice_dictation = self._voice_send = False
                self._copy_only = self._translate = False
                if self._app_language is not None:
                    self._ui(self.overlay.set_language, self.cfg.language)
                self._app_language = self._app_prompt = None
                self.recorder.cancel()
                self._sync_recorder()
                self._beep("stop")
                self._show("cancelled", T.INK_DIM, 700)

    # ---------------------------------------------------------------- read aloud

    def _speaker_keys(self) -> dict:
        if not self.cfg.tts_key:
            return {}
        return {self.cfg.tts_key: self._on_tts_tap,
                self.cfg.tts_prev_key: lambda: self._enqueue(self._chapter_key, -1),
                self.cfg.tts_next_key: lambda: self._enqueue(self._chapter_key, +1)}

    def _chapter_key(self, step: int) -> None:
        """Chapter keys move through the reading while its bar is up; otherwise
        they send their idle shortcut (a knob that also switches terminal tabs)."""
        if self.overlay.reading:
            self._chapter(step)
            return
        idle = self.cfg.tts_next_idle if step > 0 else self.cfg.tts_prev_idle
        if idle:
            send_keys(idle)

    def _off_ui(self, fn, *args) -> None:
        """Overlay clicks arrive on the UI thread; speaker work may render audio."""
        threading.Thread(target=fn, args=args, daemon=True).start()

    def _chapter(self, step: int) -> None:
        sp = self.speaker
        if sp.state == "idle" and not sp.timeline():
            return
        sp.next_chapter() if step > 0 else sp.prev_chapter()
        self._ui(self._show_reading, 2500 if sp.state == "paused" else None)

    def _seek(self, fraction: float) -> None:
        self.speaker.seek(fraction)
        self._ui(self._show_reading, 2500 if self.speaker.state == "paused" else None)

    def _on_tts_tap(self) -> None:
        """Tap: read / pause / resume. Double tap: media play/pause."""
        timer, self._tap_timer = self._tap_timer, None
        if timer is not None and timer.is_alive():
            timer.cancel()
            self._enqueue(send_keys, "play/pause media")
            return
        self._tap_timer = threading.Timer(self.cfg.double_tap, self._tts_toggle)
        self._tap_timer.start()

    def _tts_toggle(self) -> None:
        state = self.speaker.toggle()
        if state == "paused":
            self._ui(self._show_reading, 2500)
        elif state == "playing":
            self._ui(self._show_reading)

    def _speed(self, step: int) -> None:
        sp = self.speaker
        before = sp.speed
        speed = sp.faster() if step > 0 else sp.slower()
        if speed != before:
            self.cfg.tts_speed = speed
            self.cfg.save()
        if sp.state != "idle":
            self._ui(self._show_reading, 2500 if sp.state == "paused" else None)

    def _show_reading(self, hide_after: int | None = None) -> None:
        sp = self.speaker
        if not self.cfg.overlay or self.recorder.active or sp.state == "idle":
            return
        elapsed, total = sp.progress()
        title = sp.title
        if len(title) > 26:
            title = title[:25] + "…"
        label = f"{title}  {_clock(elapsed)}/{_clock(total)}" if title else \
            f"{_clock(elapsed)} / {_clock(total)}"
        self.overlay.show_reading(label, elapsed / total if total else 0.0, sp.timeline(),
                                  sp.speed, sp.state == "playing", hide_after)

    def _tick_reading(self) -> None:
        """Runs in the UI pump: keeps the reading bar live, hides it when done."""
        sp = self.speaker
        if sp is None or not self.overlay.reading or self.recorder.active:
            return
        if sp.state == "playing":
            self._show_reading()
        elif sp.state == "idle":
            self.overlay.hide()

    # ---------------------------------------------------------------- voice commands

    def _voice_lang(self) -> str:
        return commands.language_of(self.cfg.voice_model)

    def voice_on(self) -> bool:
        """Voice commands as the panel shows them: the setting, unless the listener failed."""
        return self.cfg.voice and not self.voice_failure

    def _sync_voice(self) -> None:
        """Start or stop the always-on listener to match `cfg.voice`. Every call is
        a fresh attempt, so an earlier failure is forgotten here."""
        self.voice_failure = ""
        commands.configure(self.cfg.voice_phrases, self.cfg.voice_name, self._voice_lang())
        shared = commands.clashes(self.cfg.voice_phrases, self.cfg.voice_name,
                                  self._voice_lang())
        if shared:
            phrase, first, second = shared[0]
            print(f'[warning] "{phrase}" is a phrase for two commands ({first}, {second}); '
                  f'only {second} can fire')
        if self.cfg.voice and not self.cfg.voice_name:
            # no built-in wake word: ask for one first, then show the commands
            if not self._onboarding:
                self._onboarding = True
                self._ui(self._ask_voice_name)
            return
        if self.cfg.voice and self.listener is None:
            self.speaker.warm()
            self.listener = Listener(str(_data_path(self.cfg.voice_model)), self._on_voice,
                                     log_path=str(DATA_DIR / "voice-log.jsonl"),
                                     transcript_dir=str(DATA_DIR / "transcripts")
                                     if self.cfg.voice_transcript else None,
                                     command_model=self.cfg.voice_command_model,
                                     model_dir=str(MODEL_DIR), language=self._voice_lang(),
                                     command_device=self.cfg.voice_command_device,
                                     start_limit=self.cfg.voice_start_limit,
                                     rejection_limit=self.cfg.voice_rejection_limit,
                                     limit_window=self.cfg.voice_limit_window)
            # a failure must name its listener, so a late report from one that
            # was stopped or replaced cannot drop the current one (_voice_failed)
            self.listener.on_command = partial(self._listener_command, self.listener)
            self.speaker.tap = self.listener.feed_far
            self.listener.start()
            self.listener.warm_command_model()
        elif not self.cfg.voice and self.listener is not None:
            self.speaker.tap = None
            self.listener.stop()
            self.listener = None

    def _voice_failed(self, listener: Listener, message: str) -> None:
        """The listener thread ended (missing model or packages, no microphone).
        Only the current listener counts; one that was stopped or replaced reports
        nothing. The panel shows voice commands off through `voice_on()`, but
        `cfg.voice` and the saved file are left alone: the failure may be transient
        (an unmounted drive, a busy microphone), and the next start should try again."""
        if listener is not self.listener:
            return
        self.speaker.tap = None
        self.listener = None
        self.voice_failure = message
        self.tray.notify(message)
        self.tray.refresh()
        if self.panel.visible:
            self.panel.refresh()

    def _ask_voice_name(self) -> None:
        example = commands.TEMPLATES.get(self._voice_lang(), commands.TEMPLATES["en"])
        example = example["dictate"][0].replace("{name}", "").strip()
        NameDialog(self.root, self._voice_named, example)

    def _voice_named(self, name: str | None) -> None:
        self._onboarding = False
        if not name:                    # cancelled: voice commands stay off
            self.cfg.voice = False
            self.cfg.save()
            self.tray.refresh()
            if self.panel.visible:
                self.panel.refresh()
            return
        self.cfg.voice_name = name
        self.cfg.save()
        commands.configure(self.cfg.voice_phrases, name, self._voice_lang())
        self.show_voice_commands(first=True)

    def show_voice_commands(self, first: bool = False) -> None:
        """The command list; on first start, listening begins when it is closed."""
        table = commands.defaults(self.cfg.voice_name, self._voice_lang())
        table.update({a: p for a, p in (self.cfg.voice_phrases or {}).items() if a in table})
        CommandsDialog(self.root, table, self._sync_voice if first else None, first,
                       self.cfg.voice_silence, self.cfg.voice_target)

    def _listener_command(self, listener: Listener, action: str, phrase: str) -> bool | None:
        """Called from a listener thread; a failure is handed to the UI with its listener."""
        if action == "voice_error":
            self.post_ui(self._voice_failed, listener, phrase)
            return None
        return self._on_voice(action, phrase)

    def _on_voice(self, action: str, phrase: str) -> bool | None:
        """A spoken command, from the listener thread."""
        sp = self.speaker
        if action == "dictate":
            if sp.state == "playing":
                sp.pause()
            with self._recording_lock:
                if self.machine.voice_start() is Action.START:
                    self._copy_only = False
                    self._translate = False
                    self._start(voice=True)
                    if self._voice_dictation:
                        ends = next(iter(commands.DICTATING), "")
                        self._show_recording(f"listening - say '{ends}'")
                        return True
            return False
        elif action == "rate_limit":
            self.post_ui(self.tray.notify, phrase)
        elif action in ("done", "send"):
            with self._recording_lock:
                if self._voice_dictation or self.machine.recording:
                    self._voice_send = action == "send"
                    self.machine.voice_stop()
                    self._stop(spoken_stop=True)
                elif action == "send":
                    self._late_send()
        elif action == "cancel":
            self._on_cancel()
        elif action == "wake":
            # the name was heard; the second stage is listening for the rest.
            # No beep: 61 of 85 logged wakes were videos or phone talk, so the
            # sound waits for Whisper - each confirmed action makes its own
            if not self.recorder.active and sp.state != "playing":
                self._show("listening for a command", T.AMBER, 3000)
        elif action == "unheard":
            if not self.recorder.active:
                self._show("did not catch that", T.INK_DIM, 1200)
        elif action == "attention":
            # "<name> ..." heard over the reading: stop talking, listen
            if sp.state == "playing":
                sp.pause()
                self._ui(self._show_reading, 2500)
        elif action == "close":
            # like typing /exit in the session that answered last
            pid = console.target(self.cfg.voice_target) if self.cfg.voice_target else None
            if pid and console.type_into(pid, "/exit", enter=True):
                self._beep("done")
                self._show("session closed", T.DONE, 1200)
            else:
                self._fail("no session to close")
        elif action == "read":
            if sp.state != "playing":
                sp.toggle()
            self._ui(self._show_reading)
        elif action == "pause":
            sp.pause()
            self._ui(self._show_reading, 2500)
        elif action == "resume":
            if sp.state != "playing":
                sp.toggle()
            self._ui(self._show_reading)
        elif action in ("next", "prev"):
            self._chapter(+1 if action == "next" else -1)

    def _tick_voice(self) -> None:
        """UI pump: tell the listener the state and enforce dictation limits."""
        # Opening a microphone can block; keep the UI pump responsive.
        if not self._recording_lock.acquire(blocking=False):
            return
        try:
            self._tick_voice_locked()
        finally:
            self._recording_lock.release()

    def _tick_voice_locked(self) -> None:
        # Key recordings have a limit even when the voice listener is disabled.
        if (
            self.recorder.active
            and not self._voice_dictation
            and self.cfg.max_duration > 0
            and time.monotonic() - self.recorder.started_at >= self.cfg.max_duration
        ):
            self._key_limit_reached = self.machine.mode is Mode.HOLD
            self.machine.voice_stop()
            self._stop(at_limit=True)
        ls = self.listener
        if ls is None:
            # Disabling voice commands removes the speech signal needed by dictation.
            if self._voice_dictation and self.recorder.active:
                self._on_cancel()
            return
        sp = self.speaker
        if self.recorder.active:
            ls.state = "dictating"
        elif sp.state != "idle":
            ls.state = "reading"
        else:
            ls.state = "idle"
        ls.playing_text = sp.sentence if sp.state == "playing" else ""
        if self._voice_dictation and self.recorder.active:
            now = time.monotonic()
            elapsed = now - self._voice_started
            speech = ls.last_confirmed_speech > self._voice_started
            at_limit = elapsed >= self.cfg.voice_max_duration
            if not speech:
                if elapsed >= self.cfg.voice_start_timeout or at_limit:
                    self._on_cancel()
                return
            # Preserve the original silence grace once speech has begun.
            ref = max(ls.last_speech, self._voice_started + 1.5)
            if at_limit or now - ref > self.cfg.voice_silence:
                self.machine.voice_stop()
                self._stop(at_limit=at_limit)

    # ---------------------------------------------------------------- recording

    def _recording_label(self, *, toggle: bool = False) -> str:
        if self._translate:
            base = "translate, copy" if self._copy_only else "translate"
        else:
            base = "copying" if self._copy_only else "listening"
        return f"{base} ({pretty(self.cfg.hotkey)} ends it)" if toggle else base

    def _show_recording(self, label: str) -> None:
        if self.recorder.using_default:
            label = ("translate (using default mic)" if self._translate
                     else "mic missing - using default")
        self._show(label, T.LIVE)

    def _start(self, voice: bool = False) -> None:
        rule = (
            output.app_rule(self.cfg.app_rules, output.foreground_process())
            if self.cfg.app_rules else {}
        )
        # The foreground program may change while the microphone is open.
        self._app_prompt = rule.get("initial_prompt")
        self._app_language = rule.get("language")
        if self._app_prompt is not None and self._app_language is None:
            self._app_language = self.cfg.language
        reading = self.speaker is not None and self.speaker.state != "idle"
        if self.speaker is not None and self.speaker.state == "playing":
            self.speaker.pause()          # do not talk over the dictation
        try:
            if reading:
                self.recorder.start(allow_refresh=False)
            else:
                self.recorder.start()
        except MicError as exc:
            self._mic_failed_at = time.monotonic()
            self.machine.cancel()
            self._copy_only = self._translate = False
            self._app_language = self._app_prompt = None
            self._fail(f"microphone did not open: {exc}")
            return
        if voice:
            self._voice_started = self.recorder.started_at
            if self.listener is not None:
                self.listener.begin_dictation(self._voice_started)
            self._voice_dictation = True
        # fire the process now so loading overlaps with speech
        self.engine.start_async()
        self._beep("start")
        if self._app_language is not None:
            self._ui(self.overlay.set_language, self._app_language)
        self._show_recording(self._recording_label())

    def _stop(self, *, at_limit: bool = False, spoken_stop: bool = False) -> None:
        samplerate = self.recorder.samplerate
        audio = self.recorder.stop()
        self._sync_recorder()
        voice, send = self._voice_dictation, self._voice_send
        copy_only, translate = self._copy_only, self._translate
        app_language, app_prompt = self._app_language, self._app_prompt
        self._voice_dictation = self._voice_send = False
        self._copy_only = self._translate = False
        self._app_language = self._app_prompt = None
        if app_language is not None:
            self._ui(self.overlay.set_language, self.cfg.language)
        if voice:
            self._voice_ended = time.monotonic()
            self._send_pending = False
            self._typed_pid = None
        self._beep("stop")
        # A configured time limit should submit even a short recording; a manual
        # stop still filters accidental taps, and empty audio is never submitted.
        if audio is None or len(audio) == 0 or (
            not at_limit and len(audio) / samplerate < self.cfg.min_duration
        ):
            self._hide()
            return
        self._show("time limit, sending" if at_limit else "transcribing", T.AMBER, busy=True)
        self._job_waiting = True
        if translate or app_language is not None:
            audio = _TranscriptionRequest(
                audio, translate=translate, language=app_language, initial_prompt=app_prompt,
            )
        self.jobs.put((audio, copy_only, voice, send, spoken_stop))

    def _fail(self, message: str) -> None:
        # the overlay disappears after 2.5 s; keep the reason in the console
        _log(f"[error] {message}")
        self._beep("fail")
        self._show(message, T.FAIL, 2500)

    # ---------------------------------------------------------------- worker

    _job_waiting = False    # a dictation waits for the engine

    def _engine_state(self, kind: str, message: str) -> None:
        # The engine starts together with the recording, so these arrive while
        # the microphone is open: "listening" has to stay on screen.
        if self.recorder.active:
            return
        if kind in ("downloading", "loading"):
            if self._job_waiting:
                self._show(message, T.AMBER, busy=True)
            elif kind == "downloading":
                # nothing follows a cancelled recording, so let it hide itself
                self._show(message, T.AMBER, 3000, busy=True)
        elif kind == "download_error":
            self._show(message, T.FAIL, 5000)

    def _worker(self) -> None:
        while True:
            job = self.jobs.get()
            if isinstance(job, tuple) and len(job) == 2 and job[0] == "copy":
                self._copy_recent(job[1])
                continue
            if isinstance(job, str):
                self._repaste(job)
                continue
            if isinstance(job, tuple) and isinstance(job[0], str) and job[0] == "retry":
                _, token, audio, copy_only, voice, spoken_stop = job
                # Cleared, or a newer failure replaced it, while this sat in the queue.
                if self._failed_job is None or token != self._failed_token:
                    continue
                # A retry types or pastes into whatever is active now. It must
                # not press Enter in a session the first attempt never reached.
                send = False
            else:
                audio, copy_only, voice, send, spoken_stop = job
            if audio is None:
                return
            samples = audio
            translate = False
            kwargs = {}
            if isinstance(audio, _TranscriptionRequest):
                samples, translate = audio.samples, audio.translate
                if translate:
                    kwargs["task"] = "translate"
                if audio.language is not None:
                    kwargs["language"] = audio.language
                if audio.initial_prompt is not None:
                    kwargs["initial_prompt"] = audio.initial_prompt
            try:
                result = self.engine.transcribe(samples, **kwargs)
            except DownloadError as exc:
                self._keep_failed(audio, copy_only, voice, spoken_stop)
                self._fail(str(exc))
                continue
            except Exception as exc:
                self._keep_failed(audio, copy_only, voice, spoken_stop)
                self._fail(f"transcription failed: {exc}")
                continue
            finally:
                self._job_waiting = False

            # Whisper makes up subtitle credits ("Altyazı M.K.") on trailing silence
            result.text = drop_hallucinations(result.text)
            if spoken_stop:
                # the closing "Dayı tamam" is heard by Whisper too
                result.text = drop_hallucinations(commands.strip_tail(result.text))
            if self.cfg.spoken_punctuation:
                result.text = spoken_punctuation(
                    result.text, "en" if translate else result.language,
                )
            result.text = apply_replacements(result.text, self.cfg.replacements)
            if not result.text:
                _log(f"[whisperkey] no speech found ({result.audio_sec:.1f} s of silence)")
                self._drop_failed()
                self._show("no speech", T.FAIL, 1800)
                continue

            # The recording survived. A newer dictation replaces a failed one,
            # including this success and a "no speech" result above.
            self._drop_failed()
            self.last_text = result.text
            self.history.add(result.text)
            self._ui(self.tray.refresh)
            tag = f"{result.language}->en" if translate else result.language
            _log(f"[{tag}] {result.text}   "
                 f"({result.audio_sec:.1f} s audio / {result.elapsed:.1f} s processing)")

            try:
                ok, label, foreground_pasted = output.deliver(
                    result.text, self.cfg, self._paste, clip_only, self._deliver_to_session,
                    voice=voice, send=send, copy_only=copy_only,
                )
                if foreground_pasted and send:
                    time.sleep(0.15)    # let the paste land before Enter
                    send_keys("enter")
                    label = f"sent: {label or self._preview(result.text)}"
            except Exception as exc:
                self._fail(f"delivery failed: {exc}")
                continue
            label = label or self._preview(result.text)
            if ok:
                self._beep("done")
                self._show(label, T.DONE, 1100)
            else:
                self._fail(label)

    SEND_GRACE = 15.0   # s after a spoken dictation in which "send" still applies

    def _late_send(self) -> None:
        """ "Send" after a pause: silence already ended the dictation.

        Still transcribing - the delivery will press Enter. Already typed -
        press Enter in that session now. Anything older is ignored.
        """
        now = time.monotonic()
        if now - self._voice_ended < self.SEND_GRACE:
            if self._typed_pid and self._typed_at >= self._voice_ended:
                if console.type_into(self._typed_pid, "", enter=True):
                    self._beep("done")
                    self._show("sent", T.DONE, 900)
            else:
                # A Claude launch may still fail and need session delivery.
                self._send_pending = True

    def _deliver_to_session(self, text: str, send: bool) -> tuple[bool, str]:
        pid = console.target(self.cfg.voice_target)
        send = send or self._send_pending
        self._send_pending = False
        if pid and console.type_into(pid, text, enter=send):
            self._typed_pid, self._typed_at = (None if send else pid), time.monotonic()
            return True, ("sent: " if send else "typed: ") + self._preview(text, 36)
        # no live session: keep the words, never type into whatever is in front
        ok = clip_only(text)
        _log(f"[voice] no session to type into (pid {pid}); copied instead")
        return ok, "no session - copied" if ok else "clipboard locked"

    @staticmethod
    def _preview(text: str, limit: int = 44) -> str:
        text = " ".join(text.split())
        return text if len(text) <= limit else text[: limit - 1] + "…"

    # ---------------------------------------------------------------- commands

    def cycle_language(self) -> None:
        order = list(self.cfg.language_cycle) or ["auto"]
        try:
            nxt = order[(order.index(self.cfg.language) + 1) % len(order)]
        except ValueError:
            nxt = order[0]
        self.cfg.language = nxt
        self.cfg.save()
        effective = self._app_language or self.cfg.language
        self._ui(self.overlay.set_language, effective)
        self._ui(self.tray.refresh)
        self._show(f"language: {effective}", T.AMBER, 900)

    def set_language(self, code: str) -> None:
        self.cfg.language = code
        self.cfg.save()
        self._ui(self.overlay.set_language, self._app_language or code)
        self._ui(self.tray.refresh)

    def _paste(self, text: str, paste_keys: str, restore: bool) -> bool:
        return paste(
            text, paste_keys, restore, hotkey=self.cfg.hotkey,
            lang_key=self.cfg.lang_key, repaste_key=self.cfg.repaste_key,
        )

    def copy_recent(self, text: str) -> None:
        # The worker also pastes. A click must wait, or it can replace the
        # clipboard while that paste is still putting the old contents back.
        if text:
            self.jobs.put(("copy", text))

    def _copy_recent(self, text: str) -> None:
        try:
            ok = clip_only(text)
        except Exception as exc:
            self._fail(f"copy failed: {exc}")
            return
        if not ok:
            self._fail("clipboard locked")
            return
        # F8 repeats this line. A failed copy leaves the previous one alone.
        self.last_text = text
        self._show(self._preview(text), T.DONE, 900)

    def has_retry(self) -> bool:
        return self._failed_job is not None

    def retry_last(self) -> None:
        job = self._failed_job
        if job is None:
            return
        audio, copy_only, voice, spoken_stop = job
        self.jobs.put(("retry", self._failed_token, audio, copy_only, voice, spoken_stop))

    def _keep_failed(self, audio, copy_only, voice, spoken_stop) -> None:
        # In memory only. Two failures in a row keep the later recording.
        # The token changes so a retry queued for the previous recording is skipped.
        self._failed_token += 1
        self._failed_job = (audio, copy_only, voice, spoken_stop)
        self._ui(self.tray.refresh)

    def _drop_failed(self) -> None:
        if self._failed_job is None:
            return
        self._failed_job = None
        self._ui(self.tray.refresh)

    def clear_history(self) -> None:
        self.history.clear()
        self._failed_job = None
        self.last_text = ""
        self._ui(self.tray.refresh)
        # Drop any preview of the cleared text from the overlay, tray tooltip and panel.
        # While recording they show that the microphone is on, so they stay.
        if not self.recorder.active:
            self._hide()

    def repaste(self) -> None:
        # Snapshot the text at keypress. The same worker finishes any ongoing
        # dictation paste (including clipboard restoration) before this one.
        text = self.last_text
        if text:
            self.jobs.put(text)
        elif not self.recorder.active:
            self._show("nothing to paste", T.INK_DIM, 1100)

    def _repaste(self, text: str) -> None:
        try:
            ok = self._paste(text, self.cfg.paste_keys, self.cfg.restore_clipboard)
        except Exception as exc:
            # A rejected shortcut must not stop the transcription worker.
            self._fail(f"paste failed: {exc}")
            return
        if ok:
            self._show(self._preview(text), T.DONE, 900)
        else:
            self._fail("clipboard locked")

    def toggle_keep_warm(self) -> None:
        self.cfg.keep_warm = not self.cfg.keep_warm
        self.cfg.save()
        if self.cfg.keep_warm:
            self.engine.start_async()
        self._ui(self.tray.refresh)

    def unload_model(self) -> None:
        threading.Thread(target=self.engine.unload, daemon=True).start()

    # ---------------------------------------------------------------- panel

    def toggle_panel(self) -> None:
        """Left click on the tray. The tray runs on its own thread, so queue it."""
        self._ui(self.panel.toggle)

    def apply_quick_setting(self, key: str) -> None:
        """A single setting flipped from the panel - applied without a window."""
        if key == "beep":
            self.sounds.enabled = self.cfg.beep
        elif key == "overlay" and not self.cfg.overlay:
            self.overlay.hide()
        elif key == "voice":
            self._sync_voice()
        self.tray.refresh()

    # ---------------------------------------------------------- key capture

    def begin_key_capture(self, on_done) -> None:
        """Read the next key press.

        Global hooks are removed while this runs - otherwise the key being
        captured would start a recording at the same time.
        """
        self.keys.unbind()

        def finished(value):
            self.keys.bind()
            self._ui(on_done, value)

        self.capture.start(finished)

    def cancel_key_capture(self) -> None:
        self.capture.cancel()

    def open_settings(self) -> None:
        self._ui(self._open_settings_main)

    def _open_settings_main(self) -> None:
        if self._settings is not None:
            self._settings.focus()
            return
        self._settings = SettingsWindow(self.root, self)

    def settings_closed(self) -> None:
        self._settings = None

    def _sync_recorder(self) -> None:
        # Settings can change mid-dictation. Keep the stream and its frames
        # until stop or cancel, then apply the latest saved input settings.
        with self._recording_lock:
            if self.recorder.active:
                return
            if (self.recorder.samplerate, self.recorder.device) != (
                self.cfg.samplerate, self.cfg.input_device
            ):
                self.recorder = Recorder(self.cfg.samplerate, self.cfg.input_device)

    def set_start_with_windows(self, on: bool) -> None:
        """Write the per-user Run key. Settings reads that key when it opens."""
        from .startup import set_enabled

        set_enabled(bool(on))

    @staticmethod
    def _tts_loader(cfg: Config):
        if cfg.tts_engine == "kokoro":
            from .kokoro import load_kokoro_voice

            return str(_data_path(cfg.tts_kokoro_model)), partial(
                load_kokoro_voice,
                voices_path=str(_data_path(cfg.tts_kokoro_voices)),
                voice=cfg.tts_kokoro_voice,
                lang=cfg.tts_kokoro_lang,
            )
        return str(_data_path(cfg.tts_voice)), None

    def _restore_voice(self, failed: str, previous: str) -> None:
        if str(_data_path(self.cfg.tts_voice)) != failed:
            return
        path = Path(previous)
        self.cfg.tts_voice = path.relative_to(DATA_DIR).as_posix() if path.is_relative_to(
            DATA_DIR
        ) else str(path)
        self.cfg.save()
        if self._settings is not None:
            self._settings.vars["tts_voice"].set(self.cfg.tts_voice)

    def apply_settings(self, reload_model: bool, rebind: bool) -> None:
        self.machine.tap_threshold = self.cfg.tap_threshold
        self.overlay.offset = self.cfg.overlay_offset
        self.overlay.set_language(self._app_language or self.cfg.language)
        self.sounds.enabled = self.cfg.beep
        self.sounds.set_volume(self.cfg.sound_volume)
        self._sync_recorder()
        voice_path = str(_data_path(self.cfg.tts_voice)) if self._tts_engine == "piper" else None
        self.speaker.configure(self.cfg.tts_source, self.cfg.tts_speed, voice_path)
        if reload_model:
            threading.Thread(target=self.engine.unload, daemon=True).start()
        if rebind:
            self.keys.unbind()
            self.keys.bind()
        if self.cfg.tts_key:
            self.speaker.warm()
        self._sync_voice()
        self.history.set_limit(self.cfg.history_size)
        self.tray.refresh()
        if self.panel.visible:
            self.panel.refresh()

    def quit(self) -> None:
        if self._quitting:
            return
        self._quitting = True
        self._failed_job = None
        self.history.clear()
        self.capture.cancel()
        self.keys.unbind()
        self._shortcuts.put(None)
        if self.speaker is not None:
            self.speaker.stop()
        if self.listener is not None:
            self.listener.stop()
        self.jobs.put((None, False, False, False, False))
        self.engine.close()
        self.tray.stop()
        self._ui(self.root.quit)

    # ---------------------------------------------------------------- loop

    def _pump(self) -> None:
        while True:
            try:
                fn, args = self.ui_q.get_nowait()
            except queue.Empty:
                break
            try:
                fn(*args)
            except Exception as exc:
                print(f"[warning] could not update the interface: {exc}")
        if self.recorder.active and self.cfg.overlay:
            self.overlay.set_level(self.recorder.level)
        self._tick_reading()
        self._tick_voice()
        self.root.after(33, self._pump)

    def run(self) -> None:
        self.keys.bind()
        self.tray.start()
        if self.cfg.tts_key:
            self.speaker.warm()
        self._sync_voice()
        if self.cfg.keep_warm:
            self.engine.start_async()
        print(
            f"\n  whisperkey is running. Left click the tray icon for "
            f"the panel, right click for the menu.\n"
            f"  Hold {pretty(self.cfg.hotkey)} and talk; it is pasted when "
            f"you let go.\n"
            f"  A short tap turns on hands-free mode, Esc cancels.\n"
            f"  {pretty(self.cfg.lang_key)} switches language, "
            f"{pretty(self.cfg.repaste_key)} pastes the last text again.\n"
        )
        self.root.after(33, self._pump)
        try:
            self.root.mainloop()
        except KeyboardInterrupt:
            pass
        finally:
            self.quit()
            sys.stdout.flush()


def _clock(seconds: float) -> str:
    seconds = int(seconds + 0.5)
    return f"{seconds // 60}:{seconds % 60:02d}"


def _data_path(path: str) -> Path:
    p = Path(path).expanduser()
    return p if p.is_absolute() else DATA_DIR / p
