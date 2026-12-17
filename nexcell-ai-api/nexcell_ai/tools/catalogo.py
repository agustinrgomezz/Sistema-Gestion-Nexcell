"""
Tools de catálogo: consultar_stock, buscar_productos, obtener_categorias.
Todas usan el DatabaseManager global async.
"""
import json
from typing import Optional

from nexcell_ai.database import get_db_manager


async def consultar_stock(nombre_producto: str) -> str:
    """
    Consulta stock y precio de UN producto específico por nombre exacto o parcial.
    Retorna string formateado para el LLM.
    """
    db = await get_db_manager()

    # Buscar por nombre (case-insensitive, partial match)
    query = """
        SELECT id, marca, nombre, precio, stock, categoria, descripcion
        FROM productos
        WHERE nombre LIKE :nombre AND estado = 1
        ORDER BY
            CASE WHEN LOWER(nombre) = LOWER(:nombre_exacto) THEN 0 ELSE 1 END,
            nombre
        LIMIT 5
    """

    resultados = await db.execute(query, {
        "nombre": f"%{nombre_producto}%",
        "nombre_exacto": nombre_producto
    })

    if not resultados:
        return f"❌ No existe ningún producto que coincida con: '{nombre_producto}'."

    if len(resultados) == 1:
        p = resultados[0]
        return (
            f"{'✅' if p['stock'] > 0 else '❌'} **{p['marca']} {p['nombre']}** (ID: {p['id']})\n"
            f"   💰 Precio: ${p['precio']:,.0f}\n"
            f"   📦 Stock: {p['stock']} unidades" + ("" if p['stock'] > 0 else " (SIN STOCK)") + "\n"
            f"   🏷️ Categoría: {p['categoria'] or 'N/A'}\n"
            f"   📝 {p['descripcion'] or 'Sin descripción'}"
        )

    # Múltiples resultados - listar resumido
    lineas = [f"🔍 Encontré {len(resultados)} productos para '{nombre_producto}':\n"]
    for p in resultados:
        lineas.append(
            f"  • **{p['marca']} {p['nombre']}** (ID: {p['id']}) - ${p['precio']:,.0f} (Stock: {p['stock']})"
        )
    return "\n".join(lineas)


async def buscar_productos(
    categoria: Optional[str] = None,
    marca: Optional[str] = None,
    precio_min: Optional[float] = None,
    precio_max: Optional[float] = None,
    texto: Optional[str] = None,
    solo_con_stock: bool = True,
    limite: int = 10
) -> str:
    """
    Búsqueda flexible de productos con múltiples filtros.
    Retorna string formateado para el LLM.
    """
    db = await get_db_manager()

    condiciones = ["estado = 1"]
    params = {"limite": max(1, min(int(limite), 50))}

    if solo_con_stock:
        condiciones.append("stock > 0")

    if categoria:
        condiciones.append("categoria = :categoria")
        params["categoria"] = categoria

    if marca:
        condiciones.append("marca = :marca")
        params["marca"] = marca

    if precio_min is not None:
        condiciones.append("precio >= :precio_min")
        params["precio_min"] = precio_min

    if precio_max is not None:
        condiciones.append("precio <= :precio_max")
        params["precio_max"] = precio_max

    if texto:
        condiciones.append("(LOWER(nombre) LIKE :texto OR LOWER(descripcion) LIKE :texto)")
        params["texto"] = f"%{texto.lower()}%"

    where_clause = " AND ".join(condiciones)

    query = f"""
        SELECT id, marca, nombre, precio, stock, categoria, descripcion
        FROM productos
        WHERE {where_clause}
        ORDER BY
            CASE WHEN stock > 0 THEN 0 ELSE 1 END,
            precio ASC
        LIMIT :limite
    """

    resultados = await db.execute(query, params)

    if not resultados and solo_con_stock:
        # Puede que el producto exista pero esté agotado: se lo decimos al modelo
        # en vez de dejarlo reintentando búsquedas que siempre dan vacío.
        sin_filtro_stock = " AND ".join(c for c in condiciones if c != "stock > 0")
        agotados = await db.execute(
            query.replace(where_clause, sin_filtro_stock), params
        )
        if agotados:
            lineas = [
                "⚠️ No hay stock de lo que se buscó. Existen estos productos, pero están "
                f"SIN STOCK ({len(agotados)}):\n"
            ]
            for p in agotados:
                lineas.append(
                    f"  ❌ **{p['marca']} {p['nombre']}** (ID: {p['id']}) "
                    f"| ${p['precio']:,.0f} | Stock: {p['stock']} (SIN STOCK)"
                )
            return "\n".join(lineas)

    if not resultados:
        filtros = []
        if categoria: filtros.append(f"categoría={categoria}")
        if marca: filtros.append(f"marca={marca}")
        if precio_min: filtros.append(f"precio>={precio_min}")
        if precio_max: filtros.append(f"precio<={precio_max}")
        if texto: filtros.append(f"texto='{texto}'")
        filtro_str = ", ".join(filtros) if filtros else "sin filtros"
        return f"🔍 No se encontraron productos con: {filtro_str}."

    # Formatear resultados
    lineas = [f"🛍️ **{len(resultados)} producto(s) encontrado(s)**:\n"]
    for p in resultados:
        stock_icon = "✅" if p['stock'] > 0 else "❌"
        lineas.append(
            f"  {stock_icon} **{p['marca']} {p['nombre']}** (ID: {p['id']})\n"
            f"      💰 ${p['precio']:,.0f} | 📦 Stock: {p['stock']} | 🏷️ {p['categoria'] or 'N/A'}"
        )

    return "\n".join(lineas)


async def obtener_categorias() -> str:
    """
    Obtiene todas las categorías con conteo de productos y stock total.
    """
    db = await get_db_manager()

    query = """
        SELECT
            categoria,
            COUNT(*) as total_productos,
            SUM(CASE WHEN stock > 0 THEN 1 ELSE 0 END) as con_stock,
            SUM(stock) as stock_total,
            MIN(precio) as precio_min,
            MAX(precio) as precio_max
        FROM productos
        WHERE estado = 1 AND categoria IS NOT NULL
        GROUP BY categoria
        ORDER BY total_productos DESC
    """

    resultados = await db.execute(query)

    if not resultados:
        return "📭 No hay categorías registradas."

    lineas = ["🏷️ **Categorías disponibles**:\n"]
    for c in resultados:
        lineas.append(
            f"  • **{c['categoria']}**: {c['total_productos']} productos "
            f"({c['con_stock']} con stock) | Stock total: {c['stock_total'] or 0} | "
            f"Rango: ${c['precio_min']:,.0f} - ${c['precio_max']:,.0f}"
        )

    return "\n".join(lineas)