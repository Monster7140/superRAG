@echo off
rem Makes a virtual environment from the packages in the wheels folder. No internet needed.
cd /d "%~dp0.."
set "BASE=py -3.11"
%BASE% -c "" >nul 2>nul || set "BASE=python"
%BASE% -m venv .venv
if errorlevel 1 (echo Python 3.11 is needed. & pause & exit /b 1)
.venv\Scripts\python.exe -m pip install --no-index --find-links wheels -r requirements.txt
if errorlevel 1 (pause & exit /b 1)
echo.
echo Done. To use this environment instead of the "python" folder, rename or delete "python".
pause
