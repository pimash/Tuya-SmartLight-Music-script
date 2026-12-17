@echo off
rem LSC DJ Sync - tune the timing in the terminal (white flash on the beat; [ ] to adjust, h = half a beat, m = control mode, q = save)
rem The app (start.bat) does the same on its Show page: switch on "Tuning mode".
cd /d "%~dp0"
set "PY=python"
python --version >nul 2>nul || set "PY=py -3"
%PY% lsc_dj.py run --calibrate
echo.
pause
