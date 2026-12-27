import os
import textwrap

from fastapi import FastAPI

from nexcell_ai.main import lifespan


async def test_la_api_lee_su_env_ignorando_comentarios_al_final(tmp_path, monkeypatch):
    (tmp_path / ".env").write_text(textwrap.dedent("""\
        PRUEBA_PUERTO=3306        # comentario al final
        # linea comentada
        PRUEBA_YA_DEFINIDA=del_archivo
        """), encoding="utf-8")
    monkeypatch.setattr("nexcell_ai.main.RUTA_ENV", tmp_path / ".env")
    monkeypatch.delenv("PRUEBA_PUERTO", raising=False)
    monkeypatch.setenv("PRUEBA_YA_DEFINIDA", "del_entorno")
    monkeypatch.setattr("nexcell_ai.main.get_registro", lambda: [])

    async def sin_db():
        raise RuntimeError("sin base en este test")

    monkeypatch.setattr("nexcell_ai.main.get_db_manager", sin_db)

    async with lifespan(FastAPI()):
        assert os.environ["PRUEBA_PUERTO"] == "3306"          # sin el comentario
        assert os.environ["PRUEBA_YA_DEFINIDA"] == "del_entorno"  # no pisa lo ya definido
    monkeypatch.delenv("PRUEBA_PUERTO", raising=False)
