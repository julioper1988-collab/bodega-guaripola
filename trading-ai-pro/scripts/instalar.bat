@echo off
REM Instala dependencias en un entorno virtual (.venv). Recomendado: Python 3.12 de python.org.
cd /d "%~dp0\.."
set PYV=
py -3.12 -c "import sys" >nul 2>&1 && set PYV=-3.12
if not defined PYV py -3 -c "import sys" >nul 2>&1 && set PYV=-3
if not defined PYV (echo No se encontro Python. Instale Python 3.12 desde python.org marcando "Add to PATH". & pause & exit /b 1)
if not exist .venv\Scripts\python.exe py %PYV% -m venv .venv
.venv\Scripts\python -c "import sys; print('Python', sys.version.split()[0])"
.venv\Scripts\python -m pip install --upgrade pip
REM 1) Dependencias del dashboard (necesarias tambien en DEMO)
.venv\Scripts\python -m pip install -r requirements-core.txt || (echo ERROR instalando dependencias del dashboard. & pause & exit /b 1)
REM 2) Paquete oficial de MetaTrader 5 (solo para datos reales)
.venv\Scripts\python -m pip install "MetaTrader5>=5.0.45"
if errorlevel 1 (
  echo.
  echo AVISO: no se pudo instalar MetaTrader5 para esta version de Python.
  echo El modo DEMO funciona igual. Para datos reales instale Python 3.12 de 64 bits,
  echo borre la carpeta .venv y vuelva a ejecutar este instalador.
  echo.
)
.venv\Scripts\python scripts\configurar.py
pause
