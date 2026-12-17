@echo off
rem LSC DJ Sync - drag a recording of a set (WAV; mp3/flac with ffmpeg) onto this file
cd /d "%~dp0"
set "PY=python"
python --version >nul 2>nul || set "PY=py -3"
if "%~1"=="" (
  echo Drag a recording of a set onto analyze.bat, or use the Analyze page in the app ^(start.bat^).
  echo.
  pause
  exit /b
)
%PY% lsc_dj.py analyze "%~1"
echo.
pause
