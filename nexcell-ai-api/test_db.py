"""
Script de prueba para verificar BD y tools.
Uso: python test_db.py
"""
import asyncio
import os
import sys

# Cargar .env si existe
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

# Agregar path para imports
sys.path.insert(0, os.path.dirname(__file__))

from nexcell_ai.database import DatabaseManager, DBConfig
from nexcell_ai.tools.catalogo import consultar_stock, buscar_productos, obtener_categorias
from nexcell_ai.tools.ventas import consultar_historial_cliente, obtener_estadisticas_ventas
from nexcell_ai.tools.clientes import buscar_cliente, crear_cliente


async def test_database():
    """Test conexión y queries básicas."""
    print("🔌 Probando conexión a BD...")

    config = DBConfig.from_env()
    db = DatabaseManager(config)

    try:
        await db.connect()
        print(f"✅ Conectado a {config.dialect}://{config.host}:{config.port}/{config.database}")

        # Test health check
        healthy = await db.health_check()
        print(f"🏥 Health check: {'OK' if healthy else 'FAIL'}")

        # Test queries básicas
        total = await db.execute_scalar("SELECT COUNT(*) FROM productos WHERE estado = 1")
        print(f"📦 Total productos (estado=1): {total}")

        con_stock = await db.execute_scalar("SELECT COUNT(*) FROM productos WHERE estado = 1 AND stock > 0")
        print(f"📦 Productos con stock: {con_stock}")

        # Test table info
        columns = await db.get_table_info("productos")
        print(f"📋 Columnas productos: {[c['name'] for c in columns]}")

        return True

    except Exception as e:
        print(f"❌ Error BD: {e}")
        return False
    finally:
        await db.disconnect()


async def test_tools_catalogo():
    """Test tools de catálogo."""
    print("\n🛍️ Probando tools de catálogo...")

    try:
        # Consultar stock específico
        result = await consultar_stock("iPhone 15 Pro Max")
        print(f"📱 consultar_stock('iPhone 15 Pro Max'):\n{result[:200]}...")

        # Buscar productos con filtros
        result = await buscar_productos(categoria="Smartphone", precio_max=500000, limite=5)
        print(f"🔍 buscar_productos(categoria=Smartphone, precio_max=500000):\n{result[:200]}...")

        # Categorías
        result = await obtener_categorias()
        print(f"🏷️ obtener_categorias():\n{result}")

        return True
    except Exception as e:
        print(f"❌ Error tools catálogo: {e}")
        import traceback
        traceback.print_exc()
        return False


async def test_tools_clientes():
    """Test tools de clientes."""
    print("\n👥 Probando tools de clientes...")

    try:
        # Buscar cliente existente (del backup.sql)
        result = await buscar_cliente(dni="29876543")
        print(f"🔍 buscar_cliente(dni=29876543):\n{result}")

        # Crear cliente de prueba
        dni_test = "99999999"
        result = await crear_cliente(
            dni=dni_test,
            nombre="Test",
            apellido="Usuario",
            email="test@ejemplo.com",
            telefono="1111111111",
        )
        print(f"➕ crear_cliente: {result}")

        return True
    except Exception as e:
        print(f"❌ Error tools clientes: {e}")
        import traceback
        traceback.print_exc()
        return False


async def test_tools_ventas():
    """Test tools de ventas."""
    print("\n💰 Probando tools de ventas...")

    try:
        # Estadísticas
        result = await obtener_estadisticas_ventas(periodo_dias=30, agrupar_por="categoria")
        print(f"📊 obtener_estadisticas_ventas:\n{result}")

        # Historial cliente (usar DNI del backup)
        result = await consultar_historial_cliente(cliente_dni="29876543", limite=5)
        print(f"📋 consultar_historial_cliente:\n{result}")

        return True
    except Exception as e:
        print(f"❌ Error tools ventas: {e}")
        import traceback
        traceback.print_exc()
        return False


async def main():
    """Ejecuta todos los tests."""
    print("=" * 50)
    print("🧪 TESTS NEXCELL AI AGENT v2")
    print("=" * 50)

    # Verificar variables de entorno críticas
    required = ["GROQ_API_KEY", "DB_PASS"]
    missing = [v for v in required if not os.getenv(v)]
    if missing:
        print(f"⚠️ Variables de entorno faltantes: {missing}")
        print("   Copia .env.example a .env y completa los valores")
        return

    all_ok = True
    all_ok &= await test_database()
    all_ok &= await test_tools_catalogo()
    all_ok &= await test_tools_clientes()
    all_ok &= await test_tools_ventas()

    print("\n" + "=" * 50)
    if all_ok:
        print("✅ TODOS LOS TESTS PASARON")
    else:
        print("❌ ALGUNOS TESTS FALLARON")
    print("=" * 50)


if __name__ == "__main__":
    asyncio.run(main())