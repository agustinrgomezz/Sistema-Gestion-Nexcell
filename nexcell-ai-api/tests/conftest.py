import sqlite3

import pytest

import nexcell_ai.database as database

ESQUEMA = """
CREATE TABLE clientes (dni TEXT PRIMARY KEY, nombre TEXT, apellido TEXT, email TEXT, telefono TEXT,
  calle TEXT, altura TEXT, ciudad TEXT, provincia TEXT, fecha_nacimiento TEXT, fecha_registro TEXT, activo INT);
CREATE TABLE productos (id INTEGER PRIMARY KEY, marca TEXT, nombre TEXT, precio REAL, stock INT,
  categoria TEXT, descripcion TEXT, estado INT, fecha_modificacion TEXT);
CREATE TABLE usuarios (id INTEGER PRIMARY KEY, nombre TEXT, estado INT);
CREATE TABLE ventas (id INTEGER PRIMARY KEY, cliente_dni TEXT, usuario_id INT, total REAL, fecha TEXT);
CREATE TABLE detalle_ventas (id INTEGER PRIMARY KEY, venta_id INT, producto_id INT, cantidad INT, subtotal REAL);
INSERT INTO clientes (dni, nombre, apellido, activo) VALUES ('1', 'Ana', 'Prueba', 1);
INSERT INTO productos VALUES (1, 'Marca', 'Telefono', 100, 5, 'Smartphone', '', 1, NULL);
"""


@pytest.fixture
async def db(tmp_path, monkeypatch):
    """Base SQLite temporal: los tests nunca tocan la base real."""
    ruta = tmp_path / "test.db"
    con = sqlite3.connect(ruta)
    con.executescript(ESQUEMA)
    con.close()
    manager = database.DatabaseManager(database.DBConfig(dialect="sqlite", database=str(ruta)))
    await manager.connect()
    monkeypatch.setattr(database, "db_manager", manager)
    yield manager
    await manager.disconnect()
