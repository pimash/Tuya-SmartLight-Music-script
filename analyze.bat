@echo off
rem LSC DJ Sync - drag a recording of a set (WAV; mp3/flac with ffmpeg) onto this file
cd /d "%~dp0"
if "%~1"=="" (
  echo Drag a recording of a set onto analyze.bat, or run: python lsc_dj.py analyze yourset.wav
  echo.
  pause
  exit /b
)
python lsc_dj.py analyze "%~1"
echo.
pause
