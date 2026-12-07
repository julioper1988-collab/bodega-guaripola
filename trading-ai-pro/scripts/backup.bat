@echo off
cd /d "%~dp0\.."
.venv\Scripts\python.exe scripts\backup.py --keep 30 >> logs\backup.log 2>&1
