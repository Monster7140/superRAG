@echo off
rem Put this file next to the downloaded SuperRAG-*.zip files and open it.
cd /d "%~dp0"
if not exist SuperRAG-1-app*.zip (echo The SuperRAG-1-app zip files are not in this folder. & pause & exit /b 1)
for %%f in (SuperRAG-*.zip) do (
  echo Unpacking %%f
  "%SystemRoot%\System32\tar.exe" -xf "%%f" || (echo %%f is damaged. Download it again. & pause & exit /b 1)
)
SuperRAG\python\python.exe SuperRAG\scripts\join_parts.py || (pause & exit /b 1)
echo.
echo Done. Open SuperRAG\SuperRAG.exe, or SuperRAG\Start-Web.bat for the web page.
echo You can delete the zip files now.
pause
