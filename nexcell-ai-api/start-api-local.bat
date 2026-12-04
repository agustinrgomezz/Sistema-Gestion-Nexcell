@echo off
REM ============================================
REM Inicia API Nexcell localmente (venv) - Windows Batch
REM Requiere: Docker corriendo con docker-compose.simple.yml
REM ============================================

echo 🔧 Cargando variables de entorno...

REM Cargar .env si existe
if exist .env (
    for /f "tokens=1,* delims==" %%A in ('type .env ^| findstr /R /V "^#" ^| findstr "="') do (
        set "%%A=%%B"
    )
    echo ✅ Variables cargadas desde .env
)

REM Overrides para desarrollo local
set DB_HOST=localhost
set DB_PORT=3307
set DB_NAME=nexcell_db
set DB_USER=root
set ENVIRONMENT=development
set LOG_LEVEL=DEBUG

echo.
echo 🔧 Configuración local:
echo   DB: %DB_HOST%:%DB_PORT%/%DB_NAME%
echo   n8n: %N8N_WEBHOOK_URL%
echo.

REM Activar venv
if exist .\venv\Scripts\activate.bat (
    echo 🐍 Activando venv...
    call .\venv\Scripts\activate.bat
) else (
    echo ⚠️ Venv no encontrado en .\venv
)

echo.
echo 🚀 Iniciando API en http://localhost:8000 (hot-reload activado)
echo 📚 Swagger: http://localhost:8000/docs
echo.

python -m uvicorn nexcell_ai.main:app --host 0.0.0.0 --port 8000 --reload