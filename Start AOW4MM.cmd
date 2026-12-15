@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
    python -m venv .venv || goto failed
)
if not exist ".venv\Lib\site-packages\PySide6\QtWidgets.pyd" (
    ".venv\Scripts\python.exe" -m pip install --only-binary=:all: -r requirements.txt || goto failed
)
start "" ".venv\Scripts\pythonw.exe" "%~dp0app.py"
exit /b
:failed
echo Could not set up the desktop application.
pause

