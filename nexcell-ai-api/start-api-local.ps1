#!/usr/bin/env pwsh
<#
.SYNOPSIS
    Inicia la API Nexcell localmente (venv) con variables de entorno configuradas.
    Requiere: Docker corriendo con docker-compose.simple.yml (MySQL + n8n)
#>

# Cargar .env
if (Test-Path ".env") {
    Get-Content .env | ForEach-Object {
        if ($_ -match '^([^#=]+)=(.*)$') {
            $name = $matches[1].Trim()
            $value = $matches[2].Trim()
            if ($name -and $value) {
                Set-Item -Path "Env:$name" -Value $value -Force
            }
        }
    }
    Write-Host "✅ Variables de entorno cargadas desde .env" -ForegroundColor Green
}

# Overrides para desarrollo local
$env:DB_HOST = "localhost"
$env:DB_PORT = "3307"          # Puerto host del contenedor MySQL
$env:DB_NAME = "nexcell_db"
$env:DB_USER = "root"
$env:ENVIRONMENT = "development"
$env:LOG_LEVEL = "DEBUG"

Write-Host "🔧 Configuración local:" -ForegroundColor Cyan
Write-Host "  DB: $env:DB_HOST:$env:DB_PORT/$env:DB_NAME"
Write-Host "  n8n: $env:N8N_WEBHOOK_URL"
Write-Host ""

# Activar venv y correr
if (Test-Path ".\venv\Scripts\Activate.ps1") {
    Write-Host "🐍 Activando venv..." -ForegroundColor Yellow
    & ".\venv\Scripts\Activate.ps1"
}

Write-Host "🚀 Iniciando API en http://localhost:8000 (hot-reload activado)" -ForegroundColor Green
Write-Host "📚 Swagger: http://localhost:8000/docs" -ForegroundColor Cyan
Write-Host ""

python -m uvicorn nexcell_ai.main:app --host 0.0.0.0 --port 8000 --reload