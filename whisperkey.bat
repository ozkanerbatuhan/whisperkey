@echo off
setlocal
rem Run with a console - for first setup and debugging
set "PYTHONIOENCODING=utf-8"
set "PYTHONPATH=%~dp0src"
set "RESTORE_DIR="
if [%1]==[] (
    pushd "%~dp0" && set "RESTORE_DIR=1"
)
"%~dp0.venv\Scripts\python.exe" -m whisperkey %*
set "EXIT_CODE=%ERRORLEVEL%"
if defined RESTORE_DIR popd
if [%1]==[] pause
endlocal & exit /b %EXIT_CODE%
