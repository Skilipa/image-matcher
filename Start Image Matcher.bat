@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
    echo The Python environment is missing. See Setup in README.md.
    pause
    exit /b 1
)
start "" ".venv\Scripts\pythonw.exe" "gui.py"
