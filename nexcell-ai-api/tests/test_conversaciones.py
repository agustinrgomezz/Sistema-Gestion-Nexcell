"""Persistencia de conversaciones en la base de datos."""
from types import SimpleNamespace as NS

import pytest
from fastapi.testclient import TestClient

import nexcell_ai.seguridad as seguridad
import nexcell_ai.tenants as tenants
from nexcell_ai.agent import AgenteNexcell, get_agente
from nexcell_ai.conversaciones import AlmacenConversaciones
from nexcell_ai.main import app
from nexcell_ai.seguridad import LimitadorTasa
from nexcell_ai.tenants import RegistroTenants
from test_agente import T, respuesta, tenant_de_prueba

OTRO = tenant_de_prueba("otro", clave="clave-otro")


@pytest.fixture
def almacen():
    return AlmacenConversaciones()


def agente_persistente(almacen, *respuestas, capturar=None):
    cola = list(respuestas)

    async def create(**kwargs):
        if capturar is not None:
            capturar.append(list(kwargs["messages"]))
        siguiente = cola.pop(0)
        if isinstance(siguiente, Exception):
            raise siguiente
        return siguiente

    agente = AgenteNexcell(api_key="test", almacen=almacen)
    agente.client = NS(chat=NS(completions=NS(create=create)))
    return agente


async def test_el_esquema_se_crea_y_es_idempotente(db, almacen):
    await almacen.asegurar_esquema()
    await AlmacenConversaciones().asegurar_esquema()  # otra instancia: no falla aunque ya existan
    assert await db.execute_scalar("SELECT COUNT(*) FROM ia_conversaciones") == 0
    assert await db.execute_scalar("SELECT COUNT(*) FROM ia_mensajes") == 0


async def test_guardar_y_leer_conserva_el_mensaje_exacto(db, almacen):
    mensajes = [
        {"role": "user", "content": "¿Hay stock del iPhone 14? 📱 ñandú"},
        {"role": "assistant", "content": "", "tool_calls": [
            {"id": "c1", "type": "function", "function": {"name": "consultar_stock", "arguments": '{"a": "b"}'}}]},
        {"role": "tool", "tool_call_id": "c1", "name": "consultar_stock", "content": "Stock: 5"},
        {"role": "assistant", "content": "Hay 5"},
    ]
    await almacen.agregar("nexcell", "c1", mensajes)
    assert await almacen.cargar("nexcell", "c1") == mensajes


async def test_agregar_en_dos_tandas_mantiene_el_orden(db, almacen):
    await almacen.agregar("nexcell", "c1", [{"role": "user", "content": "uno"}])
    await almacen.agregar("nexcell", "c1", [{"role": "assistant", "content": "dos"}, {"role": "user", "content": "tres"}])
    assert [m["content"] for m in await almacen.cargar("nexcell", "c1")] == ["uno", "dos", "tres"]
    assert await db.execute_scalar("SELECT COUNT(*) FROM ia_conversaciones") == 1


async def test_cargar_devuelve_los_ultimos_en_orden(db, almacen):
    await almacen.agregar("nexcell", "c1", [{"role": "user", "content": str(i)} for i in range(10)])
    assert [m["content"] for m in await almacen.cargar("nexcell", "c1", limite=3)] == ["7", "8", "9"]


async def test_un_tenant_no_ve_ni_borra_las_conversaciones_de_otro(db, almacen):
    await almacen.agregar("a", "mismo-id", [{"role": "user", "content": "secreto de A"}])
    await almacen.agregar("b", "mismo-id", [{"role": "user", "content": "de B"}])
    assert [m["content"] for m in await almacen.cargar("b", "mismo-id")] == ["de B"]
    assert await almacen.cargar("c", "mismo-id") == []
    assert await almacen.eliminar("c", "mismo-id") is False
    assert await almacen.eliminar("a", "mismo-id") is True
    assert [m["content"] for m in await almacen.cargar("b", "mismo-id")] == ["de B"]
    assert [c["conversation_id"] for c in await almacen.listar("a")] == []


async def test_eliminar_borra_los_mensajes(db, almacen):
    await almacen.agregar("nexcell", "c1", [{"role": "user", "content": "x"}] * 3)
    assert await almacen.eliminar("nexcell", "c1") is True
    assert await db.execute_scalar("SELECT COUNT(*) FROM ia_mensajes") == 0
    assert await almacen.eliminar("nexcell", "c1") is False


async def test_listar_ordena_por_actividad_y_cuenta_mensajes(db, almacen):
    await almacen.agregar("nexcell", "vieja", [{"role": "user", "content": "x"}])
    await almacen.agregar("nexcell", "nueva", [{"role": "user", "content": "x"}] * 2)
    await db.execute_update("UPDATE ia_conversaciones SET actualizada_en = '2020-01-01 00:00:00' "
                            "WHERE conversation_id = 'vieja'")
    lista = await almacen.listar("nexcell")
    assert [(c["conversation_id"], c["mensajes"]) for c in lista] == [("nueva", 2), ("vieja", 1)]


async def test_purgar_borra_solo_las_conversaciones_sin_actividad(db, almacen):
    await almacen.agregar("nexcell", "vieja", [{"role": "user", "content": "x"}])
    await almacen.agregar("nexcell", "reciente", [{"role": "user", "content": "x"}])
    await db.execute_update("UPDATE ia_conversaciones SET actualizada_en = '2020-01-01 00:00:00' "
                            "WHERE conversation_id = 'vieja'")
    assert await almacen.purgar(30) == 1
    assert [c["conversation_id"] for c in await almacen.listar("nexcell")] == ["reciente"]
    assert await db.execute_scalar("SELECT COUNT(*) FROM ia_mensajes") == 1
    assert await almacen.purgar(0) == 0  # 0 = no borrar nunca


async def test_el_agente_guarda_el_turno_completo(db, almacen):
    agente = agente_persistente(almacen, respuesta(tool="no_existe"), respuesta("listo"))
    await agente.procesar_mensaje("hola", T, "c1")
    roles = [m["role"] for m in await almacen.cargar(T.id, "c1")]
    assert roles == ["user", "assistant", "tool", "assistant"]


async def test_la_conversacion_sobrevive_a_reiniciar_la_api(db, almacen):
    await agente_persistente(almacen, respuesta("Hay 5 iPhone 12")).procesar_mensaje("stock iphone 12", T, "c1")

    enviados = []
    reiniciado = agente_persistente(almacen, respuesta("Los iPhone 12 cuestan X"), capturar=enviados)  # memoria vacía
    await reiniciado.procesar_mensaje("¿y el precio?", T, "c1")

    previos = [m.get("content") for m in enviados[0] if m["role"] != "system"]
    assert previos == ["stock iphone 12", "Hay 5 iPhone 12", "¿y el precio?"]
    assert [m["content"] for m in await almacen.cargar(T.id, "c1")][-1] == "Los iPhone 12 cuestan X"


async def test_si_la_base_falla_al_guardar_igual_se_responde(db):
    class Rota(AlmacenConversaciones):
        async def agregar(self, *a, **k):
            raise RuntimeError("base caída")

        async def cargar(self, *a, **k):
            raise RuntimeError("base caída")

    agente = agente_persistente(Rota(), respuesta("ok"), respuesta("seguimos"))
    assert await agente.procesar_mensaje("hola", T, "c1") == "ok"
    # La memoria funciona como respaldo
    assert await agente.procesar_mensaje("y?", T, "c1") == "seguimos"
    assert len(await agente.obtener_historial(T, "c1")) == 4


async def test_si_el_llm_falla_no_se_guarda_nada(db, almacen):
    agente = agente_persistente(almacen, RuntimeError("caído"))
    with pytest.raises(RuntimeError):
        await agente.procesar_mensaje("hola", T, "c1")
    assert await almacen.cargar(T.id, "c1") == []


async def test_limpiar_historial_borra_de_memoria_y_de_la_base(db, almacen):
    agente = agente_persistente(almacen, respuesta("ok"))
    await agente.procesar_mensaje("hola", T, "c1")
    assert await agente.limpiar_historial(T, "c1") is True
    assert await almacen.cargar(T.id, "c1") == []
    assert await agente.obtener_historial(T, "c1") == []
    assert await agente.limpiar_historial(T, "c1") is False


async def test_el_recorte_de_contexto_no_afecta_lo_guardado(db, almacen):
    agente = agente_persistente(almacen, *[respuesta(f"r{i}") for i in range(15)])
    for i in range(15):
        await agente.procesar_mensaje(f"m{i}", T, "c1")
    assert len(await almacen.cargar(T.id, "c1", 500)) == 30  # todo se conserva en la base
    assert len(await agente.obtener_historial(T, "c1")) == 30


# --- API ---

@pytest.fixture
def cliente(db, almacen, monkeypatch):
    monkeypatch.setattr(tenants, "_registro", RegistroTenants([T, OTRO]))
    monkeypatch.setattr(seguridad, "_limitador", LimitadorTasa())
    agente = agente_persistente(almacen, *[respuesta("hola") for _ in range(5)])
    app.dependency_overrides[get_agente] = lambda: agente
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_endpoints_listar_leer_y_borrar(cliente):
    h = {"X-API-Key": "clave-de-prueba", "X-Conversation-ID": "chat-1"}
    assert cliente.post("/api/v1/chat", json={"mensaje": "hola"}, headers=h).status_code == 200

    lista = cliente.get("/api/v1/conversations", headers={"X-API-Key": "clave-de-prueba"}).json()
    assert [c["conversation_id"] for c in lista["conversations"]] == ["chat-1"]
    assert lista["conversations"][0]["mensajes"] == 2

    detalle = cliente.get("/api/v1/conversations/chat-1", headers={"X-API-Key": "clave-de-prueba"}).json()
    assert [m["content"] for m in detalle["messages"]] == ["hola", "hola"]

    # Otro tenant no la ve
    ajeno = cliente.get("/api/v1/conversations", headers={"X-API-Key": "clave-otro"}).json()
    assert ajeno["conversations"] == []
    assert cliente.delete("/api/v1/conversations/chat-1", headers={"X-API-Key": "clave-otro"}).status_code == 404

    assert cliente.delete("/api/v1/conversations/chat-1", headers={"X-API-Key": "clave-de-prueba"}).status_code == 200
    vacia = cliente.get("/api/v1/conversations", headers={"X-API-Key": "clave-de-prueba"}).json()
    assert vacia["count"] == 0
