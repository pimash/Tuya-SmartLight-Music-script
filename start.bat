@echo off
rem LSC DJ Sync - double-click to open the app: one window with buttons for everything
title LSC DJ Sync (keep this window open while you use it)
cd /d "%~dp0"
set "PY=python"
python --version >nul 2>nul || set "PY=py -3"
%PY% lsc_dj.py app
if errorlevel 1 (
  echo.
  echo LSC DJ Sync could not start. Is Python 3 installed, and did you double-click install.bat once?
  echo.
  pause
)
