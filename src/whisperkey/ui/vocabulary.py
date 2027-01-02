"""Vocabulary controls for the dictation settings."""

import tkinter as tk
from tkinter import ttk

from . import theme as T

FIELD = dict(bg=T.WELL, fg=T.INK, insertbackground=T.INK, relief="flat",
             highlightthickness=1, highlightbackground=T.RAIL, highlightcolor=T.AMBER,
             font=T.FONT_UI)


class Vocabulary(tk.Frame):
    def __init__(self, parent, cfg):
        self.px = px = T.Pixels(parent)
        super().__init__(parent, bg=T.SHELL, padx=px(8), pady=px(8))
        tk.Label(self, text="Initial prompt", bg=T.SHELL, fg=T.INK,
                 font=T.FONT_UI_SEMI).pack(anchor="w")
        tk.Label(self, text="Give Whisper examples of names or technical terms.",
                 bg=T.SHELL, fg=T.INK_DIM, font=T.FONT_UI).pack(anchor="w")
        self.prompt = tk.Text(self, width=36, height=5, wrap="word", undo=True, **FIELD)
        self.prompt.insert("1.0", cfg.initial_prompt)
        self.prompt.pack(fill="x", pady=(px(6), px(16)))

        tk.Label(self, text="Word replacements", bg=T.SHELL, fg=T.INK,
                 font=T.FONT_UI_SEMI).pack(anchor="w")
        header = tk.Frame(self, bg=T.SHELL)
        header.pack(fill="x", padx=(0, px(50)), pady=(px(6), 0))
        for label in ("Heard", "Written"):
            tk.Label(header, text=label, width=1, anchor="w", bg=T.SHELL,
                     fg=T.INK_DIM, font=T.FONT_UI).pack(side="left", fill="x", expand=True)
        tk.Button(self, text="+ Add replacement", command=self._add, bg=T.WELL, fg=T.AMBER,
                  relief="flat", font=T.FONT_UI_SEMI).pack(side="bottom", anchor="w", pady=px(6))

        self.canvas = tk.Canvas(self, width=1, height=px(160), bg=T.SHELL, highlightthickness=0)
        scroll = ttk.Scrollbar(self, command=self.canvas.yview, style="d.Vertical.TScrollbar")
        scroll.pack(side="right", fill="y")
        self.canvas.configure(yscrollcommand=scroll.set)
        self.canvas.pack(fill="both", expand=True)
        self.body = tk.Frame(self.canvas, bg=T.SHELL)
        window = self.canvas.create_window(0, 0, window=self.body, anchor="nw")
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(window, width=e.width))
        self.body.bind("<Configure>", lambda e: self.canvas.configure(
            scrollregion=self.canvas.bbox("all")))
        self.rows = []
        for heard, written in cfg.replacements.items():
            self._row(heard, written)

    def _row(self, heard, written):
        row = tk.Frame(self.body, bg=T.SHELL)
        row.pack(fill="x", pady=self.px(3))
        fields = []
        for value in (heard, written):
            entry = tk.Entry(row, width=1, **FIELD)
            entry.insert(0, value)
            entry.pack(side="left", fill="x", expand=True, padx=(0, self.px(5)))
            fields.append(entry)
        self.rows.append(fields)

        def remove():
            self.rows.remove(fields)
            row.destroy()

        tk.Button(row, text="×", width=2, command=remove, bg=T.WELL, fg=T.INK,
                  relief="flat", font=T.FONT_UI_SEMI).pack(side="right")

    def _add(self):
        self._row("", "")
        self.update_idletasks()
        self.canvas.yview_moveto(1)
        self.rows[-1][0].focus_set()

    def replacements(self):
        # Matching ignores case and needs whole words, so "Get Hub" repeats
        # "get hub", and a space typed after a word would keep it from matching.
        result, seen = {}, set()
        for index, (heard, written) in enumerate(self.rows, 1):
            key = heard.get().strip()
            if not key or key.lower() in seen:
                self.update_idletasks()
                self.after_idle(self._focus_row, heard)
                reason = "Duplicate Heard value" if key else "Heard cannot be empty"
                raise ValueError(f"Replacement {index}: {reason}")
            seen.add(key.lower())
            result[key] = written.get()
        return result

    def _focus_row(self, heard):
        self.update_idletasks()
        self.canvas.yview_moveto(heard.master.winfo_y() / self.body.winfo_height())
        heard.focus_set()
