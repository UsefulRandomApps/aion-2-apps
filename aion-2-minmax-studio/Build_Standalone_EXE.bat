@echo off
setlocal
cd /d "%~dp0"
title Build Aion 2 Min-Max Studio EXE
echo.
echo  Building a single-file Aion2_MinMax_Studio.exe ...
echo.

set PY=
where py >nul 2>nul && set PY=py -3
if not defined PY (where python >nul 2>nul && set PY=python)
if not defined PY (
  echo  Python 3 was not found. Install it from https://www.python.org/downloads/
  echo  and tick "Add python.exe to PATH", then run this again.
  pause
  exit /b 1
)

%PY% -m pip install --upgrade pyinstaller
if errorlevel 1 (
  echo  Could not install PyInstaller. Check your internet connection.
  pause
  exit /b 1
)

%PY% -m PyInstaller --noconfirm --clean --onefile --noconsole --name Aion2_MinMax_Studio --add-data "ui;ui" --add-data "data;data" aion2_minmax.py
if errorlevel 1 (
  echo  Build failed. See the messages above.
  pause
  exit /b 1
)

if not exist "dist\profiles" mkdir "dist\profiles"
echo.
echo  Done! Your standalone app is:  dist\Aion2_MinMax_Studio.exe
echo  Share that single .exe with friends. It saves profiles in a
echo  "profiles" folder next to the .exe. Python is not required to run it.
echo.
pause
