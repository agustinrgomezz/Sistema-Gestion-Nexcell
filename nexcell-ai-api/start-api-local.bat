@echo off
REM ============================================
REM Inicia la API Nexcell en Windows (venv local, con recarga automatica).
REM La configuracion (DB, claves, puerto de MySQL) sale del archivo .env:
REM la API lo lee sola, este script ya no toca ninguna variable.
REM Requiere: MySQL encendido y el archivo .env creado (copiar .env.example).
REM ============================================

if not exist .env (
    echo ERROR: falta el archivo .env. Copia .env.example como .env y completalo.
    exit /b 1
)

if exist .\venv\Scripts\activate.bat (
    call .\venv\Scripts\activate.bat
) else (
    echo AVISO: no se encontro el venv en .\venv ^(py -m venv venv^)
)

echo.
echo Iniciando API en http://localhost:8000  ^(Swagger: /docs^)
echo.

python -m uvicorn nexcell_ai.main:app --host 0.0.0.0 --port 8000 --reload
