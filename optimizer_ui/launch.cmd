@echo off
setlocal
cd /d "%~dp0.."
".venv-optimizer-ui\Scripts\python.exe" -m optimizer_ui %*
endlocal
