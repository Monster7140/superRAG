@echo off
rem Adds the model runner, the models and the fine-tuning parts to this folder. Needs internet once.
title SuperRAG downloads
cd /d "%~dp0"
call scripts\find-python.bat || (pause & exit /b 1)
set PYTHONUTF8=1
echo SuperRAG needs these parts once. Afterwards it works without internet.
echo.
echo   1  Everything, with fine-tuning (about 26 GB)
echo   2  Without fine-tuning (about 10 GB)
echo.
choice /c 12 /n /m "Press 1 or 2: "
set "PARTS=runtime models finetune"
if errorlevel 2 set "PARTS=runtime models"
%PY% scripts\make_package.py --out . --parts %PARTS% || (echo. & echo Not finished. Open this file again to continue where it stopped. & pause & exit /b 1)
%PY% scripts\make_package.py --out . --check --parts %PARTS% || (echo. & echo Some files are missing. Open this file again. & pause & exit /b 1)
if exist wheels-finetune call scripts\install-finetune.bat quiet
echo.
echo Everything is ready. You can disconnect from the internet and open SuperRAG.exe.
pause
