@echo off
setlocal
cd /d "%~dp0"
".venv\Scripts\python.exe" -X utf8 -m play.obs_manual
if errorlevel 1 pause
