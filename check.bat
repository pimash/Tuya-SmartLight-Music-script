@echo off
rem LSC DJ Sync - check Python, packages, lamps, audio and the dashboard port before a set
cd /d "%~dp0"
python lsc_dj.py check
echo.
pause
