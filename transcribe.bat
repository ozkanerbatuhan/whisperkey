@echo off
rem Transcribe audio files without the GUI: one JSON line per file.
rem   transcribe.bat [--raw] [--language xx] a.wav b.wav ...
set PYTHONIOENCODING=utf-8
set PYTHONPATH=%~dp0src
"%~dp0.venv\Scripts\python.exe" -m whisperkey --transcribe %*
