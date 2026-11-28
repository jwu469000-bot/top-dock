@echo off
cd /d "%~dp0" || exit /b 1
if exist ".venv\Scripts\pythonw.exe" (
    start "" ".venv\Scripts\pythonw.exe" "main.py"
) else (
    start "" pythonw.exe "main.py"
)
