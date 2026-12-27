from types import SimpleNamespace as NS

import pytest

from nexcell_ai.agent import AgenteNexcell
from nexcell_ai.tenants import Tenant, TenantConfig, hash_api_key

TODAS = ["consultar_stock", "buscar_productos", "obtener_categorias", "buscar_cliente", "crear_cliente",
         "crear_venta", "consultar_historial_cliente", "obtener_estadisticas_ventas"]


def tenant_de_prueba(id="nexcell", tools=None, clave="clave-de-prueba", requests=60):
    config = TenantConfig(id=id, nombre=id, api_key_hash_env="X", tools=TODAS if tools is None else tools,
                          rate_limit={"requests": requests, "window_seconds": 60})
    return Tenant(config=config, api_key_hash=hash_api_key(clave))


T = tenant_de_prueba()


def respuesta(contenido="", tool=None, args="{}"):
    calls = [NS(id="c1", function=NS(name=tool, arguments=args))] if tool else None
    return NS(choices=[NS(message=NS(content=contenido, tool_calls=calls))])


def agente_con(*respuestas):
    cola = list(respuestas)

    async def create(**kwargs):
        siguiente = cola.pop(0)
        if isinstance(siguiente, Exception):
            raise siguiente
        return siguiente

    agente = AgenteNexcell(api_key="test")
    agente.client = NS(chat=NS(completions=NS(create=create)))
    return agente


async def test_varias_rondas_de_tools(db):
    agente = agente_con(
        respuesta(tool="buscar_cliente", args='{"dni": "1"}'),
        respuesta(tool="crear_venta", args='{"cliente_dni": "1", "items": [{"producto_id": 1, "cantidad": 1}]}'),
        respuesta("Listo"),
    )
    assert await agente.procesar_mensaje("vendé un teléfono", T, "c1") == "Listo"
    assert await db.execute_scalar("SELECT COUNT(*) FROM ventas") == 1


async def test_tool_desconocida_recibe_respuesta():
    agente = agente_con(respuesta(tool="no_existe"), respuesta("ok"))
    await agente.procesar_mensaje("hola", T, "c1")
    assert [m["role"] for m in await agente.obtener_historial(T, "c1")] == ["user", "assistant", "tool", "assistant"]


async def test_fallo_del_llm_no_ensucia_historial():
    agente = agente_con(RuntimeError("caído"))
    with pytest.raises(RuntimeError):
        await agente.procesar_mensaje("hola", T, "c1")
    assert await agente.obtener_historial(T, "c1") == []


def test_recorte_empieza_en_usuario():
    agente = AgenteNexcell(api_key="test")
    turno = [{"role": r} for r in ("user", "assistant", "tool", "tool", "assistant")]
    for extra in range(10):
        historial = [{"role": "system"}] + turno * 6 + [{"role": "user"}] * extra
        assert agente._trim_history(historial)[1]["role"] == "user"


async def test_ultima_ronda_no_ofrece_tools(db):
    """Si el modelo insiste con tools, la última vuelta se hace sin tools y con un aviso."""
    llamadas = []
    cola = [respuesta(tool="consultar_stock", args='{"nombre_producto": "Telefono"}') for _ in range(5)]
    cola.append(respuesta("Listo"))

    async def create(**kwargs):
        llamadas.append(kwargs)
        return cola.pop(0)

    agente = AgenteNexcell(api_key="test")
    agente.client = NS(chat=NS(completions=NS(create=create)))
    assert await agente.procesar_mensaje("stock", T, "c1") == "Listo"

    assert len(llamadas) == 6
    assert all("tools" in c for c in llamadas[:5])
    assert "tools" not in llamadas[5] and "tool_choice" not in llamadas[5]
    assert llamadas[5]["messages"][-1]["role"] == "system"
    # El aviso es solo para esa llamada: no queda en el historial guardado
    assert all(m["role"] != "system" for m in await agente.obtener_historial(T, "c1"))
