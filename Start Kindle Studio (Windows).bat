@echo off
title Kindle Studio
cd /d "%~dp0"
set PY=python
%PY% --version >nul 2>&1 || set PY=py
%PY% --version >nul 2>&1 || (
  echo Python is not installed.
  echo Download it from https://www.python.org/downloads/
  echo During setup, tick "Add Python to PATH", then double-click this file again.
  pause
  exit /b
)
echo Getting things ready (only slow the first time)...
%PY% -m pip install --quiet --disable-pip-version-check -r requirements.txt
%PY% -m kindlefix app
pause
