# AGENTS.md

Instructions for coding agents (Claude Code, Codex, Copilot, Cursor and others) working on this
repository. Humans: see [CONTRIBUTING.md](CONTRIBUTING.md); the rules are the same.

## What this is

Local, offline push-to-talk dictation and read-aloud for Windows: faster-whisper for speech to
text, Piper for text to speech, Vosk for voice commands, a tkinter tray app and overlay.

## Layout

- `src/whisperkey/states.py`, `hotkeys.py`, `sounds.py`, `reading.py`, `commands.py`: pure logic,
  tested without a GUI, microphone or GPU. Keep them that way.
- `src/whisperkey/app.py`, `ui/`: tkinter UI. Only the main thread touches widgets
  (`App.post_ui`).
- `engine.py`, `engine_proc.py`: Whisper model in a child process.
- `listener.py`, `speaker.py`, `audio.py`: microphone, voice commands, read-aloud playback.
- `tests/`: pytest. `tools/`: generators and measurement scripts.

## Checks

```bash
python -m pytest tests -q
ruff check src tests tools
```

CI runs both on Windows, Python 3.10, 3.11, 3.12, 3.13 and 3.14. Only `pytest`, `ruff` and `keyboard` are installed
there, so a test must not import audio, CUDA or tkinter modules.

## Rules

- Do not add audio, GUI or CUDA imports to the pure modules listed above.
- Never touch tkinter from another thread.
- The overlay must never take focus; Esc must never be suppressed globally.
- Numbers about memory and speed come from measurement on a real machine, not from reasoning.
- Comments explain why, not what. English in code, comments, commits and PRs.
- Do not start the app in a terminal you are working in and leave it running: it installs
  global keyboard hooks. If you start it, stop it, and check no `python` process of it is left.

## Pull requests

- One issue per PR; write `Closes #N`.
- Say in one line which parts an AI tool wrote. The author must be able to explain every line.
- Say what you ran: the checks above, and for UI or audio changes, what you tried by hand.
