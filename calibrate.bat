@echo off
rem LSC DJ Sync - timing afstellen (flits op de beat; [ ] om af te stellen, q = opslaan)
cd /d "%~dp0"
python lsc_dj.py run --kalibreer
echo.
pause
