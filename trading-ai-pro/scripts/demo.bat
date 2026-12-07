@echo off
REM Dashboard con datos FICTICIOS (no necesita MT5). Abrir http://127.0.0.1:8000
cd /d "%~dp0\.."
call .venv\Scripts\activate
set CORE_DEMO_MODE=true
start "" http://127.0.0.1:8000
python -m uvicorn services.core.app:app --host 127.0.0.1 --port 8000
pause
