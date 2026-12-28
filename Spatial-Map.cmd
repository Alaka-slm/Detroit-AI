@echo off
cd /d "%~dp0"
start "" /b ".venv\Scripts\pythonw.exe" -B -X utf8 -m play.spatial_panel %1
