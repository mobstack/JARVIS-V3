@echo off
title Remove JARVIS
cd /d "%~dp0"
"runtime\python.exe" "setup\install.py" --remove
echo.
pause
