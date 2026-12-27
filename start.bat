@echo off
rem LSC DJ Sync - double-click to open the app. The first time it installs the Python packages it needs.
title LSC DJ Sync (keep this window open while you use it)
cd /d "%~dp0"
set "PY=python"
python --version >nul 2>nul || set "PY=py -3"
%PY% --version >nul 2>nul
if errorlevel 1 (
  echo LSC DJ Sync needs Python 3, and it was not found on this PC.
  echo.
  echo Install it from https://www.python.org/downloads/ and tick "Add python.exe to PATH"
  echo in the first screen of the installer. Then double-click start.bat again.
  echo.
  echo Press a key to open the download page.
  pause >nul
  start "" https://www.python.org/downloads/
  exit /b 1
)
%PY% lsc_dj.py app %*
if errorlevel 1 (
  echo.
  echo LSC DJ Sync stopped with an error. The message above says why.
  echo.
  pause
)
