@echo off
setlocal
title Discord Server Cloner
cd /d "%~dp0"

rem UTF-8 so the banner, emojis and box drawing render correctly.
chcp 65001 >nul 2>nul
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"

rem If the virtual environment already exists, Python on PATH is not needed.
if exist ".venv\Scripts\python.exe" goto deps

rem Find a working Python (py launcher first, then python on PATH).
set "PYTHON="
py -3 --version >nul 2>nul
if not errorlevel 1 set "PYTHON=py -3"
if not defined PYTHON (
    python --version >nul 2>nul
    if not errorlevel 1 set "PYTHON=python"
)
if not defined PYTHON (
    echo [ERROR] Python is not installed or not on PATH.
    echo Download it from https://www.python.org/downloads/
    echo.
    pause
    exit /b 1
)

echo Creating the virtual environment for the first time...
%PYTHON% -m venv .venv
if errorlevel 1 (
    echo [ERROR] Could not create the virtual environment.
    pause
    exit /b 1
)

:deps
".venv\Scripts\python.exe" -c "import httpx, rich, aiofiles" >nul 2>nul
if errorlevel 1 (
    echo Installing dependencies...
    ".venv\Scripts\python.exe" -m pip install --upgrade pip
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt
    if errorlevel 1 (
        echo [ERROR] Dependency installation failed.
        pause
        exit /b 1
    )
)

".venv\Scripts\python.exe" main.py
echo.
pause
