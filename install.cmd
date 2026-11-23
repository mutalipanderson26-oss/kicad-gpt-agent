@echo off
setlocal
set "PYTHONUTF8=1"
if not defined CIRCUIT_PYTHON if exist "%USERPROFILE%\anaconda3\envs\circuitron\python.exe" set "CIRCUIT_PYTHON=%USERPROFILE%\anaconda3\envs\circuitron\python.exe"
if defined CIRCUIT_PYTHON (
  "%CIRCUIT_PYTHON%" "%~dp0install.py" %*
) else (
  python "%~dp0install.py" %*
)
if errorlevel 1 (
  pause
  exit /b 1
)
