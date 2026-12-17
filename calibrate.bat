@echo off
rem LSC DJ Sync - tune the timing (white flash on the beat; [ ] to adjust, m = control mode, q = save)
cd /d "%~dp0"
python lsc_dj.py run --calibrate
echo.
pause
