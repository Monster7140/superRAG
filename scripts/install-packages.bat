@echo off
rem Installs the packages into the Python 3.11 of this computer, without a virtual environment. No internet needed.
cd /d "%~dp0.."
set "BASE=py -3.11"
%BASE% -c "" >nul 2>nul || set "BASE=python"
%BASE% -c "import sys; sys.exit(sys.version_info[:2] != (3, 11) or sys.maxsize < 2**32)"
if errorlevel 1 (echo These packages need the 64-bit version of Python 3.11. & pause & exit /b 1)
%BASE% -m pip install --no-index --find-links wheels -r requirements.txt
if errorlevel 1 (pause & exit /b 1)
echo.
echo Done. To use your own Python instead of the "python" folder, rename or delete "python".
pause
