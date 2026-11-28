"""
Nexcell AI Agent - FastAPI Application v2
Arquitectura modular async con Function Calling, multi-tools, health checks.
"""
import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from nexcell_ai.api.routes import router as api_router
from nexcell_ai.database import DatabaseManager, DBConfig, get_db_manager

# Configurar logging estructurado
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s"
)
logger = logging.getLogger("nexcell_ai")

# Variable global para DB manager
_db_manager: DatabaseManager | None = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Gestión de ciclo de vida: startup y shutdown."""
    global _db_manager

    # --- STARTUP ---
    logger.info("🚀 Iniciando Nexcell AI Agent v2...")

    try:
        # Inicializar pool de BD
        config = DBConfig.from_env()
        _db_manager = DatabaseManager(config)
        await _db_manager.connect()
        logger.info(f"✅ BD conectada: {config.dialect}://{config.host}:{config.port}/{config.database}")

        # Verificar salud inicial
        healthy = await _db_manager.health_check()
        logger.info(f"🏥 Health check BD: {'OK' if healthy else 'FAIL'}")

    except Exception as e:
        logger.error(f"❌ Error en startup: {e}", exc_info=True)
        # No fallar startup para permitir debug via /health

    yield

    # --- SHUTDOWN ---
    logger.info("🛑 Apagando Nexcell AI Agent...")
    if _db_manager:
        await _db_manager.disconnect()
        logger.info("✅ Pool de BD cerrado")


app = FastAPI(
    title="Nexcell AI Agent",
    description="Microservicio de IA para gestión de inventario, ventas y clientes con Function Calling",
    version="2.0.0",
    lifespan=lifespan,
    docs_url="/docs",
    redoc_url="/redoc",
)

# CORS para integración con frontends
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # En producción: lista específica de dominios
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Incluir router API v1
app.include_router(api_router)


# Handler global de excepciones
@app.exception_handler(Exception)
async def global_exception_handler(request, exc):
    logger.error(f"Unhandled error: {exc}", exc_info=True)
    return JSONResponse(
        status_code=500,
        content={"detail": "Error interno del servidor"}
    )


# Endpoint raíz
@app.get("/")
async def root():
    return {
        "name": "Nexcell AI Agent",
        "version": "2.0.0",
        "status": "running",
        "docs": "/docs",
        "health": "/api/v1/health",
        "chat": "POST /api/v1/chat",
    }


# Para compatibilidad: exponer get_db_manager
async def get_db() -> DatabaseManager:
    return await get_db_manager()