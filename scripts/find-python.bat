@echo off
rem Sets PY: the Python in this folder, else a virtual environment, else the installed Python 3.11.
set "PY="
if exist "%~dp0..\python\python.exe" set PY="%~dp0..\python\python.exe"
if not defined PY if exist "%~dp0..\.venv\Scripts\python.exe" set PY="%~dp0..\.venv\Scripts\python.exe"
if not defined PY where py >nul 2>nul && py -3.11 -c "" >nul 2>nul && set "PY=py -3.11"
if not defined PY where python >nul 2>nul && set "PY=python"
if not defined PY (
  echo Python was not found. Install Python 3.11, or keep the "python" folder next to this program.
  exit /b 1
)
exit /b 0
