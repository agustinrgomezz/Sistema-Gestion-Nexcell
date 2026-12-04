"""
Endpoints API REST v1 para Nexcell AI Agent.
"""
import logging
from typing import Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from pydantic import BaseModel, Field

from nexcell_ai.agent import AgenteNexcell, get_agente
from nexcell_ai.database import DatabaseManager, get_db_manager

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1", tags=["Nexcell AI Agent"])


# --- Modelos Pydantic v2 ---

class ChatRequest(BaseModel):
    mensaje: str = Field(..., min_length=1, max_length=2000, description="Mensaje del usuario")

class ChatResponse(BaseModel):
    respuesta: str
    conversation_id: str

class HealthResponse(BaseModel):
    healthy: bool
    database: bool

class LLMHealthResponse(BaseModel):
    healthy: bool
    model: str

class StatsResponse(BaseModel):
    total_productos: int
    productos_con_stock: int
    categorias: int
    total_clientes: int
    total_ventas: int
    ventas_ultimos_30_dias: int


# --- Endpoints ---

@router.post("/chat", response_model=ChatResponse)
async def chat(
    request: ChatRequest,
    conversation_id: Optional[str] = Header(None, alias="X-Conversation-ID"),
    agente: AgenteNexcell = Depends(get_agente)
):
    """
    Endpoint principal de chat con Function Calling.

    Headers:
    - X-Conversation-ID: Opcional. Mantiene contexto entre requests.
      Si no se proporciona, se genera uno basado en IP/cliente.
    """
    # Generar conversation_id si no viene
    cid = conversation_id or "default"

    logger.info(f"💬 Chat [{cid}]: {request.mensaje[:100]}...")

    try:
        respuesta = await agente.procesar_mensaje(request.mensaje, cid)
        return ChatResponse(respuesta=respuesta, conversation_id=cid)

    except Exception as e:
        logger.error(f"Error en /chat: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Error interno del servidor de IA")


@router.get("/health", response_model=HealthResponse)
async def health_check(response: Response, db: DatabaseManager = Depends(get_db_manager)):
    """
    Health check liviano (solo Base de Datos). Es el que usa Docker.
    """
    ok = await db.health_check()
    if not ok:
        response.status_code = 503
    return HealthResponse(healthy=ok, database=ok)


@router.get("/health/llm", response_model=LLMHealthResponse)
async def health_check_llm(response: Response, agente: AgenteNexcell = Depends(get_agente)):
    """
    Verificación manual del LLM (consume tokens).
    """
    ok = await agente.health_check_llm()
    if not ok:
        response.status_code = 503
    return LLMHealthResponse(healthy=ok, model=agente.model)


@router.get("/stats", response_model=StatsResponse)
async def get_stats(db: DatabaseManager = Depends(get_db_manager)):
    """
    Estadísticas rápidas del catálogo y negocio.
    """
    try:
        total_productos = await db.execute_scalar("SELECT COUNT(*) FROM productos WHERE estado = 1") or 0
        productos_con_stock = await db.execute_scalar("SELECT COUNT(*) FROM productos WHERE estado = 1 AND stock > 0") or 0
        categorias = await db.execute_scalar("SELECT COUNT(DISTINCT categoria) FROM productos WHERE estado = 1 AND categoria IS NOT NULL") or 0
        total_clientes = await db.execute_scalar("SELECT COUNT(*) FROM clientes WHERE activo = 1") or 0
        total_ventas = await db.execute_scalar("SELECT COUNT(*) FROM ventas") or 0
        ventas_30d = await db.execute_scalar("SELECT COUNT(*) FROM ventas WHERE fecha >= DATE_SUB(NOW(), INTERVAL 30 DAY)") or 0

        return StatsResponse(
            total_productos=total_productos,
            productos_con_stock=productos_con_stock,
            categorias=categorias,
            total_clientes=total_clientes,
            total_ventas=total_ventas,
            ventas_ultimos_30_dias=ventas_30d,
        )
    except Exception as e:
        logger.error(f"Error en /stats: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Error obteniendo estadísticas")


@router.delete("/conversations/{conversation_id}")
async def delete_conversation(
    conversation_id: str,
    agente: AgenteNexcell = Depends(get_agente)
):
    """
    Limpia el historial de una conversación específica.
    """
    deleted = agente.limpiar_historial(conversation_id)
    if deleted:
        return {"message": f"Historial de conversación '{conversation_id}' eliminado"}
    else:
        raise HTTPException(status_code=404, detail="Conversación no encontrada")


@router.get("/conversations/{conversation_id}")
async def get_conversation(
    conversation_id: str,
    agente: AgenteNexcell = Depends(get_agente)
):
    """
    Obtiene el historial de una conversación (sin system prompt).
    """
    history = agente.obtener_historial(conversation_id)
    return {"conversation_id": conversation_id, "messages": history, "count": len(history)}