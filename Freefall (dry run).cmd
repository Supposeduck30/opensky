@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (echo Run Setup.cmd first. Both belong in the top folder of Freefall. & pause & exit /b 1)
start "Freefall" /min cmd /c "".venv\Scripts\python.exe" -m freefall.cli panel --dry-run || pause"
