"""Tests de los arreglos que surgieron de las evaluaciones con el modelo real."""
from types import SimpleNamespace as NS

from nexcell_ai.agent import MENSAJE_RESPUESTA_VACIA, AgenteNexcell
from nexcell_ai.tools import TODAS_LAS_TOOLS
from nexcell_ai.tools.catalogo import buscar_productos, consultar_stock
from test_agente import T, respuesta


def test_los_parametros_opcionales_aceptan_null():
    for tool in TODAS_LAS_TOOLS:
        params = tool["function"]["parameters"]
        for nombre, spec in params["properties"].items():
            if nombre in params.get("required", []):
                assert spec["type"] in ("string", "number", "integer", "array", "object"), nombre
            elif spec["type"] != "array":
                assert "null" in spec["type"], f"{tool['function']['name']}.{nombre}"


async def test_los_null_se_descartan_antes_de_llamar_a_la_herramienta(db):
    agente = AgenteNexcell(api_key="test")
    texto = await agente._ejecutar_tool(
        "buscar_productos", '{"categoria": "Smartphone", "marca": null, "limite": null}', T)
    assert "Telefono" in texto and "Error" not in texto


async def test_consultar_stock_muestra_el_id(db):
    assert "(ID: 1)" in await consultar_stock("Telefono")
    assert "(ID: 1)" in await buscar_productos(categoria="Smartphone")


async def test_producto_sin_stock_se_informa_como_sin_stock(db):
    await db.execute_update(
        "INSERT INTO productos VALUES (99, 'Apple', 'AirPods', 400, 0, 'Auricular', '', 1, NULL)")
    texto = await consultar_stock("AirPods")
    assert "SIN STOCK" in texto and "(ID: 99)" in texto
    assert "No existe" not in texto


async def test_producto_inexistente_se_distingue_de_sin_stock(db):
    assert "No existe ningún producto" in await consultar_stock("Pixel 9")


def _agente_con(*respuestas):
    cola = list(respuestas)
    llamadas = []

    async def create(**kwargs):
        llamadas.append(kwargs)
        return cola.pop(0)

    agente = AgenteNexcell(api_key="test")
    agente.client = NS(chat=NS(completions=NS(create=create)))
    return agente, llamadas


async def test_respuesta_vacia_se_reintenta_una_vez():
    agente, llamadas = _agente_con(respuesta(""), respuesta("Hola, ¿en qué te ayudo?"))
    assert await agente.procesar_mensaje("hola", T, "c1") == "Hola, ¿en qué te ayudo?"
    assert len(llamadas) == 2 and "tools" not in llamadas[1]


async def test_si_sigue_vacia_se_da_un_mensaje_claro():
    agente, _ = _agente_con(respuesta(""), respuesta(""))
    assert await agente.procesar_mensaje("hola", T, "c1") == MENSAJE_RESPUESTA_VACIA


def test_el_prompt_explica_de_donde_sale_el_id():
    prompt = AgenteNexcell(api_key="test").default_system_prompt
    assert "NUNCA inventes un ID" in prompt


async def test_buscar_productos_avisa_si_existe_pero_esta_agotado(db):
    await db.execute_update(
        "INSERT INTO productos VALUES (98, 'Apple', 'AirPods Max', 400, 0, 'Auricular', '', 1, NULL)")
    texto = await buscar_productos(texto="AirPods Max")
    assert "SIN STOCK" in texto and "(ID: 98)" in texto


async def test_buscar_productos_sigue_diciendo_no_se_encontraron_si_no_existe(db):
    texto = await buscar_productos(texto="Pixel 9")
    assert "No se encontraron" in texto and "SIN STOCK" not in texto
