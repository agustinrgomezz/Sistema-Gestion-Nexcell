from types import SimpleNamespace as NS

import pytest

from nexcell_ai.agent import AgenteNexcell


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
    assert await agente.procesar_mensaje("vendé un teléfono") == "Listo"
    assert await db.execute_scalar("SELECT COUNT(*) FROM ventas") == 1


async def test_tool_desconocida_recibe_respuesta():
    agente = agente_con(respuesta(tool="no_existe"), respuesta("ok"))
    await agente.procesar_mensaje("hola")
    assert [m["role"] for m in agente.obtener_historial("default")] == ["user", "assistant", "tool", "assistant"]


async def test_fallo_del_llm_no_ensucia_historial():
    agente = agente_con(RuntimeError("caído"))
    with pytest.raises(RuntimeError):
        await agente.procesar_mensaje("hola")
    assert agente.obtener_historial("default") == []


def test_recorte_empieza_en_usuario():
    agente = AgenteNexcell(api_key="test")
    turno = [{"role": r} for r in ("user", "assistant", "tool", "tool", "assistant")]
    for extra in range(10):
        historial = [{"role": "system"}] + turno * 6 + [{"role": "user"}] * extra
        assert agente._trim_history(historial)[1]["role"] == "user"
