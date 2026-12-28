@echo off
setlocal
cd /d "%~dp0"
chcp 65001 >nul
"%~dp0.venv\Scripts\python.exe" -X utf8 -m controller.pad_service start --locked >nul
"%~dp0.venv\Scripts\python.exe" -X utf8 -m play.walk_test
pause
