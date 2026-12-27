"""
Nexcell AI Agent - FastAPI Application v2
Arquitectura modular async con Function Calling, multi-tools, health checks.
"""
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from nexcell_ai.api.routes import router as api_router
from nexcell_ai.conversaciones import dias_de_retencion, get_almacen
from nexcell_ai.database import get_db_manager
from nexcell_ai.tenants import get_registro
from nexcell_ai.webhooks import configure_n8n_from_env

# Configurar logging estructurado
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s"
)
logger = logging.getLogger("nexcell_ai")

# .env de la carpeta nexcell-ai-api (no depende del directorio desde donde se arranque)
RUTA_ENV = Path(__file__).resolve().parent.parent / ".env"


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Gestión de ciclo de vida: startup y shutdown."""
    # La API lee su propio .env (python-dotenv ignora los comentarios al final de línea).
    # No pisa variables ya definidas: en Docker mandan las del contenedor.
    load_dotenv(RUTA_ENV)
    logger.info("🚀 Iniciando Nexcell AI Agent v2...")
    db = None

    # Sin tenants válidos no se puede autenticar a nadie: se corta el arranque.
    try:
        registro = get_registro()
        logger.info(f"🏢 Tenants cargados: {len(registro)}")
    except ValueError as e:
        logger.error(f"❌ Configuración de tenants inválida: {e}")
        raise

    try:
        configure_n8n_from_env()
    except ValueError:
        logger.error("Configuración de n8n inválida", exc_info=True)

    try:
        # Mismo manager que usan las tools: un solo pool de conexiones
        db = await get_db_manager()
        healthy = await db.health_check()
        logger.info(f"🏥 Health check BD: {'OK' if healthy else 'FAIL'}")
        almacen = get_almacen()
        if healthy and almacen is not None:
            try:
                await almacen.asegurar_esquema()
                borradas = await almacen.purgar(dias_de_retencion())
                if borradas:
                    logger.info(f"🧹 Conversaciones viejas borradas: {borradas}")
            except Exception:
                # Sin esto la API igual funciona (las conversaciones quedan en memoria)
                logger.exception("No se pudo preparar el almacén de conversaciones")
    except Exception as e:
        logger.error(f"❌ Error en startup: {e}", exc_info=True)
        # No fallar startup para permitir debug via /health

    yield

    logger.info("🛑 Apagando Nexcell AI Agent...")
    if db:
        await db.disconnect()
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
