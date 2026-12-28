@echo off
setlocal
cd /d "%~dp0"
"%~dp0.venv\Scripts\python.exe" -X utf8 -m controller.pad_service start --locked
exit /b %errorlevel%
