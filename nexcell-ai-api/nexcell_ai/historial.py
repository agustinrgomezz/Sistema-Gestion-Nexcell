"""
Historial de conversaciones por usuario, guardado en la base de datos.

Tablas (se crean solas al arrancar la API si no existen):
  ia_conversaciones: una fila por conversación (tenant + id), con su dueño (usuario_id)
  ia_mensajes:       los mensajes de cada conversación, tal como los usa el modelo

El guardado es "de mejor esfuerzo": si la base falla, el chat sigue funcionando
(solo se pierde el historial de ese turno) y el error queda en el log.
"""
import json
import logging
from datetime import datetime
from typing import Any, Dict, List, Optional

from sqlalchemy import text

from nexcell_ai.database import DatabaseManager

logger = logging.getLogger(__name__)

MAX_MENSAJES_CONTEXTO = 60   # cuántos mensajes recientes se recuperan para retomar una conversación
MAX_TITULO = 80


def _ahora() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _ddl(dialect: str) -> List[str]:
    if dialect == "sqlite":
        id_col = "id INTEGER PRIMARY KEY AUTOINCREMENT"
        pk_msg = idx_conv = idx_msg = sufijo = ""
        pk_conv = ", PRIMARY KEY (tenant_id, id)"
    else:  # mysql
        id_col = "id BIGINT NOT NULL AUTO_INCREMENT"
        pk_msg = ", PRIMARY KEY (id)"
        pk_conv = ", PRIMARY KEY (tenant_id, id)"
        idx_conv = ", KEY idx_ia_conv_usuario (usuario_id, actualizada)"
        idx_msg = ", KEY idx_ia_msg_conv (tenant_id, conversacion_id, id)"
        sufijo = " ENGINE=InnoDB DEFAULT CHARSET=utf8mb4"
    return [
        f"""CREATE TABLE IF NOT EXISTS ia_conversaciones (
            id VARCHAR(64) NOT NULL,
            tenant_id VARCHAR(64) NOT NULL,
            usuario_id BIGINT NOT NULL,
            titulo VARCHAR({MAX_TITULO}) NULL,
            creada DATETIME NOT NULL,
            actualizada DATETIME NOT NULL{pk_conv}{idx_conv}
        ){sufijo}""",
        f"""CREATE TABLE IF NOT EXISTS ia_mensajes (
            {id_col},
            tenant_id VARCHAR(64) NOT NULL,
            conversacion_id VARCHAR(64) NOT NULL,
            rol VARCHAR(16) NOT NULL,
            contenido MEDIUMTEXT NOT NULL,
            creado DATETIME NOT NULL{pk_msg}{idx_msg}
        ){sufijo}""",
    ]


async def asegurar_tablas(db: DatabaseManager) -> None:
    for sentencia in _ddl(db.config.dialect):
        await db.execute_update(sentencia)


async def usuario_activo(db: DatabaseManager, usuario_id: int) -> bool:
    fila = await db.execute_one("SELECT id FROM usuarios WHERE id = :id AND estado = 1", {"id": usuario_id})
    return fila is not None


async def duenio(db: DatabaseManager, tenant_id: str, cid: str) -> Optional[int]:
    """usuario_id dueño de la conversación, o None si la conversación no existe."""
    fila = await db.execute_one(
        "SELECT usuario_id FROM ia_conversaciones WHERE tenant_id = :t AND id = :c",
        {"t": tenant_id, "c": cid},
    )
    return int(fila["usuario_id"]) if fila else None


async def cargar_mensajes(db: DatabaseManager, tenant_id: str, cid: str) -> List[Dict[str, Any]]:
    """Mensajes recientes de la conversación, listos para retomarla (empiezan siempre en un 'user')."""
    try:
        filas = await db.execute(
            "SELECT contenido FROM ia_mensajes WHERE tenant_id = :t AND conversacion_id = :c "
            "ORDER BY id DESC LIMIT :n",
            {"t": tenant_id, "c": cid, "n": MAX_MENSAJES_CONTEXTO},
        )
        mensajes = [json.loads(f["contenido"]) for f in reversed(filas)]
    except Exception:
        logger.exception("No se pudo cargar el historial de %s/%s", tenant_id, cid)
        return []
    while mensajes and mensajes[0].get("role") != "user":
        mensajes.pop(0)
    return mensajes


async def guardar_turno(
    db: DatabaseManager, tenant_id: str, cid: str, usuario_id: int, mensajes: List[Dict[str, Any]]
) -> None:
    """Guarda los mensajes nuevos de un turno. Nunca lanza: el chat no debe romperse por el historial."""
    if not mensajes:
        return
    try:
        ahora = _ahora()
        existe = await duenio(db, tenant_id, cid)
        async with db.session() as sesion:
            if existe is None:
                primero = next((m.get("content") or "" for m in mensajes if m.get("role") == "user"), "")
                titulo = " ".join(primero.split())[:MAX_TITULO] or "Conversación"
                await sesion.execute(
                    text("INSERT INTO ia_conversaciones (id, tenant_id, usuario_id, titulo, creada, actualizada) "
                         "VALUES (:c, :t, :u, :ti, :ahora, :ahora)"),
                    {"c": cid, "t": tenant_id, "u": usuario_id, "ti": titulo, "ahora": ahora},
                )
            else:
                await sesion.execute(
                    text("UPDATE ia_conversaciones SET actualizada = :ahora WHERE tenant_id = :t AND id = :c"),
                    {"ahora": ahora, "t": tenant_id, "c": cid},
                )
            for m in mensajes:
                await sesion.execute(
                    text("INSERT INTO ia_mensajes (tenant_id, conversacion_id, rol, contenido, creado) "
                         "VALUES (:t, :c, :r, :ct, :ahora)"),
                    {"t": tenant_id, "c": cid, "r": m.get("role", ""),
                     "ct": json.dumps(m, ensure_ascii=False), "ahora": ahora},
                )
    except Exception:
        logger.exception("No se pudo guardar el historial de %s/%s", tenant_id, cid)


async def listar(db: DatabaseManager, tenant_id: str, usuario_id: int, limite: int = 30) -> List[Dict[str, Any]]:
    filas = await db.execute(
        "SELECT id, titulo, actualizada FROM ia_conversaciones "
        "WHERE tenant_id = :t AND usuario_id = :u ORDER BY actualizada DESC, id DESC LIMIT :n",
        {"t": tenant_id, "u": usuario_id, "n": limite},
    )
    return [{"conversation_id": f["id"], "titulo": f["titulo"], "actualizada": str(f["actualizada"])} for f in filas]


async def mensajes_visibles(db: DatabaseManager, tenant_id: str, cid: str) -> List[Dict[str, str]]:
    """Lo que ve el usuario: sus preguntas y las respuestas del asistente (sin tools ni system)."""
    filas = await db.execute(
        "SELECT contenido FROM ia_mensajes WHERE tenant_id = :t AND conversacion_id = :c ORDER BY id",
        {"t": tenant_id, "c": cid},
    )
    visibles = []
    for f in filas:
        m = json.loads(f["contenido"])
        if m.get("role") in ("user", "assistant") and (m.get("content") or "").strip() and not m.get("tool_calls"):
            visibles.append({"role": m["role"], "content": m["content"]})
    return visibles


async def borrar(db: DatabaseManager, tenant_id: str, cid: str) -> bool:
    await db.execute_update(
        "DELETE FROM ia_mensajes WHERE tenant_id = :t AND conversacion_id = :c", {"t": tenant_id, "c": cid}
    )
    return await db.execute_update(
        "DELETE FROM ia_conversaciones WHERE tenant_id = :t AND id = :c", {"t": tenant_id, "c": cid}
    ) > 0
