from nexcell_ai.tools.ventas import crear_venta, obtener_estadisticas_ventas


async def stock(db):
    return await db.execute_scalar("SELECT stock FROM productos WHERE id = 1")


async def test_venta_descuenta_stock(db):
    respuesta = await crear_venta("1", [{"producto_id": 1, "cantidad": 2}])
    assert "registrada" in respuesta
    assert await stock(db) == 3
    assert await db.execute_scalar("SELECT total FROM ventas") == 200


async def test_items_repetidos_no_superan_stock(db):
    items = [{"producto_id": 1, "cantidad": 3}, {"producto_id": 1, "cantidad": 3}]
    assert "Stock insuficiente" in await crear_venta("1", items)
    assert await stock(db) == 5
    assert await db.execute_scalar("SELECT COUNT(*) FROM ventas") == 0


async def test_error_a_mitad_hace_rollback(db):
    await db.execute_update("DROP TABLE detalle_ventas")
    assert "Error interno" in await crear_venta("1", [{"producto_id": 1, "cantidad": 1}])
    assert await db.execute_scalar("SELECT COUNT(*) FROM ventas") == 0
    assert await stock(db) == 5


async def test_estadisticas_rechaza_inyeccion(db):
    assert "número" in await obtener_estadisticas_ventas(periodo_dias="1 DAY) OR 1=1 --")


async def test_estadisticas_por_categoria(db):
    await crear_venta("1", [{"producto_id": 1, "cantidad": 1}])
    assert "Smartphone" in await obtener_estadisticas_ventas()
