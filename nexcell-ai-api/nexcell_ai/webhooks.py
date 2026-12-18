"""
Webhooks async para integraciones externas (n8n, etc.).
Fire-and-forget: no bloquean la respuesta al usuario.
"""
import asyncio
import json
import hmac
import hashlib
import logging
import os
import time
from typing import Optional
from dataclasses import dataclass

import httpx

logger = logging.getLogger(__name__)


@dataclass
class N8NConfig:
    """Configuración del webhook n8n por tenant."""
    webhook_url: str
    secret: Optional[str] = None          # Para firma HMAC (opcional)
    timeout_seconds: float = 10.0
    retry_attempts: int = 3
    retry_backoff_base: float = 1.0       # Segundos base para exponential backoff


# Config global simple (en Iteración 2 vendrá de tenants.yaml)
_n8n_config: Optional[N8NConfig] = None

# Referencias a las tareas en curso, para que no se descarten antes de terminar
_tareas: set = set()


def configure_n8n_from_env() -> None:
    """Configura n8n desde el entorno. Sin una URL completa, queda desactivado."""
    global _n8n_config
    url = os.getenv("N8N_WEBHOOK_URL", "").strip()
    if not url or url.endswith("/webhook/"):
        _n8n_config = None
        logger.info("n8n no configurado")
        return
    configure_n8n(N8NConfig(
        webhook_url=url,
        secret=os.getenv("N8N_WEBHOOK_SECRET") or None,
        timeout_seconds=float(os.getenv("N8N_TIMEOUT", "10")),
        retry_attempts=int(os.getenv("N8N_RETRY_ATTEMPTS", "3")),
    ))


def configure_n8n(config: N8NConfig) -> None:
    """Configura el webhook n8n globalmente (llamado al startup)."""
    global _n8n_config
    _n8n_config = config
    logger.info("🔗 n8n webhook configurado")


def _build_signature(payload: bytes, secret: str) -> str:
    """Genera firma HMAC-SHA256 para que n8n valide origen."""
    return hmac.new(secret.encode(), payload, hashlib.sha256).hexdigest()


async def _post_with_retry(
    url: str,
    body: bytes,
    headers: dict,
    timeout: float,
    max_attempts: int,
    backoff_base: float,
) -> None:
    """POST con reintentos y backoff exponencial."""
    async with httpx.AsyncClient(timeout=timeout) as client:
        for attempt in range(1, max_attempts + 1):
            try:
                response = await client.post(url, content=body, headers=headers)
                if response.status_code < 400:
                    logger.info(f"✅ n8n webhook OK (intento {attempt}): {response.status_code}")
                    return
                else:
                    logger.warning(f"⚠️ n8n webhook error {response.status_code} (intento {attempt}): {response.text[:200]}")
            except httpx.TimeoutException:
                logger.warning(f"⏱️ n8n timeout (intento {attempt}/{max_attempts})")
            except httpx.RequestError as e:
                logger.warning(f"🔌 n8n error de conexión (intento {attempt}): {e}")

            if attempt < max_attempts:
                wait = backoff_base * (2 ** (attempt - 1))  # 1s, 2s, 4s...
                logger.info(f"⏳ Reintentando en {wait}s...")
                await asyncio.sleep(wait)

        logger.error(f"❌ n8n webhook falló tras {max_attempts} intentos")


def construir_payload_venta(venta_data: dict, origen: str = "chatbot") -> dict:
    """
    Payload ÚNICO de venta para n8n. Lo usan el chatbot y (con las mismas claves) la app de escritorio.

    Claves (siempre presentes, con null si no hay dato):
        evento, origen, timestamp, venta_id, cliente, dni, total, usuario_id,
        items[{producto_id, nombre, cantidad, precio_unitario, subtotal}]
    "cliente", "dni" y "total" se mantienen para no romper el workflow de n8n existente.
    """
    return {
        "evento": "venta.creada",
        "origen": origen,                      # "chatbot" | "escritorio"
        "timestamp": int(time.time()),         # epoch en segundos
        "venta_id": venta_data.get("venta_id"),
        "cliente": venta_data.get("cliente_nombre"),
        "dni": venta_data.get("cliente_dni"),
        "total": venta_data.get("total"),
        "usuario_id": venta_data.get("usuario_id"),
        "items": [
            {
                "producto_id": i.get("producto_id"),
                "nombre": i.get("nombre"),
                "cantidad": i.get("cantidad"),
                "precio_unitario": i.get("precio_unitario"),
                "subtotal": i.get("subtotal"),
            }
            for i in (venta_data.get("items") or [])
        ],
    }


async def notify_n8n_venta_creada(venta_data: dict) -> None:
    """
    Notifica a n8n que se creó una venta.
    Fire-and-forget: se ejecuta en background task, no bloquea.

    Args:
        venta_data: Dict con venta_id, cliente_dni, cliente_nombre, items, total, usuario_id
    """
    if _n8n_config is None:
        logger.debug("n8n no configurado, saltando webhook")
        return

    payload = construir_payload_venta(venta_data, origen=venta_data.get("origen", "chatbot"))

    headers = {"Content-Type": "application/json"}
    body_bytes = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode()

    if _n8n_config.secret:
        signature = _build_signature(body_bytes, _n8n_config.secret)
        headers["X-N8N-Signature"] = signature
        headers["X-Origen"] = payload["origen"]

    # Disparar en background (no await)
    tarea = asyncio.create_task(
        _post_with_retry(
            url=_n8n_config.webhook_url,
            body=body_bytes,
            headers=headers,
            timeout=_n8n_config.timeout_seconds,
            max_attempts=_n8n_config.retry_attempts,
            backoff_base=_n8n_config.retry_backoff_base,
        )
    )
    _tareas.add(tarea)
    tarea.add_done_callback(_tareas.discard)
    logger.info(f"🔗 n8n webhook disparado para venta #{venta_data.get('venta_id')}")