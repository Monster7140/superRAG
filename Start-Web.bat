@echo off
title SuperRAG
cd /d "%~dp0"
call scripts\find-python.bat
if not defined PY (pause & exit /b 1)
set PYTHONUTF8=1
%PY% -m superrag %*
if errorlevel 1 pause
