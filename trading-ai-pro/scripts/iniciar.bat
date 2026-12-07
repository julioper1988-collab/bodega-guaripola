@echo off
REM Datos reales: abre el gateway MT5 y el dashboard en dos ventanas. MT5 debe estar abierto y logueado.
cd /d "%~dp0\.."
set CORE_DEMO_MODE=false
start "Gateway MT5" cmd /k ".venv\Scripts\activate && python -m uvicorn services.mt5_gateway.api:app --host 127.0.0.1 --port 8001"
timeout /t 5 >nul
start "Dashboard" cmd /k ".venv\Scripts\activate && python -m uvicorn services.core.app:app --host 127.0.0.1 --port 8000"
timeout /t 4 >nul
start "" http://127.0.0.1:8000
