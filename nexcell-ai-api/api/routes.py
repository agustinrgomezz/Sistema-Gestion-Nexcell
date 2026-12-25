"""
Endpoints API REST v1 para Nexcell AI Agent.
"""
import logging
import re
import uuid
from typing import Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from pydantic import BaseModel, Field

from nexcell_ai import historial
from nexcell_ai.agent import AgenteNexcell, get_agente
from nexcell_ai.database import DatabaseManager, get_db_manager
from nexcell_ai.seguridad import tenant_actual
from nexcell_ai.tenants import Tenant

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1", tags=["Nexcell AI Agent"])

# Solo /health queda sin API key (lo usan Docker y los monitores)
CID_VALIDO = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def _validar_cid(conversation_id: str) -> str:
    if not CID_VALIDO.match(conversation_id):
        raise HTTPException(
            status_code=400,
            detail="conversation_id inválido (1 a 64 caracteres: letras, números, _ o -)",
        )
    return conversation_id


async def _validar_usuario(db: DatabaseManager, usuario_id: int) -> int:
    """El usuario que declara el cliente (X-Usuario-ID) tiene que existir y estar activo."""
    if not await historial.usuario_activo(db, usuario_id):
        raise HTTPException(status_code=400, detail="X-Usuario-ID inválido: el usuario no existe o está inactivo")
    return usuario_id


async def _exigir_duenio(db: DatabaseManager, tenant: Tenant, cid: str, usuario_id: int) -> None:
    """Cada usuario solo accede a sus conversaciones. Si es de otro, responde igual que si no existiera."""
    dueno = await historial.duenio(db, tenant.id, cid)
    if dueno is None or dueno != usuario_id:
        raise HTTPException(status_code=404, detail="Conversación no encontrada")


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
    usuario_id: Optional[int] = Header(None, alias="X-Usuario-ID"),
    tenant: Tenant = Depends(tenant_actual),
    agente: AgenteNexcell = Depends(get_agente),
    db: DatabaseManager = Depends(get_db_manager),
):
    """
    Endpoint principal de chat con Function Calling.

    Headers:
    - X-API-Key: Obligatorio.
    - X-Conversation-ID: Opcional. Mantiene contexto entre requests.
      Si no se proporciona, se genera uno nuevo y se devuelve en la respuesta.
    - X-Usuario-ID: Opcional. Si se envía, la conversación queda guardada en la base a nombre de
      ese usuario y se puede listar y retomar. Solo el dueño accede a ella.
    """
    cid = _validar_cid(conversation_id) if conversation_id else uuid.uuid4().hex

    if usuario_id is not None:
        await _validar_usuario(db, usuario_id)
        if conversation_id:
            dueno = await historial.duenio(db, tenant.id, cid)
            if dueno is not None and dueno != usuario_id:
                raise HTTPException(status_code=404, detail="Conversación no encontrada")

    logger.info(f"💬 Chat [{tenant.id}/{cid}]: {len(request.mensaje)} caracteres")

    try:
        if usuario_id is not None:
            respuesta = await agente.procesar_mensaje(request.mensaje, tenant, cid, usuario_id=usuario_id)
        else:
            respuesta = await agente.procesar_mensaje(request.mensaje, tenant, cid)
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
async def health_check_llm(
    response: Response,
    tenant: Tenant = Depends(tenant_actual),
    agente: AgenteNexcell = Depends(get_agente),
):
    """
    Verificación manual del LLM (consume tokens). Requiere API key.
    """
    ok = await agente.health_check_llm()
    if not ok:
        response.status_code = 503
    return LLMHealthResponse(healthy=ok, model=agente.model)


@router.get("/stats", response_model=StatsResponse)
async def get_stats(
    tenant: Tenant = Depends(tenant_actual),
    db: DatabaseManager = Depends(get_db_manager),
):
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


@router.get("/conversations")
async def list_conversations(
    usuario_id: Optional[int] = Header(None, alias="X-Usuario-ID"),
    tenant: Tenant = Depends(tenant_actual),
    db: DatabaseManager = Depends(get_db_manager),
):
    """Conversaciones guardadas del usuario (las más recientes primero). Requiere X-Usuario-ID."""
    if usuario_id is None:
        raise HTTPException(status_code=400, detail="Falta el header X-Usuario-ID")
    await _validar_usuario(db, usuario_id)
    conversaciones = await historial.listar(db, tenant.id, usuario_id)
    return {"conversations": conversaciones, "count": len(conversaciones)}


@router.delete("/conversations/{conversation_id}")
async def delete_conversation(
    conversation_id: str,
    usuario_id: Optional[int] = Header(None, alias="X-Usuario-ID"),
    tenant: Tenant = Depends(tenant_actual),
    agente: AgenteNexcell = Depends(get_agente),
    db: DatabaseManager = Depends(get_db_manager),
):
    """
    Elimina una conversación. Con X-Usuario-ID borra la guardada en la base (solo si es del usuario);
    sin él, limpia la de memoria.
    """
    cid = _validar_cid(conversation_id)
    if usuario_id is not None:
        await _validar_usuario(db, usuario_id)
        await _exigir_duenio(db, tenant, cid, usuario_id)
        await historial.borrar(db, tenant.id, cid)
        agente.limpiar_historial(tenant, cid)
        return {"message": f"Historial de conversación '{conversation_id}' eliminado"}
    if agente.limpiar_historial(tenant, cid):
        return {"message": f"Historial de conversación '{conversation_id}' eliminado"}
    raise HTTPException(status_code=404, detail="Conversación no encontrada")


@router.get("/conversations/{conversation_id}")
async def get_conversation(
    conversation_id: str,
    usuario_id: Optional[int] = Header(None, alias="X-Usuario-ID"),
    tenant: Tenant = Depends(tenant_actual),
    agente: AgenteNexcell = Depends(get_agente),
    db: DatabaseManager = Depends(get_db_manager),
):
    """
    Mensajes de una conversación (sin system prompt). Con X-Usuario-ID lee la guardada en la base
    (solo si es del usuario) y devuelve lo que ve el usuario: sus preguntas y las respuestas.
    """
    cid = _validar_cid(conversation_id)
    if usuario_id is not None:
        await _validar_usuario(db, usuario_id)
        await _exigir_duenio(db, tenant, cid, usuario_id)
        history = await historial.mensajes_visibles(db, tenant.id, cid)
    else:
        history = agente.obtener_historial(tenant, cid)
    return {"conversation_id": conversation_id, "messages": history, "count": len(history)}
