"""Historial de conversaciones por usuario, guardado en la base de datos."""
from types import SimpleNamespace as NS

import httpx
import pytest

import nexcell_ai.seguridad as seguridad
import nexcell_ai.tenants as tenants
from nexcell_ai import historial
from nexcell_ai.agent import AgenteNexcell, get_agente
from nexcell_ai.main import app
from nexcell_ai.seguridad import LimitadorTasa
from nexcell_ai.tenants import RegistroTenants
from test_agente import agente_con, respuesta, tenant_de_prueba

CLAVE = "clave-historial"
T = tenant_de_prueba("tenant-h", clave=CLAVE)


@pytest.fixture
async def base(db):
    await historial.asegurar_tablas(db)
    await db.execute_update("INSERT INTO usuarios (id, nombre, estado) VALUES (1, 'Ana', 1)")
    await db.execute_update("INSERT INTO usuarios (id, nombre, estado) VALUES (2, 'Beto', 1)")
    await db.execute_update("INSERT INTO usuarios (id, nombre, estado) VALUES (3, 'Baja', 0)")
    return db


def agente_que_registra(*respuestas):
    """Agente con LLM falso que además guarda los mensajes que recibe en cada llamada."""
    cola, recibidos = list(respuestas), []

    async def create(**kwargs):
        recibidos.append(kwargs["messages"])
        return cola.pop(0)

    agente = AgenteNexcell(api_key="test")
    agente.client = NS(chat=NS(completions=NS(create=create)))
    return agente, recibidos


async def test_crear_tablas_es_idempotente(db):
    await historial.asegurar_tablas(db)
    await historial.asegurar_tablas(db)


async def test_se_guarda_el_turno_a_nombre_del_usuario(base):
    agente = agente_con(respuesta("Hola Ana"))
    await agente.procesar_mensaje("hola, ¿qué hay?", T, "c1", usuario_id=1)

    assert await historial.duenio(base, T.id, "c1") == 1
    lista = await historial.listar(base, T.id, 1)
    assert [c["conversation_id"] for c in lista] == ["c1"] and lista[0]["titulo"] == "hola, ¿qué hay?"
    assert await historial.listar(base, T.id, 2) == []
    assert await historial.mensajes_visibles(base, T.id, "c1") == [
        {"role": "user", "content": "hola, ¿qué hay?"}, {"role": "assistant", "content": "Hola Ana"}]


async def test_los_mensajes_de_tools_se_guardan_pero_no_se_muestran(base):
    agente = agente_con(respuesta(tool="obtener_categorias"), respuesta("Hay Smartphone"))
    await agente.procesar_mensaje("categorías", T, "c1", usuario_id=1)

    guardados = await base.execute("SELECT rol FROM ia_mensajes ORDER BY id")
    assert [f["rol"] for f in guardados] == ["user", "assistant", "tool", "assistant"]
    assert [m["role"] for m in await historial.mensajes_visibles(base, T.id, "c1")] == ["user", "assistant"]


async def test_la_conversacion_se_retoma_despues_de_un_reinicio(base):
    primero = agente_con(respuesta("Tengo 5 teléfonos"))
    await primero.procesar_mensaje("¿cuántos teléfonos hay?", T, "c1", usuario_id=1)

    reiniciado, recibidos = agente_que_registra(respuesta("Cuestan 100"))   # memoria vacía
    await reiniciado.procesar_mensaje("¿y cuánto cuestan?", T, "c1", usuario_id=1)

    contenidos = [m.get("content") for m in recibidos[0]]
    assert "¿cuántos teléfonos hay?" in contenidos and "Tengo 5 teléfonos" in contenidos
    assert len(await historial.mensajes_visibles(base, T.id, "c1")) == 4


async def test_sin_usuario_no_se_guarda_nada(base):
    await agente_con(respuesta("hola")).procesar_mensaje("hola", T, "c1")
    assert await base.execute_scalar("SELECT COUNT(*) FROM ia_mensajes") == 0


async def test_si_falla_el_guardado_el_chat_sigue_andando(base):
    await base.execute_update("DROP TABLE ia_mensajes")
    assert await agente_con(respuesta("igual respondo")).procesar_mensaje("hola", T, "c1", usuario_id=1) == "igual respondo"


async def test_borrar_elimina_mensajes_y_conversacion(base):
    await agente_con(respuesta("hola")).procesar_mensaje("hola", T, "c1", usuario_id=1)
    assert await historial.borrar(base, T.id, "c1") is True
    assert await base.execute_scalar("SELECT COUNT(*) FROM ia_mensajes") == 0
    assert await historial.duenio(base, T.id, "c1") is None


# --- Rutas: cada usuario ve solo lo suyo ---

@pytest.fixture
async def api(base, monkeypatch):
    monkeypatch.setattr(tenants, "_registro", RegistroTenants([T]))
    monkeypatch.setattr(seguridad, "_limitador", LimitadorTasa())
    app.dependency_overrides[get_agente] = lambda: agente_con(*[respuesta("ok")] * 10)
    cliente = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")
    yield cliente
    await cliente.aclose()
    app.dependency_overrides.clear()


def cab(usuario=None, cid=None):
    h = {"X-API-Key": CLAVE}
    if usuario is not None:
        h["X-Usuario-ID"] = str(usuario)
    if cid:
        h["X-Conversation-ID"] = cid
    return h


async def test_ruta_chat_guarda_y_lista_solo_las_del_usuario(api):
    assert (await api.post("/api/v1/chat", json={"mensaje": "hola"}, headers=cab(1, "mia"))).status_code == 200
    await api.post("/api/v1/chat", json={"mensaje": "hola"}, headers=cab(2, "de-beto"))

    lista = (await api.get("/api/v1/conversations", headers=cab(1))).json()
    assert [c["conversation_id"] for c in lista["conversations"]] == ["mia"]
    detalle = (await api.get("/api/v1/conversations/mia", headers=cab(1))).json()
    assert [m["role"] for m in detalle["messages"]] == ["user", "assistant"]


async def test_un_usuario_no_accede_a_la_conversacion_de_otro(api):
    await api.post("/api/v1/chat", json={"mensaje": "privado"}, headers=cab(1, "mia"))

    assert (await api.get("/api/v1/conversations/mia", headers=cab(2))).status_code == 404
    assert (await api.delete("/api/v1/conversations/mia", headers=cab(2))).status_code == 404
    assert (await api.post("/api/v1/chat", json={"mensaje": "x"}, headers=cab(2, "mia"))).status_code == 404
    # y la conversación sigue intacta para su dueño
    assert (await api.get("/api/v1/conversations/mia", headers=cab(1))).status_code == 200


async def test_usuario_inexistente_o_inactivo_es_400(api):
    for uid in (99, 3):
        r = await api.post("/api/v1/chat", json={"mensaje": "hola"}, headers=cab(uid))
        assert r.status_code == 400


async def test_listar_exige_usuario(api):
    assert (await api.get("/api/v1/conversations", headers=cab())).status_code == 400


async def test_el_dueno_puede_borrar_su_conversacion(api):
    await api.post("/api/v1/chat", json={"mensaje": "hola"}, headers=cab(1, "mia"))
    assert (await api.delete("/api/v1/conversations/mia", headers=cab(1))).status_code == 200
    assert (await api.get("/api/v1/conversations/mia", headers=cab(1))).status_code == 404
