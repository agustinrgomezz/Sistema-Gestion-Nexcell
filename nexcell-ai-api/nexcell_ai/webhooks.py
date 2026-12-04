"""
Webhooks async para integraciones externas (n8n, etc.).
Fire-and-forget: no bloquean la respuesta al usuario.
"""
import asyncio
import json
import hmac
import hashlib
import logging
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


def configure_n8n(config: N8NConfig) -> None:
    """Configura el webhook n8n globalmente (llamado al startup)."""
    global _n8n_config
    _n8n_config = config
    logger.info(f"🔗 n8n webhook configurado: {config.webhook_url}")


def _build_signature(payload: bytes, secret: str) -> str:
    """Genera firma HMAC-SHA256 para que n8n valide origen."""
    return hmac.new(secret.encode(), payload, hashlib.sha256).hexdigest()


async def _post_with_retry(
    url: str,
    payload: dict,
    headers: dict,
    timeout: float,
    max_attempts: int,
    backoff_base: float,
) -> None:
    """POST con reintentos y backoff exponencial."""
    async with httpx.AsyncClient(timeout=timeout) as client:
        for attempt in range(1, max_attempts + 1):
            try:
                response = await client.post(url, json=payload, headers=headers)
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

        logger.error(f"❌ n8n webhook falló tras {max_attempts} intentos: {url}")


async def notify_n8n_venta_creada(venta_data: dict) -> None:
    """
    Notifica a n8n que se creó una venta.
    Fire-and-forget: se ejecuta en background task, no bloquea.

    Args:
        venta_data: Dict con venta_id, cliente_dni, cliente_nombre, items, total, usuario_id, tenant_id
    """
    if _n8n_config is None:
        logger.debug("n8n no configurado, saltando webhook")
        return

    # Payload compatible con tu n8n actual (cliente, dni, total)
    # + campos extra para que n8n tenga todo el contexto
    payload = {
        "evento": "venta.creada",
        "timestamp": asyncio.get_event_loop().time(),  # epoch seconds
        "cliente": venta_data.get("cliente_nombre"),
        "dni": venta_data.get("cliente_dni"),
        "total": venta_data.get("total"),
        # Extras útiles para n8n
        "venta_id": venta_data.get("venta_id"),
        "items": venta_data.get("items"),
        "usuario_id": venta_data.get("usuario_id"),
        "tenant_id": venta_data.get("tenant_id"),
    }

    headers = {"Content-Type": "application/json"}
    body_bytes = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode()

    if _n8n_config.secret:
        signature = _build_signature(body_bytes, _n8n_config.secret)
        headers["X-N8N-Signature"] = signature
        headers["X-Tenant-ID"] = str(venta_data.get("tenant_id", ""))

    # Disparar en background (no await)
    asyncio.create_task(
        _post_with_retry(
            url=_n8n_config.webhook_url,
            payload=payload,
            headers=headers,
            timeout=_n8n_config.timeout_seconds,
            max_attempts=_n8n_config.retry_attempts,
            backoff_base=_n8n_config.retry_backoff_base,
        )
    )
    logger.info(f"🔗 n8n webhook disparado para venta #{venta_data.get('venta_id')}")