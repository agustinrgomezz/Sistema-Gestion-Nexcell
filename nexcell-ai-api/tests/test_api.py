from fastapi.testclient import TestClient

from nexcell_ai.main import app


async def test_health_no_usa_llm(db, monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    respuesta = TestClient(app).get("/api/v1/health")
    assert respuesta.status_code == 200
    assert respuesta.json() == {"healthy": True, "database": True}
