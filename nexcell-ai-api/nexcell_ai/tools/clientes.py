"""
Tools de clientes: buscar_cliente, crear_cliente.
"""
import logging
from typing import Optional

from nexcell_ai.database import get_db_manager

logger = logging.getLogger(__name__)


async def buscar_cliente(
    dni: Optional[str] = None,
    nombre: Optional[str] = None,
    email: Optional[str] = None,
    telefono: Optional[str] = None
) -> str:
    """
    Busca un cliente existente por DNI (exacto), nombre (parcial), email o teléfono.
    Al menos un parámetro es requerido.
    """
    if not any([dni, nombre, email, telefono]):
        return "❌ Debe proporcionar al menos un criterio: dni, nombre, email o telefono."

    db = await get_db_manager()

    condiciones = ["activo = 1"]
    params = {}

    if dni:
        condiciones.append("dni = :dni")
        params["dni"] = dni

    if nombre:
        condiciones.append("(LOWER(nombre) LIKE :nombre OR LOWER(apellido) LIKE :nombre)")
        params["nombre"] = f"%{nombre.lower()}%"

    if email:
        condiciones.append("email = :email")
        params["email"] = email

    if telefono:
        condiciones.append("telefono = :telefono")
        params["telefono"] = telefono

    where_clause = " AND ".join(condiciones)

    query = f"""
        SELECT dni, nombre, apellido, email, telefono, calle, altura, ciudad, provincia, fecha_nacimiento, fecha_registro
        FROM clientes
        WHERE {where_clause}
        ORDER BY
            CASE WHEN dni = :dni_exacto THEN 0 ELSE 1 END,
            nombre
        LIMIT 10
    """
    if dni:
        params["dni_exacto"] = dni

    resultados = await db.execute(query, params)

    if not resultados:
        criterios = []
        if dni: criterios.append(f"DNI={dni}")
        if nombre: criterios.append(f"nombre~'{nombre}'")
        if email: criterios.append(f"email={email}")
        if telefono: criterios.append(f"tel={telefono}")
        return f"🔍 No se encontró cliente con: {', '.join(criterios)}."

    if len(resultados) == 1:
        c = resultados[0]
        direccion = ", ".join(filter(None, [
            c.get('calle'), c.get('altura'), c.get('ciudad'), c.get('provincia')
        ]))
        return (
            f"✅ **Cliente encontrado**:\n"
            f"   🆔 DNI: {c['dni']}\n"
            f"   👤 Nombre: {c['nombre']} {c['apellido']}\n"
            f"   📧 Email: {c['email'] or 'N/A'}\n"
            f"   📱 Tel: {c['telefono'] or 'N/A'}\n"
            f"   📍 Dir: {direccion or 'N/A'}\n"
            f"   📅 Registro: {c['fecha_registro'] or 'N/A'}"
        )

    lineas = [f"👥 **{len(resultados)} cliente(s) encontrado(s)**:\n"]
    for c in resultados:
        lineas.append(
            f"  • **{c['nombre']} {c['apellido']}** (DNI: {c['dni']}) "
            f"- 📧 {c['email'] or 'N/A'} - 📱 {c['telefono'] or 'N/A'}"
        )
    return "\n".join(lineas)


async def crear_cliente(
    dni: str,
    nombre: str,
    apellido: str,
    email: Optional[str] = None,
    telefono: Optional[str] = None,
    calle: Optional[str] = None,
    altura: Optional[str] = None,
    ciudad: Optional[str] = None,
    provincia: Optional[str] = None,
    fecha_nacimiento: Optional[str] = None
) -> str:
    """
    Registra un nuevo cliente. DNI debe ser único.
    Retorna confirmación o error.
    """
    db = await get_db_manager()

    # Verificar si ya existe
    existente = await db.execute_one("SELECT dni FROM clientes WHERE dni = :dni", {"dni": dni})
    if existente:
        return f"❌ Ya existe un cliente con DNI {dni}."

    # Insertar
    query = """
        INSERT INTO clientes (dni, nombre, apellido, email, telefono, calle, altura, ciudad, provincia, fecha_nacimiento, fecha_registro, activo)
        VALUES (:dni, :nombre, :apellido, :email, :telefono, :calle, :altura, :ciudad, :provincia, :fecha_nacimiento, CURRENT_DATE, 1)
    """

    params = {
        "dni": dni,
        "nombre": nombre,
        "apellido": apellido,
        "email": email,
        "telefono": telefono,
        "calle": calle,
        "altura": altura,
        "ciudad": ciudad,
        "provincia": provincia,
        "fecha_nacimiento": fecha_nacimiento,
    }

    try:
        await db.execute_update(query, params)
        return f"✅ Cliente **{nombre} {apellido}** (DNI: {dni}) registrado correctamente."
    except Exception:
        logger.exception("Error al registrar cliente")
        return "❌ Error interno al registrar el cliente."