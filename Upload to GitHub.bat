@echo off
title Upload JARVIS to GitHub
cd /d "%~dp0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "setup\upload.ps1"
echo.
pause
