@echo off
setlocal
cd /d "%~dp0"

echo === Building MyWhoosh2Garmin.exe ===
if not exist ".venv\Scripts\python.exe" (
    echo Creating .venv first...
    python -m venv .venv
)

".venv\Scripts\python.exe" -m pip install --upgrade pip
".venv\Scripts\pip.exe" install -e ".[build]"
if errorlevel 1 (
    echo [ERROR] Failed to install build dependencies.
    pause
    exit /b 1
)

".venv\Scripts\pyinstaller.exe" mw2gc.spec --noconfirm --clean
if errorlevel 1 (
    echo [ERROR] PyInstaller build failed.
    pause
    exit /b 1
)

echo.
echo Build succeeded! Executable located at: dist\MyWhoosh2Garmin.exe
pause
