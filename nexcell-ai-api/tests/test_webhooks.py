import asyncio
import hashlib
import hmac

import httpx

from nexcell_ai import webhooks
from nexcell_ai.tools.ventas import crear_venta


async def test_venta_notifica_con_firma_valida(db, monkeypatch):
    recibidos = []

    async def post(self, url, content, headers):
        recibidos.append((content, headers))
        return httpx.Response(200)

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    monkeypatch.setenv("N8N_WEBHOOK_URL", "http://n8n.test/webhook/prueba")
    monkeypatch.setenv("N8N_WEBHOOK_SECRET", "secreto")
    monkeypatch.setattr(webhooks, "_n8n_config", None)
    webhooks.configure_n8n_from_env()

    assert "registrada" in await crear_venta("1", [{"producto_id": 1, "cantidad": 1}])
    await asyncio.gather(*webhooks._tareas)

    cuerpo, headers = recibidos[0]
    assert headers["X-N8N-Signature"] == hmac.new(b"secreto", cuerpo, hashlib.sha256).hexdigest()


def test_url_sin_id_desactiva_n8n(monkeypatch):
    monkeypatch.setenv("N8N_WEBHOOK_URL", "http://n8n:5678/webhook/")
    monkeypatch.setattr(webhooks, "_n8n_config", None)
    webhooks.configure_n8n_from_env()
    assert webhooks._n8n_config is None
