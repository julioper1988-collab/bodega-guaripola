@echo off
REM Instala dependencias en un entorno virtual (.venv). Requiere Python 3.10-3.12 de python.org.
cd /d "%~dp0\.."
py -3 -m venv .venv || (echo No se encontro Python. Instalelo desde python.org marcando "Add to PATH". & pause & exit /b 1)
call .venv\Scripts\activate
python -m pip install --upgrade pip
pip install -r requirements-gateway.txt
python scripts\configurar.py
pause
