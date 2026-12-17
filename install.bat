@echo off
rem LSC DJ Sync - install the Python packages it needs (once, and again after an update)
cd /d "%~dp0"
set "PY=python"
python --version >nul 2>nul || set "PY=py -3"
%PY% --version >nul 2>nul
if errorlevel 1 (
  echo Python 3 was not found.
  echo Install it from https://www.python.org/downloads/ and tick "Add python.exe to PATH",
  echo then double-click install.bat again.
  echo.
  pause
  exit /b 1
)
echo Installing the packages LSC DJ Sync needs (numpy, tinytuya, soundcard, qrcode)...
echo.
%PY% -m pip install -r requirements.txt
if errorlevel 1 (
  echo.
  echo Installing failed. Is this PC online? Try again, or read the README, chapter "Problems".
) else (
  echo.
  echo Done. Double-click start.bat to open LSC DJ Sync.
)
echo.
pause
