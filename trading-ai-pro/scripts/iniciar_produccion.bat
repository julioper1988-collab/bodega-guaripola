@echo off
REM Producción: gateway + dashboard en segundo plano con reinicio automático. Sin abrir navegador.
REM Lo ejecuta la tarea programada "TradingAIPro-Inicio" (ver scripts\registrar_tareas.ps1).
cd /d "%~dp0\.."
set CORE_ENV=prod
set CORE_DEMO_MODE=false
if not exist logs mkdir logs
start "TAP Gateway" /min cmd /c "scripts\bucle.bat services.mt5_gateway.api:app 8001"
timeout /t 10 >nul
start "TAP Core" /min cmd /c "scripts\bucle.bat services.core.app:app 8000"
