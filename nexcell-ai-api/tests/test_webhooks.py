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


CLAVES_PAYLOAD_VENTA = {
    "evento", "origen", "timestamp", "venta_id", "cliente", "dni", "total", "usuario_id", "items",
}
CLAVES_ITEM = {"producto_id", "nombre", "cantidad", "precio_unitario", "subtotal"}


async def test_payload_de_venta_tiene_el_formato_unico(db, monkeypatch):
    import json
    recibidos = []

    async def post(self, url, content, headers):
        recibidos.append(json.loads(content))
        return httpx.Response(200)

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    monkeypatch.setenv("N8N_WEBHOOK_URL", "http://n8n.test/webhook/prueba")
    monkeypatch.setattr(webhooks, "_n8n_config", None)
    webhooks.configure_n8n_from_env()

    await crear_venta("1", [{"producto_id": 1, "cantidad": 1}])
    await asyncio.gather(*webhooks._tareas)

    payload = recibidos[0]
    assert set(payload) == CLAVES_PAYLOAD_VENTA
    assert payload["evento"] == "venta.creada" and payload["origen"] == "chatbot"
    assert payload["items"] and set(payload["items"][0]) == CLAVES_ITEM


def test_construir_payload_completa_con_null_lo_que_falta():
    payload = webhooks.construir_payload_venta({"cliente_dni": "1", "total": 5.0}, origen="escritorio")
    assert set(payload) == CLAVES_PAYLOAD_VENTA
    assert payload["origen"] == "escritorio" and payload["venta_id"] is None and payload["items"] == []
