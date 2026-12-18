"""
Tools de ventas: crear_venta (transacción atómica), consultar_historial_cliente, obtener_estadisticas_ventas.
"""
import logging
from datetime import datetime, timedelta
from typing import Optional, List, Dict, Any

from sqlalchemy import text

from nexcell_ai.database import get_db_manager
from nexcell_ai.webhooks import notify_n8n_venta_creada

logger = logging.getLogger(__name__)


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
        # Agrupar items repetidos para validar el stock sobre la cantidad total
        cantidades: Dict[int, int] = {}
        for item in items:
            producto_id = item.get("producto_id")
            cantidad = item.get("cantidad")
            if type(producto_id) is not int or type(cantidad) is not int or cantidad <= 0:
                raise ValueError(f"Item inválido: {item}")
            cantidades[producto_id] = cantidades.get(producto_id, 0) + cantidad

        # SQLite (tests) no soporta FOR UPDATE
        lock = "" if db.config.dialect == "sqlite" else " FOR UPDATE"
        ahora = datetime.now()

        # session() hace commit al salir, o rollback si hay una excepción
        async with db.session() as session:
            items_validados = []
            total_venta = 0.0

            # Orden fijo por id para reducir el riesgo de deadlocks
            for producto_id, cantidad in sorted(cantidades.items()):
                prod = await session.execute(
                    text("SELECT id, nombre, precio, stock FROM productos WHERE id = :id AND estado = 1" + lock),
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

            venta_result = await session.execute(
                text("INSERT INTO ventas (cliente_dni, usuario_id, total, fecha) VALUES (:dni, :uid, :total, :fecha)"),
                {"dni": cliente_dni, "uid": usuario_id, "total": total_venta, "fecha": ahora}
            )
            venta_id = venta_result.lastrowid

            for item in items_validados:
                await session.execute(
                    text("INSERT INTO detalle_ventas (venta_id, producto_id, cantidad, subtotal) VALUES (:vid, :pid, :cant, :sub)"),
                    {"vid": venta_id, "pid": item["producto_id"], "cant": item["cantidad"], "sub": item["subtotal"]}
                )

                actualizado = await session.execute(
                    text("UPDATE productos SET stock = stock - :cant, fecha_modificacion = :fecha "
                         "WHERE id = :pid AND stock >= :cant"),
                    {"cant": item["cantidad"], "pid": item["producto_id"], "fecha": ahora}
                )
                if actualizado.rowcount != 1:
                    raise ValueError(f"Stock insuficiente para '{item['producto_nombre']}'.")

        # La venta ya está confirmada: un fallo del aviso no debe reportarla como error
        try:
            await notify_n8n_venta_creada({
                "venta_id": venta_id,
                "cliente_dni": cliente_dni,
                "cliente_nombre": f"{cliente['nombre']} {cliente['apellido']}",
                "total": float(total_venta),
                "items": [
                    {
                        "producto_id": i["producto_id"],
                        "nombre": i["producto_nombre"],
                        "cantidad": i["cantidad"],
                        "precio_unitario": float(i["precio_unitario"]),
                        "subtotal": float(i["subtotal"]),
                    }
                    for i in items_validados
                ],
                "usuario_id": usuario_id,
            })
        except Exception:
            logger.exception("No se pudo notificar la venta a n8n")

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
    except Exception:
        logger.exception("Error al procesar venta")
        return "❌ Error interno al procesar la venta. No se registró ningún cambio."


async def consultar_historial_cliente(cliente_dni: str, limite: int = 10) -> str:
    """
    Obtiene historial de compras de un cliente.
    """
    db = await get_db_manager()
    limite = max(1, min(int(limite), 50))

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

    # El valor llega del LLM: se convierte a entero, se acota y se pasa como parámetro
    try:
        periodo_dias = max(1, min(int(periodo_dias), 3650))
    except (TypeError, ValueError):
        return "❌ El período debe ser un número de días."
    fecha_filtro = "v.fecha >= :desde"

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

    resultados = await db.execute(query, {"desde": datetime.now() - timedelta(days=periodo_dias)})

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