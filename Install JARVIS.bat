@echo off
title JARVIS setup
cd /d "%~dp0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "setup\bootstrap.ps1" %*
if errorlevel 2 (
  echo.
  echo  JARVIS is installed, but the self-test marked something with FAIL above.
  echo.
  pause
  exit /b 0
)
if errorlevel 1 (
  echo.
  echo  Setup did not finish. The reason is above. You can simply run it again.
  echo.
  pause
  exit /b 1
)
echo.
echo  All done. This window closes by itself.
timeout /t 20 >nul
