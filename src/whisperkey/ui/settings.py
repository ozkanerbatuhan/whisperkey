"""The settings window. Two columns, sections split by a hairline, save-apply."""

from __future__ import annotations

import tkinter as tk
from dataclasses import replace
from pathlib import Path
from tkinter import ttk

from .. import commands
from ..audio import list_devices
from ..config import (
    COMPUTE,
    DATA_DIR,
    DEVICES,
    KOKORO_SPEED_MAX,
    LANGUAGE_CHOICES,
    TTS_ENGINES,
    TTS_SPEED_MAX,
    TTS_SPEED_MIN,
    check_number,
    list_voices,
)
from ..hotkeys import check_hotkey, conflicts, pretty
from ..kokoro import kokoro_voice_choices, kokoro_voice_language
from ..platform import dark_titlebar, foreground_area
from ..startup import enabled as starts_with_windows
from . import theme as T
from .keyfield import KeyField
from .placement import scroll_delta, settings_geometry
from .vocabulary import Vocabulary

MODELS = ["tiny", "base", "small", "medium", "large-v3-turbo", "large-v3"]
PASTE = ["ctrl+v", "shift+insert"]
DEFAULT_MIC = "System default"
VOICE_ACTIONS = [
    ("dictate", "Start dictating"), ("done", "Finish (paste)"),
    ("send", "Finish and press Enter"), ("cancel", "Cancel dictation"),
    ("read", "Start reading"), ("pause", "Pause"), ("resume", "Resume"),
    ("next", "Next chapter"), ("prev", "Previous chapter"),
    ("close", "Close the session (/exit)"),
]


class SettingsWindow:
    def __init__(self, root: tk.Tk, app):
        self.px = px = T.Pixels(root)
        self.app = app
        self.cfg = app.cfg
        area = foreground_area()
        self.win = tk.Toplevel(root)
        self.win.withdraw()
        self.win.title("whisperkey settings")
        self.win.configure(bg=T.SHELL)
        self.win.protocol("WM_DELETE_WINDOW", self.close)

        self._style()
        self.vars: dict[str, tk.Variable] = {}
        self.keyfields: dict[str, KeyField] = {}
        self._capturing: KeyField | None = None
        self.row = 0
        # two columns: dictation on the left, read-aloud and voice on the right
        view = tk.Frame(self.win, bg=T.SHELL)
        view.pack(fill="both", expand=True, padx=px(22), pady=(px(10), 0))
        self.canvas = tk.Canvas(view, bg=T.SHELL, bd=0, highlightthickness=0, takefocus=False)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        outer = tk.Frame(self.canvas, bg=T.SHELL)
        self.canvas.create_window(0, 0, window=outer, anchor="nw")
        self.tabs = ttk.Notebook(outer, style="d.TNotebook")
        self.left = tk.Frame(self.tabs, bg=T.SHELL, padx=px(8), pady=px(3))
        self.preferences = tk.Frame(self.tabs, bg=T.SHELL, padx=px(8), pady=px(3))
        self.vocabulary = Vocabulary(self.tabs, self.cfg)
        self.tabs.add(self.left, text="Dictation")
        self.tabs.add(self.vocabulary, text="Vocabulary")
        self.tabs.add(self.preferences, text="Appearance")
        self.right = tk.Frame(outer, bg=T.SHELL)
        self.foot = tk.Frame(self.win, bg=T.SHELL)
        self.tabs.grid(row=0, column=0, sticky="ns")
        self.right.grid(row=0, column=1, sticky="n", padx=(px(32), 0))
        self.foot.pack(side="bottom", before=view, fill="x", padx=px(22), pady=(0, px(10)))
        self.foot.columnconfigure(0, weight=1)
        for col in (self.left, self.preferences, self.right):
            col.columnconfigure(1, weight=1, minsize=px(210))
        self.body = self.left

        self._build()
        self._center(area, view, outer)

    # -- appearance

    def _style(self) -> None:
        # dropdown lists are Tk, not ttk; their colors come from the option database
        self.win.option_add("*TCombobox*Listbox.background", T.WELL)
        self.win.option_add("*TCombobox*Listbox.foreground", T.INK)
        self.win.option_add("*TCombobox*Listbox.selectBackground", T.RAIL)
        self.win.option_add("*TCombobox*Listbox.selectForeground", T.INK)
        style = ttk.Style(self.win)
        style.theme_use("clam")
        # clam draws light edges around tabs and scrollbars unless told otherwise
        edges = dict(bordercolor=T.RAIL, lightcolor=T.SHELL, darkcolor=T.SHELL)
        style.configure("d.TNotebook", background=T.SHELL, borderwidth=0, **edges)
        for name in ("d.Vertical.TScrollbar", "d.Horizontal.TScrollbar"):
            style.configure(name, background=T.WELL, troughcolor=T.SHELL,
                            arrowcolor=T.INK_DIM, **edges)
            style.map(name, background=[("active", T.RAIL), ("disabled", T.SHELL)])
        style.configure("d.TNotebook.Tab", background=T.WELL, foreground=T.INK, **edges,
                        padding=(self.px(12), self.px(5)), font=T.FONT_UI_SEMI)
        style.map("d.TNotebook.Tab", foreground=[("selected", T.AMBER)],
                  background=[("selected", T.RAIL)], lightcolor=[("selected", T.RAIL)])
        style.configure(
            "d.TCombobox",
            fieldbackground=T.WELL, background=T.WELL, foreground=T.INK,
            arrowcolor=T.INK_DIM, bordercolor=T.RAIL, lightcolor=T.RAIL,
            darkcolor=T.RAIL, selectbackground=T.WELL, selectforeground=T.INK,
        )
        style.map("d.TCombobox", fieldbackground=[("readonly", T.WELL)])

    def _scrollbars(self, view, w, h):
        view.rowconfigure(0, weight=1)
        view.columnconfigure(0, weight=1)
        canvas = self.canvas
        across = ttk.Scrollbar(view, orient="horizontal", command=canvas.xview,
                               style="d.Horizontal.TScrollbar")
        down = ttk.Scrollbar(view, command=canvas.yview, style="d.Vertical.TScrollbar")
        canvas.configure(width=w, height=h, scrollregion=(0, 0, w, h),
                         xscrollcommand=across.set, yscrollcommand=down.set)

        def layout(event):
            # Adding one bar can leave too little room for the other axis.
            spare_x, spare_y = event.width - w, event.height - h
            if spare_x < 0 or (spare_y < 0 and spare_x < down.winfo_reqwidth()):
                across.grid(row=1, column=0, sticky="ew")
            else:
                across.grid_remove()
            if spare_y < 0 or (spare_x < 0 and spare_y < across.winfo_reqheight()):
                down.grid(row=0, column=1, sticky="ns")
            else:
                down.grid_remove()

        # Measure the natural size before either bar can add to it.
        self.win.update_idletasks()
        view.bind("<Configure>", layout)
        canvas.bind("<Configure>", self._show_focus)
        self.win.bind("<MouseWheel>", self._wheel)
        self.win.bind("<FocusIn>", self._show_focus)
        # Tk 8.6.12 omits FocusIn when Shift+Tab returns to the parent notebook.
        self.win.bind("<FocusOut>", self._show_focus)
        return down.winfo_reqwidth(), across.winfo_reqheight()

    def _center(self, area, view, form) -> None:
        # Give the hidden window a position before measuring its frame on Windows.
        self.win.geometry(f"+{area[0]}+{area[1]}")
        self.win.update_idletasks()
        bars = self._scrollbars(view, form.winfo_reqwidth(), form.winfo_reqheight())
        dark_titlebar(self.win)
        border = self.win.winfo_rootx() - self.win.winfo_x()
        title = self.win.winfo_rooty() - self.win.winfo_y()
        width, height = self.win.winfo_reqwidth(), self.win.winfo_reqheight()
        self.win.geometry(settings_geometry(area, width, height, border, title, bars))
        self.win.minsize(self.foot.winfo_reqwidth() + 2 * self.px(22),
                         self.foot.winfo_reqheight() + self.px(80))
        self.win.deiconify()

    def _wheel(self, event) -> str | None:
        # The drop-down list has its own grab and consumes the wheel itself.
        if self.win.tk.call("grab", "current", self.win):
            return "break"
        if isinstance(event.widget, tk.Text) and event.widget.yview() != (0, 1):
            return
        steps = -int(event.delta / 120) or (-1 if event.delta > 0 else 1)
        if self.canvas.yview() != (0, 1):
            self.canvas.yview_scroll(steps, "units")
        elif self.canvas.xview() != (0, 1):
            self.canvas.xview_scroll(steps, "units")
        else:
            return
        return "break"

    def _show_focus(self, event) -> None:
        if self.win.tk.call("grab", "current", self.win):
            return
        field = self.win.focus_get()
        if not field or field.winfo_toplevel() != self.win:
            return
        if event.widget not in (field, self.canvas) and field != self.tabs:
            return
        # A button's focus ring may be drawn by the enclosing frame.
        if isinstance(field.master, tk.Frame) and int(field.master["highlightthickness"]):
            field = field.master
        # A replacement can be outside both its own list and the settings view.
        parent = field.master
        while parent is not None and parent != self.win:
            if isinstance(parent, tk.Canvas):
                x = field.winfo_rootx() - parent.winfo_rootx()
                y = field.winfo_rooty() - parent.winfo_rooty()
                dx = scroll_delta(x, field.winfo_width(), parent.winfo_width())
                dy = scroll_delta(y, field.winfo_height(), parent.winfo_height())
                _, _, width, height = parent.bbox("all")
                if dx:
                    parent.xview_moveto((parent.canvasx(0) + dx) / width)
                if dy:
                    parent.yview_moveto((parent.canvasy(0) + dy) / height)
                if parent != self.canvas:
                    parent.update_idletasks()
            parent = parent.master

    # -- row builders

    def _section(self, title: str) -> None:
        pad = (self.px(8) if self.row else 0, self.px(3))
        tk.Label(self.body, text=title, bg=T.SHELL, fg=T.INK,
                 font=T.FONT_UI_SEMI, anchor="w").grid(
            row=self.row, column=0, columnspan=2, sticky="w", pady=pad)
        self.row += 1
        tk.Frame(self.body, bg=T.RAIL, height=1).grid(
            row=self.row, column=0, columnspan=2, sticky="ew", pady=(0, self.px(4)))
        self.row += 1

    def _label(self, text: str) -> None:
        tk.Label(self.body, text=text, bg=T.SHELL, fg=T.INK_DIM,
                 font=T.FONT_UI, anchor="w").grid(
            row=self.row, column=0, sticky="w", pady=self.px(2), padx=(0, self.px(16)))

    def _combo(self, key: str, text: str, values: list[str], value: str) -> ttk.Combobox:
        self._label(text)
        var = tk.StringVar(value=value)
        self.vars[key] = var
        combo = ttk.Combobox(self.body, textvariable=var, values=values, state="readonly",
                             style="d.TCombobox", width=24)
        combo.grid(row=self.row, column=1, sticky="ew", pady=self.px(2))
        # Scroll the form before the class binding can change a closed selection.
        combo.bind("<MouseWheel>", self._wheel)
        self.row += 1
        return combo

    def _entry(self, key: str, text: str, value: str, width: int = 26) -> None:
        self._label(text)
        var = tk.StringVar(value=str(value))
        self.vars[key] = var
        tk.Entry(self.body, textvariable=var, width=width, bg=T.WELL, fg=T.INK,
                 insertbackground=T.INK, relief="flat", highlightthickness=1,
                 highlightbackground=T.RAIL, highlightcolor=T.AMBER,
                 font=T.FONT_UI).grid(row=self.row, column=1, sticky="ew", pady=self.px(2))
        self.row += 1

    def _keyfield(self, key: str, text: str, value: str, optional: bool = False) -> None:
        self._label(text)
        field = KeyField(self.body, value, self._capture_start, self._capture_cancel)
        field.optional = optional       # Backspace clears it (feature off)
        field.grid(row=self.row, column=1, sticky="ew", pady=self.px(2))
        self.keyfields[key] = field
        self.row += 1

    def _slider(self, key: str, text: str, value: float) -> None:
        self._label(text)
        holder = tk.Frame(self.body, bg=T.SHELL)
        holder.grid(row=self.row, column=1, sticky="ew", pady=self.px(2))
        var = tk.IntVar(value=int(round(value * 100)))
        self.vars[key] = var
        tk.Scale(
            holder, variable=var, from_=0, to=100, orient="horizontal",
            bg=T.SHELL, fg=T.INK_DIM, troughcolor=T.WELL, activebackground=T.AMBER,
            bd=0, relief="flat", sliderrelief="flat",
            font=T.FONT_UI, length=self.px(150), showvalue=True, **T.FOCUS_RING,
        ).pack(side="left")
        tk.Button(
            holder, text="preview", command=self._preview_sound, bg=T.SHELL,
            fg=T.AMBER, activebackground=T.SHELL, activeforeground=T.INK,
            font=T.FONT_UI, relief="flat", bd=0, cursor="hand2",
            padx=self.px(10), **T.FOCUS_RING,
        ).pack(side="left", padx=(self.px(10), 0))
        self.row += 1

    def _check(self, key: str, text: str, value: bool) -> None:
        var = tk.BooleanVar(value=value)
        self.vars[key] = var
        tk.Checkbutton(
            self.body, text=text, variable=var, bg=T.SHELL, fg=T.INK,
            activebackground=T.SHELL, activeforeground=T.INK, selectcolor=T.WELL,
            font=T.FONT_UI, anchor="w", relief="flat", bd=0, **T.FOCUS_RING,
        ).grid(row=self.row, column=0, columnspan=2, sticky="w", pady=self.px(3))
        self.row += 1

    # -- content

    def _build(self) -> None:
        cfg = self.cfg

        self._section("Audio and model")
        mics = [DEFAULT_MIC] + [name for _, name, _ in list_devices()]
        current_mic = cfg.input_device or DEFAULT_MIC
        if current_mic not in mics:
            mics.append(current_mic)
        self._combo("input_device", "Microphone", mics, current_mic)
        self._combo("model", "Model", MODELS, cfg.model)
        self._combo("device", "Processor", DEVICES, cfg.device)
        self._combo("compute_type", "Precision", COMPUTE, cfg.compute_type)
        self._combo("language", "Language", list(LANGUAGE_CHOICES), cfg.language)
        self._check(
            "spoken_punctuation",
            'Say "comma" or "new line" and the mark is written (English, Turkish and Vietnamese)',
            cfg.spoken_punctuation,
        )

        self._section("Memory")
        self._entry("idle_unload_sec", "Idle timeout (s)", cfg.idle_unload_sec, 10)
        self._entry("history_size", "Recent transcripts (0 = off)", cfg.history_size, 10)
        self._check("keep_warm", "Keep the model in memory (no wait, RAM stays used)",
                    cfg.keep_warm)

        self._section("Shortcuts")
        self._keyfield("hotkey", "Talk key", cfg.hotkey)
        self._keyfield("lang_key", "Switch language", cfg.lang_key)
        self._keyfield("repaste_key", "Paste again", cfg.repaste_key)
        self._entry("tap_threshold", "Tap threshold (s)", cfg.tap_threshold, 10)

        self._section("Pasting")
        self._combo("paste_keys", "Paste shortcut", PASTE, cfg.paste_keys)
        self._check("restore_clipboard", "Restore the previous clipboard contents",
                    cfg.restore_clipboard)

        self.body, self.row = self.preferences, 0
        self._section("Appearance")
        self._check("overlay", "Show the overlay while talking", cfg.overlay)
        self._entry("overlay_offset", "Overlay height above the bottom (px)",
                    cfg.overlay_offset, 10)
        self._check("beep", "Sound feedback", cfg.beep)
        self._slider("sound_volume", "Volume", cfg.sound_volume)
        # Read from the registry each time Settings opens. config.json does not store this.
        self._check("start_with_windows", "Start with Windows", starts_with_windows())

        self.body, self.row = self.right, 0
        self._section("Read aloud")
        self._keyfield("tts_key", "Read / pause (Backspace = off)", cfg.tts_key, True)
        self._keyfield("tts_prev_key", "Previous chapter", cfg.tts_prev_key, True)
        self._keyfield("tts_next_key", "Next chapter", cfg.tts_next_key, True)
        engine = self._combo("tts_engine", "Engine", TTS_ENGINES, cfg.tts_engine)
        self._tts_voice = self._combo("tts_voice", "Voice", [], cfg.tts_voice)
        self.vars["tts_kokoro_voice"] = tk.StringVar(value=cfg.tts_kokoro_voice)
        self._tts_note = tk.Label(self.body, bg=T.SHELL, fg=T.INK_DIM, font=T.FONT_UI,
                                  wraplength=self.px(350), justify="left", anchor="w")
        self._tts_note.grid(row=self.row, column=0, columnspan=2, sticky="w", pady=self.px(2))
        self.row += 1
        self._entry("tts_speed", "Speed", cfg.tts_speed, 10)
        engine.bind("<<ComboboxSelected>>", self._tts_engine_changed)
        self._tts_voice.bind("<<ComboboxSelected>>", self._tts_engine_changed)
        self._tts_engine_changed()
        self._entry("tts_source", "File to read", cfg.tts_source)

        self._section("Voice commands")
        self._check("voice", "Listen for spoken commands (the microphone stays open)",
                    cfg.voice)
        self._entry("voice_name", "Wake name", cfg.voice_name, 16)
        self._entry("voice_silence", "Silence that ends dictation (s)", cfg.voice_silence, 10)
        self._entry("voice_target", "Type into session (empty = paste)", cfg.voice_target)
        self._lang = commands.language_of(cfg.voice_model)
        self._defaults = commands.defaults(cfg.voice_name, self._lang)
        table = {a: list(p) for a, p in self._defaults.items()}
        table.update(cfg.voice_phrases or {})
        for action, text in VOICE_ACTIONS:
            self._entry(f"phrase:{action}", text, ", ".join(table.get(action, [])))
        tk.Label(self.body, text="Several phrases: separate them with commas. "
                                 "Change the wake name and the defaults follow.",
                 bg=T.SHELL, fg=T.INK_DIM, font=T.FONT_UI, anchor="w").grid(
            row=self.row, column=0, columnspan=2, sticky="w", pady=(self.px(2), 0))
        self.row += 1

        self.note = tk.Label(self.foot, text="", width=1, bg=T.SHELL, fg=T.AMBER,
                             font=T.FONT_UI, anchor="w")
        self.note.grid(row=0, column=0, sticky="ew", pady=(self.px(6), 0))

        bar = tk.Frame(self.foot, bg=T.SHELL)
        bar.grid(row=0, column=1, sticky="e", pady=(self.px(6), 0))
        self._button(bar, "Close", self.close, T.INK_DIM).pack(side="right", padx=(self.px(8), 0))
        self._button(bar, "Save", self.save, T.AMBER).pack(side="right")

    def _button(self, parent, text: str, command, fg: str) -> tk.Button:
        return tk.Button(
            parent, text=text, command=command, bg=T.WELL, fg=fg,
            activebackground=T.RAIL, activeforeground=T.INK, font=T.FONT_UI_SEMI,
            relief="flat", bd=0, padx=self.px(18), pady=self.px(6), cursor="hand2", **T.FOCUS_RING,
        )

    # -- key capture

    def _capture_start(self, field: KeyField) -> None:
        if self._capturing is not None:
            self.app.cancel_key_capture()
        self._capturing = field
        field.set_capturing(True)
        self.note.configure(text="Press the shortcut - Esc cancels", fg=T.AMBER)
        self.app.begin_key_capture(lambda value: self._captured(field, value))

    def _capture_cancel(self) -> None:
        self.app.cancel_key_capture()

    def _validate_hotkey(self, value: str) -> str | None:
        return check_hotkey(value, paste_keys=self.vars["paste_keys"].get())

    def _captured(self, field: KeyField, value: str | None) -> None:
        """Arrives through the app's UI queue, not from the hook thread."""
        self._capturing = None
        if value == "backspace" and getattr(field, "optional", False):
            field.value = ""
            field.apply(None)
            self.note.configure(text="Cleared - do not forget to Save", fg=T.AMBER)
            return
        if value in (None, "esc"):
            field.apply(None)
            self.note.configure(text="Cancelled", fg=T.INK_DIM)
            return
        problem = self._validate_hotkey(value)
        if problem:
            field.apply(None)
            self.note.configure(text=problem, fg=T.FAIL)
            return
        field.apply(value)
        self.note.configure(text=f"{pretty(value)} selected - do not forget to Save",
                            fg=T.AMBER)

    def _preview_sound(self) -> None:
        self.app.sounds.set_volume(self.vars["sound_volume"].get() / 100)
        self.app.sounds.preview("done")

    def _kokoro_choices(self) -> tuple[list[str], str]:
        return kokoro_voice_choices(
            DATA_DIR / Path(self.cfg.tts_kokoro_model).expanduser(),
            DATA_DIR / Path(self.cfg.tts_kokoro_voices).expanduser(),
        )

    def _tts_engine_changed(self, event=None) -> None:
        engine = self.vars["tts_engine"].get()
        if engine == "kokoro":
            key = "tts_kokoro_voice"
            voices, problem = self._kokoro_choices()
            maximum = KOKORO_SPEED_MAX
        else:
            key = "tts_voice"
            voices, problem = list_voices(), ""
            maximum = TTS_SPEED_MAX
        selected = self.vars[key].get()
        if selected and selected not in voices:
            if engine == "kokoro" and not problem:
                problem = "selected voice not in pack"
            voices.append(selected)
        self._tts_voice.configure(textvariable=self.vars[key], values=voices)
        note = f"Speed {TTS_SPEED_MIN:g}-{maximum:g}x in use."
        if engine == "kokoro":
            note += " Higher saved speeds are capped during reading."
        note += " Engine and Kokoro voice changes need a restart."
        if problem:
            note = f"Kokoro unavailable: {problem}. " + note
        self._tts_note.configure(text=note)

    # -- saving

    def save(self) -> None:
        cfg = self.cfg
        old_model = (cfg.model, cfg.device, cfg.compute_type, cfg.initial_prompt)
        try:
            replacements = self.vocabulary.replacements()
        except ValueError as exc:
            self.tabs.select(self.vocabulary)
            self.note.configure(text=str(exc), fg=T.FAIL)
            return
        old_keys = (cfg.hotkey, cfg.lang_key, cfg.repaste_key,
                    cfg.tts_key, cfg.tts_prev_key, cfg.tts_next_key)

        keys = {name: field.get() for name, field in self.keyfields.items()}
        for name, value in keys.items():
            if not value and self.keyfields[name].optional:
                continue
            problem = self._validate_hotkey(value)
            if problem:
                self.note.configure(text=f"{problem}", fg=T.FAIL)
                return
        clashes = conflicts(replace(cfg, **keys))
        if clashes:
            self.note.configure(text=clashes[0], fg=T.FAIL)
            return

        # Phrases, clashes and numbers are checked before anything is written.
        # A rejected Save used to leave the model and the volume already changed,
        # and the next save from another key then wrote that half-edited config.
        phrases = {}
        for action, _ in VOICE_ACTIONS:
            items = [commands.norm(p) for p in self.vars[f"phrase:{action}"].get().split(",")]
            items = [p for p in items if p]
            # only what differs from the shown defaults is stored, so a new wake
            # name carries over to every phrase that was left alone
            if items == self._defaults[action]:
                continue
            if not items:
                self.note.configure(text=f"Every command needs a phrase ({action})", fg=T.FAIL)
                return
            phrases[action] = items
        voice_name = " ".join(self.vars["voice_name"].get().split())
        shared = commands.clashes(phrases, voice_name, self._lang)
        if shared:
            phrase, first, second = shared[0]
            self.note.configure(
                text=f'"{phrase}" is a phrase for two commands ({first}, {second})',
                fg=T.FAIL)
            return

        # The range check is the one Config.load() uses: what saves here must load.
        numbers = {}
        errors = []
        for key, cast in (("idle_unload_sec", int), ("overlay_offset", int),
                          ("tap_threshold", float), ("tts_speed", float),
                          ("voice_silence", float), ("history_size", int)):
            try:
                numbers[key] = cast(self.vars[key].get().replace(",", "."))
            except ValueError:
                errors.append(key)
        if errors:
            self.note.configure(text="A number is expected: " + ", ".join(errors), fg=T.FAIL)
            return
        for key, value in numbers.items():
            problem = check_number(key, value)
            if problem:
                self.note.configure(text=problem, fg=T.FAIL)
                return

        tts_engine = self.vars["tts_engine"].get()
        kokoro_voice = self.vars["tts_kokoro_voice"].get()
        if tts_engine == "kokoro":
            # Do not block unrelated settings for an existing, unavailable configuration.
            if cfg.tts_engine != tts_engine or cfg.tts_kokoro_voice != kokoro_voice:
                voices, problem = self._kokoro_choices()
                if problem or kokoro_voice not in voices:
                    self.note.configure(
                        text=f"Kokoro unavailable: {problem or 'voice not in pack'}", fg=T.FAIL,
                    )
                    return

        mic = self.vars["input_device"].get()
        cfg.input_device = "" if mic == DEFAULT_MIC else mic
        for key in ("model", "device", "compute_type", "language", "paste_keys"):
            setattr(cfg, key, self.vars[key].get().strip())
        for key, value in keys.items():
            setattr(cfg, key, value)
        cfg.sound_volume = self.vars["sound_volume"].get() / 100
        for key in ("keep_warm", "restore_clipboard", "overlay", "beep", "voice",
                    "spoken_punctuation"):
            setattr(cfg, key, bool(self.vars[key].get()))
        cfg.tts_engine = tts_engine
        if tts_engine == "kokoro":
            if kokoro_voice != cfg.tts_kokoro_voice:
                cfg.tts_kokoro_lang = kokoro_voice_language(kokoro_voice, cfg.tts_kokoro_lang)
            cfg.tts_kokoro_voice = kokoro_voice
        else:
            tts_voice = self.vars["tts_voice"].get()
            if tts_voice:
                cfg.tts_voice = tts_voice
        cfg.tts_source = self.vars["tts_source"].get().strip() or cfg.tts_source
        cfg.voice_target = self.vars["voice_target"].get().strip()
        cfg.voice_name = voice_name
        cfg.voice_phrases = phrases
        for key, value in numbers.items():
            setattr(cfg, key, value)

        cfg.initial_prompt = self.vocabulary.prompt.get("1.0", "end-1c")
        cfg.replacements = replacements
        cfg.save()
        self.app.apply_settings(
            reload_model=(cfg.model, cfg.device, cfg.compute_type, cfg.initial_prompt) != old_model,
            rebind=(cfg.hotkey, cfg.lang_key, cfg.repaste_key,
                    cfg.tts_key, cfg.tts_prev_key, cfg.tts_next_key) != old_keys,
        )
        # After validation. A rejected Save must not add or remove the startup entry.
        try:
            self.app.set_start_with_windows(bool(self.vars["start_with_windows"].get()))
        except OSError as exc:
            # A policy can block the Run key. The registry stays as it was, so the
            # box goes back to what the registry says instead of the failed choice.
            self.vars["start_with_windows"].set(starts_with_windows())
            self.note.configure(
                text=f"Saved, but Start with Windows could not be changed: {exc}",
                fg=T.FAIL,
            )
            return
        message = ("Saved - restart for engine/voice change"
                   if self.app.tts_restart_required() else "Saved")
        self.note.configure(text=message, fg=T.DONE)

    def close(self) -> None:
        if self._capturing is not None:
            self.app.cancel_key_capture()
        self.app.settings_closed()
        self.win.destroy()

    def focus(self) -> None:
        self.win.deiconify()
        self.win.lift()
        self.win.focus_force()
