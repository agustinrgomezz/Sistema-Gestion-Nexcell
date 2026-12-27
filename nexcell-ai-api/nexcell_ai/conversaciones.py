"""
Persistencia de conversaciones en la base de datos (Iteración 4).

Tablas (se crean solas, con CREATE TABLE IF NOT EXISTS):
  ia_conversaciones  una fila por (tenant_id, conversation_id)
  ia_mensajes        los mensajes de cada conversación, en orden, como JSON

Reglas:
- Una conversación pertenece a UN tenant: todas las consultas filtran por tenant_id.
- El system prompt no se guarda: se arma en cada pedido desde la configuración del tenant.
- Se guarda la transcripción completa; al retomar una conversación solo se cargan
  los últimos mensajes (el agente igual recorta lo que le manda al modelo).

Variables de entorno:
  CONVERSACIONES_EN_BD=true            apaga la persistencia con "false" (vuelve a memoria)
  CONVERSACIONES_DIAS_RETENCION=30     borra conversaciones sin actividad (0 = no borrar nunca)
"""
import json
import logging
import os
import warnings
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from nexcell_ai.database import get_db_manager

logger = logging.getLogger(__name__)

DIAS_RETENCION_POR_DEFECTO = 30

_DDL = {
    "mysql": [
        """
        CREATE TABLE IF NOT EXISTS ia_conversaciones (
            id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,
            tenant_id VARCHAR(64) NOT NULL,
            conversation_id VARCHAR(64) NOT NULL,
            creada_en DATETIME NOT NULL,
            actualizada_en DATETIME NOT NULL,
            UNIQUE KEY uq_ia_conv (tenant_id, conversation_id),
            KEY ix_ia_conv_actividad (tenant_id, actualizada_en)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
        """,
        """
        CREATE TABLE IF NOT EXISTS ia_mensajes (
            id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,
            conversacion_id BIGINT NOT NULL,
            rol VARCHAR(16) NOT NULL,
            contenido MEDIUMTEXT NOT NULL,
            creado_en DATETIME NOT NULL,
            KEY ix_ia_msg_conv (conversacion_id, id),
            CONSTRAINT fk_ia_msg_conv FOREIGN KEY (conversacion_id)
                REFERENCES ia_conversaciones (id) ON DELETE CASCADE
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
        """,
    ],
    "postgresql": [
        """
        CREATE TABLE IF NOT EXISTS ia_conversaciones (
            id BIGSERIAL PRIMARY KEY,
            tenant_id VARCHAR(64) NOT NULL,
            conversation_id VARCHAR(64) NOT NULL,
            creada_en TIMESTAMP NOT NULL,
            actualizada_en TIMESTAMP NOT NULL,
            UNIQUE (tenant_id, conversation_id)
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS ia_mensajes (
            id BIGSERIAL PRIMARY KEY,
            conversacion_id BIGINT NOT NULL REFERENCES ia_conversaciones (id) ON DELETE CASCADE,
            rol VARCHAR(16) NOT NULL,
            contenido TEXT NOT NULL,
            creado_en TIMESTAMP NOT NULL
        )
        """,
        "CREATE INDEX IF NOT EXISTS ix_ia_msg_conv ON ia_mensajes (conversacion_id, id)",
    ],
    "sqlite": [
        """
        CREATE TABLE IF NOT EXISTS ia_conversaciones (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tenant_id TEXT NOT NULL,
            conversation_id TEXT NOT NULL,
            creada_en TEXT NOT NULL,
            actualizada_en TEXT NOT NULL,
            UNIQUE (tenant_id, conversation_id)
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS ia_mensajes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            conversacion_id INTEGER NOT NULL REFERENCES ia_conversaciones (id),
            rol TEXT NOT NULL,
            contenido TEXT NOT NULL,
            creado_en TEXT NOT NULL
        )
        """,
        "CREATE INDEX IF NOT EXISTS ix_ia_msg_conv ON ia_mensajes (conversacion_id, id)",
    ],
}


def _ahora(delta: Optional[timedelta] = None) -> str:
    momento = datetime.now() - (delta or timedelta(0))
    return momento.strftime("%Y-%m-%d %H:%M:%S")


class AlmacenConversaciones:
    """Guarda y recupera conversaciones. Todas las operaciones están acotadas a un tenant."""

    def __init__(self) -> None:
        self._esquema_listo = False

    async def asegurar_esquema(self) -> None:
        """Crea las tablas si no existen. Es idempotente y se reintenta hasta que funcione."""
        if self._esquema_listo:
            return
        db = await get_db_manager()
        sentencias = _DDL.get(db.config.dialect)
        if sentencias is None:
            raise RuntimeError(f"Dialecto sin soporte para conversaciones: {db.config.dialect}")
        with warnings.catch_warnings():
            # MySQL avisa "Table already exists" cuando las tablas ya estaban: es lo esperado
            warnings.simplefilter("ignore")
            for sentencia in sentencias:
                await db.execute_update(sentencia)
        self._esquema_listo = True
        logger.info("🗂️ Tablas de conversaciones listas")

    @staticmethod
    async def _id_conversacion(session, tenant_id: str, conversation_id: str) -> Optional[int]:
        resultado = await session.execute(
            text("SELECT id FROM ia_conversaciones WHERE tenant_id = :t AND conversation_id = :c"),
            {"t": tenant_id, "c": conversation_id},
        )
        return resultado.scalar()

    async def agregar(self, tenant_id: str, conversation_id: str, mensajes: List[Dict[str, Any]]) -> None:
        """Agrega mensajes al final de la conversación (la crea si no existe)."""
        if not mensajes:
            return
        await self.asegurar_esquema()
        db = await get_db_manager()
        ahora = _ahora()
        for intento in range(2):
            try:
                async with db.session() as s:
                    conv = await self._id_conversacion(s, tenant_id, conversation_id)
                    if conv is None:
                        await s.execute(
                            text("INSERT INTO ia_conversaciones (tenant_id, conversation_id, creada_en, actualizada_en) "
                                 "VALUES (:t, :c, :a, :a)"),
                            {"t": tenant_id, "c": conversation_id, "a": ahora},
                        )
                        conv = await self._id_conversacion(s, tenant_id, conversation_id)
                    else:
                        await s.execute(
                            text("UPDATE ia_conversaciones SET actualizada_en = :a WHERE id = :i"),
                            {"a": ahora, "i": conv},
                        )
                    for mensaje in mensajes:
                        await s.execute(
                            text("INSERT INTO ia_mensajes (conversacion_id, rol, contenido, creado_en) "
                                 "VALUES (:i, :r, :x, :a)"),
                            {"i": conv, "r": str(mensaje.get("role", ""))[:16],
                             "x": json.dumps(mensaje, ensure_ascii=False), "a": ahora},
                        )
                return
            except IntegrityError:
                # Otro pedido creó la misma conversación en el mismo instante: se reintenta una vez
                if intento == 1:
                    raise

    async def cargar(self, tenant_id: str, conversation_id: str, limite: int = 60) -> List[Dict[str, Any]]:
        """Devuelve los últimos `limite` mensajes, del más viejo al más nuevo."""
        await self.asegurar_esquema()
        db = await get_db_manager()
        filas = await db.execute(
            "SELECT m.contenido FROM ia_mensajes m "
            "JOIN ia_conversaciones c ON c.id = m.conversacion_id "
            "WHERE c.tenant_id = :t AND c.conversation_id = :c "
            "ORDER BY m.id DESC LIMIT :n",
            {"t": tenant_id, "c": conversation_id, "n": max(1, min(int(limite), 1000))},
        )
        return [json.loads(f["contenido"]) for f in reversed(filas)]

    async def eliminar(self, tenant_id: str, conversation_id: str) -> bool:
        """Borra una conversación y sus mensajes. False si no existía."""
        await self.asegurar_esquema()
        db = await get_db_manager()
        async with db.session() as s:
            conv = await self._id_conversacion(s, tenant_id, conversation_id)
            if conv is None:
                return False
            await s.execute(text("DELETE FROM ia_mensajes WHERE conversacion_id = :i"), {"i": conv})
            await s.execute(text("DELETE FROM ia_conversaciones WHERE id = :i"), {"i": conv})
            return True

    async def listar(self, tenant_id: str, limite: int = 50) -> List[Dict[str, Any]]:
        """Conversaciones del tenant, las más recientes primero."""
        await self.asegurar_esquema()
        db = await get_db_manager()
        filas = await db.execute(
            "SELECT c.conversation_id, c.creada_en, c.actualizada_en, "
            "(SELECT COUNT(*) FROM ia_mensajes m WHERE m.conversacion_id = c.id) AS mensajes "
            "FROM ia_conversaciones c WHERE c.tenant_id = :t "
            "ORDER BY c.actualizada_en DESC, c.id DESC LIMIT :n",
            {"t": tenant_id, "n": max(1, min(int(limite), 200))},
        )
        return [
            {"conversation_id": f["conversation_id"], "creada_en": str(f["creada_en"]),
             "actualizada_en": str(f["actualizada_en"]), "mensajes": int(f["mensajes"])}
            for f in filas
        ]

    async def purgar(self, dias: int) -> int:
        """Borra las conversaciones sin actividad hace más de `dias` días. Devuelve cuántas."""
        if dias <= 0:
            return 0
        await self.asegurar_esquema()
        db = await get_db_manager()
        corte = _ahora(timedelta(days=dias))
        async with db.session() as s:
            total = (await s.execute(
                text("SELECT COUNT(*) FROM ia_conversaciones WHERE actualizada_en < :k"), {"k": corte}
            )).scalar() or 0
            if total:
                await s.execute(
                    text("DELETE FROM ia_mensajes WHERE conversacion_id IN "
                         "(SELECT id FROM ia_conversaciones WHERE actualizada_en < :k)"),
                    {"k": corte},
                )
                await s.execute(text("DELETE FROM ia_conversaciones WHERE actualizada_en < :k"), {"k": corte})
            return int(total)


def dias_de_retencion() -> int:
    try:
        return int(os.getenv("CONVERSACIONES_DIAS_RETENCION", str(DIAS_RETENCION_POR_DEFECTO)))
    except ValueError:
        logger.warning("CONVERSACIONES_DIAS_RETENCION inválido; se usan %s días", DIAS_RETENCION_POR_DEFECTO)
        return DIAS_RETENCION_POR_DEFECTO


_almacen: Optional[AlmacenConversaciones] = None


def get_almacen() -> Optional[AlmacenConversaciones]:
    """Almacén global, o None si la persistencia está apagada (CONVERSACIONES_EN_BD=false)."""
    global _almacen
    if os.getenv("CONVERSACIONES_EN_BD", "true").strip().lower() in ("0", "false", "no"):
        return None
    if _almacen is None:
        _almacen = AlmacenConversaciones()
    return _almacen
