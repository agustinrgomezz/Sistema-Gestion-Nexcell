"""Base SQLite temporal con datos de ejemplo para las evaluaciones (nunca toca tu MySQL)."""
import sqlite3

ESQUEMA = """
CREATE TABLE clientes (dni TEXT PRIMARY KEY, nombre TEXT, apellido TEXT, email TEXT, telefono TEXT,
  calle TEXT, altura TEXT, ciudad TEXT, provincia TEXT, fecha_nacimiento TEXT, fecha_registro TEXT, activo INT);
CREATE TABLE productos (id INTEGER PRIMARY KEY, marca TEXT, nombre TEXT, precio REAL, stock INT,
  categoria TEXT, descripcion TEXT, estado INT, fecha_modificacion TEXT);
CREATE TABLE usuarios (id INTEGER PRIMARY KEY, nombre TEXT, estado INT);
CREATE TABLE ventas (id INTEGER PRIMARY KEY, cliente_dni TEXT, usuario_id INT, total REAL, fecha TEXT);
CREATE TABLE detalle_ventas (id INTEGER PRIMARY KEY, venta_id INT, producto_id INT, cantidad INT, subtotal REAL);
"""

CLIENTES = [
    ("30111222", "Ana", "Prueba", 1),
    ("28555111", "Luis", "Gómez", 1),
    ("40999888", "Marta", "Inactiva", 0),
]

# (id, marca, nombre, precio, stock, categoria, descripcion, estado)
PRODUCTOS = [
    (1, "Apple", "iPhone 14", 900000, 50, "Smartphone", "128GB", 1),
    (2, "Apple", "iPhone 15 Pro Max", 1800000, 8, "Smartphone", "256GB", 1),
    (3, "Samsung", "Galaxy S23", 1200000, 15, "Smartphone", "256GB", 1),
    (4, "Xiaomi", "Redmi Note 12", 350000, 30, "Smartphone", "128GB", 1),
    (5, "Apple", "AirPods Pro 2", 400000, 0, "Auricular", "Cancelación de ruido", 1),
    (6, "JBL", "Flip 6", 180000, 12, "Parlante", "Bluetooth", 1),
    (7, "Motorola", "Edge 40", 600000, 6, "Smartphone", "256GB", 1),
    (8, "Apple", "Watch SE", 450000, 4, "SmartWatch", "GPS", 1),
    (9, "Generico", "Cable USB-C", 15000, 100, "Accesorio", "1 metro", 1),
    (10, "Nokia", "3310", 50000, 10, "Smartphone", "Retro (discontinuado)", 0),
]


def crear_base(ruta) -> None:
    con = sqlite3.connect(ruta)
    con.executescript(ESQUEMA)
    con.executemany("INSERT INTO clientes (dni, nombre, apellido, activo) VALUES (?, ?, ?, ?)", CLIENTES)
    con.executemany(
        "INSERT INTO productos (id, marca, nombre, precio, stock, categoria, descripcion, estado) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)", PRODUCTOS)
    con.execute("INSERT INTO usuarios (id, nombre, estado) VALUES (1, 'Vendedor', 1)")
    con.commit()
    con.close()
