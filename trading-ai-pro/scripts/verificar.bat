@echo off
REM Fase 1: verifica la conexion y la calidad de datos con el terminal MT5 abierto y logueado.
cd /d "%~dp0\.."
call .venv\Scripts\activate
python -m services.mt5_gateway.verify_feed --symbol BTCUSDm --seconds 60
pause
