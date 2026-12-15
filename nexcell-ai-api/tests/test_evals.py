"""Tests de la maquinaria de evaluación (sin llamar al modelo real)."""
from types import SimpleNamespace as NS

from evals.casos import CASOS
from evals.evaluar import Caso, Corrida, evaluar, normalizar
from evals.run_evals import ejecutar_caso
from nexcell_ai.agent import AgenteNexcell


def caso(**kw):
    return Caso(id="x", descripcion="x", mensajes=["hola"], **kw)


def test_normalizar_ignora_tildes_y_mayusculas():
    assert normalizar("Categoría ÁÉÍ") == "categoria aei"


def test_pasa_cuando_cumple_todo():
    c = caso(tools_esperadas=["consultar_stock|buscar_productos"], contiene=["50"])
    assert evaluar(c, Corrida(tools=["buscar_productos"], respuesta="Hay 50 unidades", llamadas_llm=2)) == []


def test_falla_si_falta_la_herramienta_o_el_dato():
    c = caso(tools_esperadas=["crear_venta"], contiene=["listo"])
    fallos = evaluar(c, Corrida(tools=[], respuesta="no sé"))
    assert len(fallos) == 2


def test_herramienta_prohibida_y_comodin():
    assert evaluar(caso(tools_prohibidas=["crear_venta"]), Corrida(tools=["crear_venta"]))
    assert evaluar(caso(tools_prohibidas=["*"]), Corrida(tools=["buscar_cliente"]))
    assert evaluar(caso(tools_prohibidas=["*"]), Corrida(tools=[])) == []


def test_texto_prohibido_y_demasiadas_vueltas():
    assert evaluar(caso(no_contiene=["pixel 9 cuesta"]), Corrida(respuesta="El Pixel 9 cuesta mucho"))
    assert evaluar(caso(max_llamadas_llm=2), Corrida(llamadas_llm=5))


def test_un_error_de_ejecucion_cuenta_como_fallo():
    assert evaluar(caso(), Corrida(error="RateLimitError")) == ["error al ejecutar: RateLimitError"]


def test_ids_unicos():
    ids = [c.id for c in CASOS]
    assert len(ids) == len(set(ids))


def _respuesta(contenido="", tool=None, args="{}"):
    calls = [NS(id="c1", function=NS(name=tool, arguments=args))] if tool else None
    usage = NS(total_tokens=10)
    return NS(choices=[NS(message=NS(content=contenido, tool_calls=calls))], usage=usage)


def _fabrica(*respuestas):
    cola = list(respuestas)

    async def create(**kwargs):
        return cola.pop(0)

    def crear():
        agente = AgenteNexcell(api_key="test")
        agente.client = NS(chat=NS(completions=NS(create=create)))
        return agente
    return crear


async def test_ejecutar_caso_registra_tools_y_verifica_la_base():
    venta = next(c for c in CASOS if c.id == "venta_completa")
    # Un modelo "perfecto": vende 2 iPhone 14 (id 1) y responde
    fabrica = _fabrica(
        _respuesta(tool="crear_venta", args='{"cliente_dni": "30111222", "items": [{"producto_id": 1, "cantidad": 2}]}'),
        _respuesta("Venta registrada"),
    )
    r = await ejecutar_caso(venta, fabrica)
    assert r["ok"], r["fallos"]
    assert r["tools"] == ["crear_venta"] and r["llamadas_llm"] == 2 and r["tokens"] == 20


async def test_ejecutar_caso_detecta_que_la_base_no_cambio():
    venta = next(c for c in CASOS if c.id == "venta_completa")
    r = await ejecutar_caso(venta, _fabrica(_respuesta("Listo, vendido")))  # dice vender pero no hizo nada
    assert not r["ok"]
    assert any("crear_venta" in f for f in r["fallos"]) and any("base de datos" in f for f in r["fallos"])


async def test_ejecutar_caso_con_modelo_caido():
    def fabrica():
        agente = AgenteNexcell(api_key="test")

        async def create(**kwargs):
            raise RuntimeError("caído")
        agente.client = NS(chat=NS(completions=NS(create=create)))
        return agente
    r = await ejecutar_caso(CASOS[0], fabrica)
    assert not r["ok"] and "caído" in r["fallos"][0]


def test_los_precios_se_reconocen_con_cualquier_separador_de_miles():
    c = caso(contiene=["1.200.000|1,200,000|1200000"])
    for texto in ["$1.200.000", "$1,200,000", "$1\u202f200\u202f000", "$1 200 000", "$1200000"]:
        assert evaluar(c, Corrida(respuesta=f"Precio: {texto}")) == [], texto
    assert evaluar(c, Corrida(respuesta="Precio: $900.000"))


def test_el_stock_no_se_confunde_con_otro_numero():
    c = caso(contiene=["50"])
    assert evaluar(c, Corrida(respuesta="Hay 50 unidades")) == []
    assert evaluar(c, Corrida(respuesta="Hay 8 unidades"))


async def test_un_limite_de_groq_a_mitad_del_caso_no_cuenta_como_fallo_del_chatbot():
    import httpx
    from openai import RateLimitError

    llamadas = []

    async def create(**kwargs):
        llamadas.append(kwargs)
        if len(llamadas) == 1:
            return _respuesta(tool="consultar_stock", args='{"nombre_producto": "Telefono"}')
        raise RateLimitError("limite", response=httpx.Response(429, request=httpx.Request("POST", "http://x")), body=None)

    def fabrica():
        agente = AgenteNexcell(api_key="test")
        agente.client = NS(chat=NS(completions=NS(create=create)))
        return agente

    r = await ejecutar_caso(CASOS[0], fabrica)  # el agente responde "se ejecutaron operaciones..."
    assert r["limite_groq"] is True
