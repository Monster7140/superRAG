@echo off
rem Adds the fine-tuning packages to the Python that SuperRAG uses. No internet needed.
cd /d "%~dp0.."
call scripts\find-python.bat
if not defined PY (pause & exit /b 1)
if not exist wheels-finetune (echo The folder wheels-finetune is missing. & pause & exit /b 1)
echo Installing. This takes a few minutes and about 5 GB of disk space.
%PY% -m pip install --no-index --find-links wheels-finetune --find-links wheels -r scripts\requirements-finetune-offline.txt
if errorlevel 1 (pause & exit /b 1)
%PY% -c "import torch; print('Graphics card:', torch.cuda.get_device_name(0) if torch.cuda.is_available() else 'not found, training would run on the processor')"
echo Done. Restart SuperRAG and open the Fine-tune page.
if not "%1"=="quiet" pause
