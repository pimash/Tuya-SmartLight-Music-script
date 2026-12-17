@echo off
rem LSC DJ Sync - check Python, packages, lamps, audio and the dashboard port before a set
rem The app (start.bat) does the same on its Check page.
cd /d "%~dp0"
set "PY=python"
python --version >nul 2>nul || set "PY=py -3"
%PY% lsc_dj.py check
echo.
pause
