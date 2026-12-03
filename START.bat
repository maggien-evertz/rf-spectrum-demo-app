@echo off
rem Launcher: runs app\server.py (Flask UI; it starts the spectrum monitor) with the bundled python folder. Close this window to stop.
title RF Spectrum Monitor
cd /d "%~dp0"

if not exist "%~dp0python\python.exe" (
    echo The python folder is missing. Copy the whole RF Spectrum Monitor folder, not just this file.
    pause
    exit /b 1
)

"%~dp0python\python.exe" "%~dp0app\server.py" %*

if errorlevel 1 (
    echo.
    echo The RF Spectrum Monitor stopped with an error ^(see above^).
    echo If it says the port is in use, another copy is probably already running.
    pause
)
