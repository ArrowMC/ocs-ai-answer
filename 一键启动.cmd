@echo off
setlocal
pushd "%~dp0" || exit /b 1
title OCS - DeepSeek Flash
set "EFFORT=medium"
if not "%~1"=="" set "EFFORT=%~1"
set "PYTHON=python.exe"
if exist ".venv\Scripts\python.exe" set "PYTHON=.venv\Scripts\python.exe"
echo OCS Flash - %EFFORT% - Press Ctrl+C to stop.
"%PYTHON%" -X utf8 -B flash_trial.py serve --effort "%EFFORT%"
set "RC=%ERRORLEVEL%"
popd
if not "%RC%"=="0" pause
exit /b %RC%
