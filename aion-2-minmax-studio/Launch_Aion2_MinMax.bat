@echo off
setlocal
cd /d "%~dp0"
title Aion 2 Min-Max Studio

rem Preferred: the bundled Python runtime (no install needed).
if exist "%~dp0runtime\pythonw.exe" (
  start "" "%~dp0runtime\pythonw.exe" "%~dp0aion2_minmax.py"
  exit /b 0
)
if exist "%~dp0runtime\python.exe" (
  start "" "%~dp0runtime\python.exe" "%~dp0aion2_minmax.py"
  exit /b 0
)

rem Fallback only if the runtime folder was deleted.
where pythonw >nul 2>nul
if not errorlevel 1 (
  start "" pythonw "%~dp0aion2_minmax.py"
  exit /b 0
)
py -3 -c "import sys" >nul 2>nul
if not errorlevel 1 (
  start "" pyw -3 "%~dp0aion2_minmax.py"
  exit /b 0
)

echo.
echo  The bundled runtime folder is missing, and no Python was found on this PC.
echo  Please unzip the whole Aion2_MinMax_Studio folder again, keeping the
echo  "runtime" folder next to Aion2_MinMax_Studio.exe.
echo.
pause
exit /b 1
