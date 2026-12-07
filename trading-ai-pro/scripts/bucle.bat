@echo off
REM Reinicia el servicio si se cae (espera 10 s entre intentos). Uso: bucle.bat modulo:app puerto
cd /d "%~dp0\.."
:loop
echo %date% %time% iniciando %1 >> logs\reinicios.log
.venv\Scripts\python.exe -m uvicorn %1 --host 127.0.0.1 --port %2 --no-access-log
echo %date% %time% %1 terminó con código %errorlevel% >> logs\reinicios.log
timeout /t 10 >nul
goto loop
