@echo off
cd /d "%~dp0"
if exist SuperRAG.exe (start "" SuperRAG.exe) else (start "" desktop\bin\SuperRAG.exe)
