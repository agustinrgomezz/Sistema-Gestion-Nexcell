"""
Tools de ventas: crear_venta (transacción atómica), consultar_historial_cliente, obtener_estadisticas_ventas.
"""
import json
from typing import Optional, List, Dict, Any

from nexcell_ai.database import get_db_manager


async def crear_venta(
    cliente_dni: str,
    items: List[Dict[str, Any]],
    usuario_id: Optional[int] = None
) -> str:
    """
    Registra una venta completa en transacción atómica:
    1. Valida que el cliente existe
    2. Valida stock de cada producto
    3. Crea venta + detalle_ventas
    4. Actualiza stock de productos
    Todo en una sola transacción (rollback si falla).
    """
    db = await get_db_manager()

    # Validar cliente
    cliente = await db.execute_one("SELECT dni, nombre, apellido FROM clientes WHERE dni = :dni AND activo = 1", {"dni": cliente_dni})
    if not cliente:
        return f"❌ Cliente con DNI {cliente_dni} no encontrado o inactivo."

    # Validar items
    if not items:
        return "❌ La venta debe tener al menos un item."

    # Validar usuario si se proporciona
    if usuario_id:
        usuario = await db.execute_one("SELECT id, nombre FROM usuarios WHERE id = :id AND estado = 1", {"id": usuario_id})
        if not usuario:
            return f"❌ Usuario vendedor ID {usuario_id} no encontrado o inactivo."

    try:
        async with db.session() as session:
            # 1. Validar stock y obtener precios
            items_validados = []
            total_venta = 0.0

            for item in items:
                producto_id = item.get("producto_id")
                cantidad = item.get("cantidad", 0)

                if not producto_id or cantidad <= 0:
                    raise ValueError(f"Item inválido: {item}")

                # Lock fila de producto para evitar race conditions
                prod = await session.execute(
                    "SELECT id, nombre, precio, stock FROM productos WHERE id = :id AND estado = 1 FOR UPDATE",
                    {"id": producto_id}
                )
                producto = prod.fetchone()

                if not producto:
                    raise ValueError(f"Producto ID {producto_id} no encontrado o inactivo.")

                if producto.stock < cantidad:
                    raise ValueError(f"Stock insuficiente para '{producto.nombre}': disponible {producto.stock}, solicitado {cantidad}")

                subtotal = producto.precio * cantidad
                total_venta += subtotal

                items_validados.append({
                    "producto_id": producto_id,
                    "producto_nombre": producto.nombre,
                    "precio_unitario": producto.precio,
                    "cantidad": cantidad,
                    "subtotal": subtotal,
                })

            # 2. Crear venta
            venta_result = await session.execute(
                "INSERT INTO ventas (cliente_dni, usuario_id, total, fecha) VALUES (:dni, :uid, :total, NOW())",
                {"dni": cliente_dni, "uid": usuario_id, "total": total_venta}
            )
            venta_id = venta_result.lastrowid

            # 3. Crear detalle_ventas y actualizar stock
            for item in items_validados:
                await session.execute(
                    "INSERT INTO detalle_ventas (venta_id, producto_id, cantidad, subtotal) VALUES (:vid, :pid, :cant, :sub)",
                    {"vid": venta_id, "pid": item["producto_id"], "cant": item["cantidad"], "sub": item["subtotal"]}
                )

                await session.execute(
                    "UPDATE productos SET stock = stock - :cant, fecha_modificacion = NOW() WHERE id = :pid",
                    {"cant": item["cantidad"], "pid": item["producto_id"]}
                )

            await session.commit()

        # Formatear respuesta
        lineas = [
            f"✅ **Venta #{venta_id} registrada exitosamente**\n",
            f"👤 Cliente: {cliente['nombre']} {cliente['apellido']} (DNI: {cliente_dni})",
            f"💰 Total: ${total_venta:,.0f}",
            f"\n📋 **Detalle:**"
        ]
        for item in items_validados:
            lineas.append(
                f"  • {item['cantidad']}x {item['producto_nombre']} @ ${item['precio_unitario']:,.0f} = ${item['subtotal']:,.0f}"
            )

        if usuario_id:
            lineas.append(f"\n👨‍💼 Vendedor: {usuario.get('nombre', 'ID ' + str(usuario_id))}")

        return "\n".join(lineas)

    except ValueError as e:
        return f"❌ {str(e)}"
    except Exception as e:
        return f"❌ Error al procesar venta: {str(e)}"


async def consultar_historial_cliente(cliente_dni: str, limite: int = 10) -> str:
    """
    Obtiene historial de compras de un cliente.
    """
    db = await get_db_manager()

    # Verificar cliente
    cliente = await db.execute_one("SELECT dni, nombre, apellido FROM clientes WHERE dni = :dni AND activo = 1", {"dni": cliente_dni})
    if not cliente:
        return f"❌ Cliente con DNI {cliente_dni} no encontrado."

    query = """
        SELECT v.id, v.fecha, v.total, v.usuario_id, u.nombre as vendedor_nombre,
               COUNT(dv.id) as items_count
        FROM ventas v
        LEFT JOIN usuarios u ON v.usuario_id = u.id
        LEFT JOIN detalle_ventas dv ON v.id = dv.venta_id
        WHERE v.cliente_dni = :dni
        GROUP BY v.id
        ORDER BY v.fecha DESC
        LIMIT :limite
    """

    ventas = await db.execute(query, {"dni": cliente_dni, "limite": limite})

    if not ventas:
        return f"📭 El cliente {cliente['nombre']} {cliente['apellido']} no tiene compras registradas."

    lineas = [f"📋 **Historial de {cliente['nombre']} {cliente['apellido']} (DNI: {cliente_dni})**:\n"]

    for v in ventas:
        fecha_str = v['fecha'].strftime("%Y-%m-%d %H:%M") if v['fecha'] else "N/A"
        vendedor = v['vendedor_nombre'] or f"ID {v['usuario_id']}" if v['usuario_id'] else "N/A"
        lineas.append(
            f"  🧾 **Venta #{v['id']}** - {fecha_str}\n"
            f"     💰 Total: ${v['total']:,.0f} | 📦 {v['items_count']} items | 👨‍💼 {vendedor}"
        )

    # Total histórico
    total_hist = await db.execute_scalar(
        "SELECT COALESCE(SUM(total), 0) FROM ventas WHERE cliente_dni = :dni",
        {"dni": cliente_dni}
    )
    count_hist = await db.execute_scalar(
        "SELECT COUNT(*) FROM ventas WHERE cliente_dni = :dni",
        {"dni": cliente_dni}
    )

    lineas.append(f"\n📊 **Total histórico**: {count_hist} compras - ${total_hist:,.0f}")

    return "\n".join(lineas)


async def obtener_estadisticas_ventas(periodo_dias: int = 30, agrupar_por: str = "categoria") -> str:
    """
    Estadísticas de ventas agrupadas por categoría, producto o día.
    """
    db = await get_db_manager()

    if agrupar_por not in ("categoria", "producto", "dia"):
        agrupar_por = "categoria"

    # Query base con filtro de fecha
    fecha_filtro = f"v.fecha >= DATE_SUB(NOW(), INTERVAL {periodo_dias} DAY)"

    if agrupar_por == "categoria":
        query = f"""
            SELECT
                p.categoria as grupo,
                COUNT(DISTINCT v.id) as num_ventas,
                COUNT(dv.id) as items_vendidos,
                SUM(dv.cantidad) as unidades,
                SUM(dv.subtotal) as total_ventas
            FROM ventas v
            JOIN detalle_ventas dv ON v.id = dv.venta_id
            JOIN productos p ON dv.producto_id = p.id
            WHERE {fecha_filtro}
            GROUP BY p.categoria
            ORDER BY total_ventas DESC
        """
        label = "Categoría"

    elif agrupar_por == "producto":
        query = f"""
            SELECT
                CONCAT(p.marca, ' ', p.nombre) as grupo,
                COUNT(DISTINCT v.id) as num_ventas,
                SUM(dv.cantidad) as unidades,
                SUM(dv.subtotal) as total_ventas
            FROM ventas v
            JOIN detalle_ventas dv ON v.id = dv.venta_id
            JOIN productos p ON dv.producto_id = p.id
            WHERE {fecha_filtro}
            GROUP BY p.id, p.marca, p.nombre
            ORDER BY total_ventas DESC
            LIMIT 20
        """
        label = "Producto"

    else:  # dia
        query = f"""
            SELECT
                DATE(v.fecha) as grupo,
                COUNT(DISTINCT v.id) as num_ventas,
                COUNT(dv.id) as items_vendidos,
                SUM(dv.subtotal) as total_ventas
            FROM ventas v
            JOIN detalle_ventas dv ON v.id = dv.venta_id
            WHERE {fecha_filtro}
            GROUP BY DATE(v.fecha)
            ORDER BY grupo DESC
        """
        label = "Día"

    resultados = await db.execute(query)

    if not resultados:
        return f"📭 No hay ventas en los últimos {periodo_dias} días."

    lineas = [f"📊 **Estadísticas de ventas (últimos {periodo_dias} días) por {label}**:\n"]

    total_general = 0
    for r in resultados:
        grupo = r['grupo'] or 'Sin categoría'
        if agrupar_por == "dia" and hasattr(grupo, 'strftime'):
            grupo = grupo.strftime("%Y-%m-%d")

        total_general += r['total_ventas'] or 0
        lineas.append(
            f"  📌 **{grupo}**: {r['num_ventas']} ventas, "
            f"{r.get('unidades', r.get('items_vendidos', 0))} unid., "
            f"${r['total_ventas']:,.0f}"
        )

    lineas.append(f"\n💰 **Total período**: ${total_general:,.0f}")

    return "\n".join(lineas)