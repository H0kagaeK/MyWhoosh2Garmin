@echo off
setlocal
cd /d "%~dp0"

echo === MyWhoosh2Garmin Setup ===
python --version >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Python 3.12+ was not found on PATH.
    echo Please install Python 3.12 or newer from https://www.python.org/downloads/
    pause
    exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
    echo Creating virtual environment in .venv...
    python -m venv .venv
    if errorlevel 1 (
        echo [ERROR] Failed to create virtual environment.
        pause
        exit /b 1
    )
)

echo Upgrading pip and installing dependencies...
".venv\Scripts\python.exe" -m pip install --upgrade pip
".venv\Scripts\pip.exe" install -e .
if errorlevel 1 (
    echo [ERROR] Dependency installation failed.
    pause
    exit /b 1
)

echo.
echo Setup complete! Double-click Launch_MyWhoosh2Garmin.bat to open the app.
pause
