@echo off
cd /d "%~dp0"
if exist ".venv\Scripts\pythonw.exe" (
    start "" ".venv\Scripts\pythonw.exe" -m mw2gc.gui
    exit /b 0
)

echo [MyWhoosh2Garmin] Virtual environment (.venv) not found.
echo Please run setup_windows.bat first (or download MyWhoosh2Garmin.exe from GitHub Releases).
pause
exit /b 1
