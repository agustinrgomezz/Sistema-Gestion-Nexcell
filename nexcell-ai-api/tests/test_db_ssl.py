import ssl

import pytest

from nexcell_ai.database import DBConfig


def test_sin_ssl_no_hay_argumentos():
    assert DBConfig(dialect="mysql").connect_args() == {}


def test_ssl_sin_ca_cifra_pero_no_verifica():
    ctx = DBConfig(dialect="mysql", ssl=True).connect_args()["ssl"]
    assert isinstance(ctx, ssl.SSLContext)
    assert ctx.verify_mode == ssl.CERT_NONE and ctx.check_hostname is False


def test_ssl_ignorado_en_sqlite():
    assert DBConfig(dialect="sqlite", ssl=True).connect_args() == {}


@pytest.mark.parametrize("valor,esperado", [("true", True), ("TRUE", True), ("1", True), ("false", False), ("", False)])
def test_from_env_lee_db_ssl(monkeypatch, valor, esperado):
    monkeypatch.setenv("DB_PASS", "x")
    monkeypatch.setenv("DB_SSL", valor)
    assert DBConfig.from_env().ssl is esperado


def test_ssl_ca_inexistente_falla_claro():
    with pytest.raises(FileNotFoundError):
        DBConfig(dialect="mysql", ssl=True, ssl_ca="/no/existe.pem").connect_args()
