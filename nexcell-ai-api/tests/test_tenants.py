import uuid
from types import SimpleNamespace as NS

import pytest
from fastapi.testclient import TestClient

import nexcell_ai.seguridad as seguridad
import nexcell_ai.tenants as tenants
from nexcell_ai.agent import AgenteNexcell, get_agente
from nexcell_ai.main import app
from nexcell_ai.seguridad import LimitadorTasa
from nexcell_ai.tenants import RegistroTenants, cargar_tenants, hash_api_key
from test_agente import agente_con, respuesta, tenant_de_prueba

CLAVE_A, CLAVE_B = "clave-tenant-a", "clave-tenant-b"
A = tenant_de_prueba("tenant-a", clave=CLAVE_A, requests=3)
B = tenant_de_prueba("tenant-b", clave=CLAVE_B, requests=3)


class AgenteFalso:
    """Reemplaza al agente real: no llama al LLM."""
    def __init__(self):
        self.real = AgenteNexcell(api_key="test")

    async def procesar_mensaje(self, mensaje, tenant, cid):
        self.real._guardar(tenant, cid, [{"role": "system", "content": "s"}, {"role": "user", "content": mensaje}])
        return "ok"

    async def limpiar_historial(self, tenant, cid):
        return await self.real.limpiar_historial(tenant, cid)

    async def obtener_historial(self, tenant, cid):
        return await self.real.obtener_historial(tenant, cid)

    async def listar_conversaciones(self, tenant, limite=50):
        return await self.real.listar_conversaciones(tenant, limite)


@pytest.fixture
def cliente(db, monkeypatch):
    monkeypatch.setattr(tenants, "_registro", RegistroTenants([A, B]))
    monkeypatch.setattr(seguridad, "_limitador", LimitadorTasa())
    agente = AgenteFalso()
    app.dependency_overrides[get_agente] = lambda: agente
    yield TestClient(app)
    app.dependency_overrides.clear()


def con_clave(clave):
    return {"X-API-Key": clave}


# --- Autenticación ---

@pytest.mark.parametrize("metodo,ruta", [
    ("post", "/api/v1/chat"), ("get", "/api/v1/stats"), ("get", "/api/v1/health/llm"),
    ("get", "/api/v1/conversations/x"), ("delete", "/api/v1/conversations/x"), ("get", "/api/v1/conversations"),
])
def test_sin_clave_es_401(cliente, metodo, ruta):
    r = getattr(cliente, metodo)(ruta, **({"json": {"mensaje": "hola"}} if metodo == "post" else {}))
    assert r.status_code == 401


def test_clave_incorrecta_es_401(cliente):
    r = cliente.post("/api/v1/chat", json={"mensaje": "hola"}, headers=con_clave("otra"))
    assert r.status_code == 401


def test_health_no_pide_clave(cliente):
    assert cliente.get("/api/v1/health").status_code == 200


def test_chat_con_clave_genera_uuid(cliente):
    r = cliente.post("/api/v1/chat", json={"mensaje": "hola"}, headers=con_clave(CLAVE_A))
    assert r.status_code == 200
    assert uuid.UUID(r.json()["conversation_id"])


def test_chat_respeta_conversation_id(cliente):
    r = cliente.post("/api/v1/chat", json={"mensaje": "hola"},
                     headers={**con_clave(CLAVE_A), "X-Conversation-ID": "mi-conv_1"})
    assert r.json()["conversation_id"] == "mi-conv_1"


def test_conversation_id_invalido_es_400(cliente):
    r = cliente.post("/api/v1/chat", json={"mensaje": "hola"},
                     headers={**con_clave(CLAVE_A), "X-Conversation-ID": "../x y"})
    assert r.status_code == 400


# --- Límite de pedidos ---

def test_rate_limit_429_y_no_afecta_a_otro_tenant(cliente):
    chat = lambda clave: cliente.post("/api/v1/chat", json={"mensaje": "hola"}, headers=con_clave(clave))
    assert [chat(CLAVE_A).status_code for _ in range(3)] == [200, 200, 200]
    r = chat(CLAVE_A)
    assert r.status_code == 429 and int(r.headers["Retry-After"]) >= 1
    assert chat(CLAVE_B).status_code == 200


def test_pedidos_sin_clave_no_gastan_el_cupo(cliente):
    for _ in range(10):
        cliente.post("/api/v1/chat", json={"mensaje": "hola"})
    r = cliente.post("/api/v1/chat", json={"mensaje": "hola"}, headers=con_clave(CLAVE_A))
    assert r.status_code == 200


def test_limitador_libera_al_pasar_la_ventana():
    t = [0.0]
    lim = LimitadorTasa(reloj=lambda: t[0])
    assert lim.permitir("x", 2, 60) == (True, 0)
    assert lim.permitir("x", 2, 60) == (True, 0)
    ok, espera = lim.permitir("x", 2, 60)
    assert not ok and espera >= 1
    t[0] = 61
    assert lim.permitir("x", 2, 60)[0]


# --- Aislamiento entre tenants ---

def test_conversaciones_aisladas_por_tenant(cliente):
    cabeceras = {"X-Conversation-ID": "compartido"}
    cliente.post("/api/v1/chat", json={"mensaje": "secreto de A"}, headers={**con_clave(CLAVE_A), **cabeceras})

    de_a = cliente.get("/api/v1/conversations/compartido", headers=con_clave(CLAVE_A)).json()
    de_b = cliente.get("/api/v1/conversations/compartido", headers=con_clave(CLAVE_B)).json()
    assert de_a["count"] == 1 and de_b["count"] == 0

    assert cliente.delete("/api/v1/conversations/compartido", headers=con_clave(CLAVE_B)).status_code == 404
    assert cliente.delete("/api/v1/conversations/compartido", headers=con_clave(CLAVE_A)).status_code == 200


# --- Tools por tenant ---

async def test_tools_ofrecidas_y_ejecutadas_segun_tenant(db):
    sin_ventas = tenant_de_prueba("solo-lectura", tools=["consultar_stock"])
    ofrecidas = []
    agente = agente_con(
        respuesta(tool="crear_venta", args='{"cliente_dni": "1", "items": [{"producto_id": 1, "cantidad": 1}]}'),
        respuesta("no pude"),
    )
    original = agente.client.chat.completions.create

    async def espiar(**kwargs):
        ofrecidas.append([t["function"]["name"] for t in kwargs.get("tools", [])])
        return await original(**kwargs)

    agente.client = NS(chat=NS(completions=NS(create=espiar)))
    await agente.procesar_mensaje("vendé", sin_ventas, "c1")

    assert ofrecidas[0] == ["consultar_stock"]
    assert await db.execute_scalar("SELECT COUNT(*) FROM ventas") == 0
    historial = await agente.obtener_historial(sin_ventas, "c1")
    assert "no está disponible" in [m for m in historial if m["role"] == "tool"][0]["content"]


async def test_tenant_sin_tools_no_manda_tools_al_modelo():
    vacio = tenant_de_prueba("vacio", tools=[])
    recibido = {}

    async def create(**kwargs):
        recibido.update(kwargs)
        return respuesta("hola")

    agente = AgenteNexcell(api_key="test")
    agente.client = NS(chat=NS(completions=NS(create=create)))
    assert await agente.procesar_mensaje("hola", vacio, "c1") == "hola"
    assert "tools" not in recibido


# --- Carga de configuración ---

def escribir(tmp_path, texto, nombre="t.yaml"):
    (tmp_path / nombre).write_text(texto, encoding="utf-8")
    return tmp_path


YAML_OK = "id: demo\nnombre: Demo\napi_key_hash_env: HASH_DEMO\ntools: [consultar_stock]\n"


def test_carga_yaml_valido(tmp_path, monkeypatch):
    monkeypatch.setenv("HASH_DEMO", hash_api_key("k"))
    registro = cargar_tenants(escribir(tmp_path, YAML_OK))
    assert registro.autenticar("k").id == "demo"
    assert registro.autenticar("otra") is None and registro.autenticar(None) is None


def test_falta_variable_de_hash(tmp_path, monkeypatch):
    monkeypatch.delenv("HASH_DEMO", raising=False)
    with pytest.raises(ValueError, match="HASH_DEMO"):
        cargar_tenants(escribir(tmp_path, YAML_OK))


def test_hash_con_formato_invalido(tmp_path, monkeypatch):
    monkeypatch.setenv("HASH_DEMO", "no-es-un-hash")
    with pytest.raises(ValueError, match="SHA-256"):
        cargar_tenants(escribir(tmp_path, YAML_OK))


def test_tool_inexistente_en_yaml(tmp_path, monkeypatch):
    monkeypatch.setenv("HASH_DEMO", hash_api_key("k"))
    with pytest.raises(ValueError, match="inexistentes"):
        cargar_tenants(escribir(tmp_path, YAML_OK.replace("consultar_stock", "borrar_todo")))


def test_directorio_vacio(tmp_path):
    with pytest.raises(ValueError):
        cargar_tenants(tmp_path)


def test_tenants_con_la_misma_key_se_rechazan():
    with pytest.raises(ValueError, match="misma API key"):
        RegistroTenants([tenant_de_prueba("a", clave="x"), tenant_de_prueba("b", clave="x")])


def test_yaml_real_del_repo_carga(monkeypatch):
    monkeypatch.setenv("NEXCELL_API_KEY_HASH", hash_api_key("k"))
    monkeypatch.setenv("NEXCELL_ESCRITORIO_API_KEY_HASH", hash_api_key("k2"))
    monkeypatch.delenv("NEXCELL_TENANTS_DIR", raising=False)
    registro = cargar_tenants()
    assert registro.autenticar("k").id == "nexcell"
    assert "crear_venta" in registro.obtener("nexcell").tools
    assert registro.autenticar("k2").id == "escritorio"
    escritorio = registro.obtener("escritorio")
    assert "crear_venta" not in escritorio.tools
    assert "crear_cliente" not in escritorio.tools
    assert "consultar_stock" in escritorio.tools
    assert escritorio.system_prompt
