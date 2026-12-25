@echo off
rem Adds the model runner, the models and the fine-tuning parts to this folder. Needs internet once.
title SuperRAG downloads
cd /d "%~dp0"
call scripts\find-python.bat
if not defined PY (pause & exit /b 1)
set PYTHONUTF8=1
echo This downloads what is missing in this folder. Files that are already here are kept.
echo.
echo   1  Everything, with fine-tuning (up to 26 GB)
echo   2  Without fine-tuning (up to 10 GB)
echo.
set "WANT=1"
set /p "WANT=Type 1 or 2 and press Enter: "
set "PARTS=runtime models finetune"
if "%WANT:~0,1%"=="2" set "PARTS=runtime models"
%PY% scripts\make_package.py --out . --parts %PARTS%
if errorlevel 1 (echo:& echo Not finished. Open this file again to continue where it stopped. & pause & exit /b 1)
%PY% scripts\make_package.py --out . --check --parts %PARTS%
if errorlevel 1 (echo:& echo Some files are missing. Open this file again. & pause & exit /b 1)
if exist wheels-finetune call scripts\install-finetune.bat quiet
echo.
echo Everything is ready. You can disconnect from the internet and open SuperRAG.exe.
pause
