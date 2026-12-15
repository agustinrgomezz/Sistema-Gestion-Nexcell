"""
Registro centralizado de todas las tools disponibles para el LLM.
Importa y expone: TODAS_LAS_TOOLS (lista OpenAI) + TOOL_FUNCTIONS (mapa nombre -> función async)
"""
from nexcell_ai.tools.catalogo import (
    consultar_stock,
    buscar_productos,
    obtener_categorias,
)
from nexcell_ai.tools.clientes import (
    buscar_cliente,
    crear_cliente,
)
from nexcell_ai.tools.ventas import (
    crear_venta,
    consultar_historial_cliente,
    obtener_estadisticas_ventas,
)

# Definiciones OpenAI Function Calling (type: function)
TODAS_LAS_TOOLS = [
    # 📦 CATÁLOGO
    {
        "type": "function",
        "function": {
            "name": "consultar_stock",
            "description": "Consulta el stock y precio exacto de UN producto específico por nombre.",
            "parameters": {
                "type": "object",
                "properties": {
                    "nombre_producto": {
                        "type": "string",
                        "description": "Nombre exacto o parcial del producto (ej: 'iPhone 15 Pro Max', 'AirPods')."
                    }
                },
                "required": ["nombre_producto"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "buscar_productos",
            "description": "Búsqueda flexible de productos con múltiples filtros: categoría, marca, rango de precio, texto libre. Útil para 'busco algo...' o 'qué tienen de...'.",
            "parameters": {
                "type": "object",
                "properties": {
                    "categoria": {"type": "string", "description": "Filtrar por categoría (Smartphone, Auricular, Accesorio, Parlante, SmartWatch)"},
                    "marca": {"type": "string", "description": "Filtrar por marca (Apple, Samsung, Xiaomi, Motorola, JBL)"},
                    "precio_min": {"type": "number", "description": "Precio mínimo en pesos"},
                    "precio_max": {"type": "number", "description": "Precio máximo en pesos"},
                    "texto": {"type": "string", "description": "Búsqueda libre en nombre/descripción"},
                    "solo_con_stock": {"type": "boolean", "description": "Solo productos con stock > 0 (default: true)"},
                    "limite": {"type": "integer", "description": "Máximo resultados (default: 10, max: 50)"}
                },
                "required": []
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "obtener_categorias",
            "description": "Obtiene todas las categorías disponibles con conteo de productos por categoría.",
            "parameters": {
                "type": "object",
                "properties": {},
                "required": []
            }
        }
    },
    # 👥 CLIENTES
    {
        "type": "function",
        "function": {
            "name": "buscar_cliente",
            "description": "Busca un cliente existente por DNI, nombre, email o teléfono. Útil antes de crear una venta.",
            "parameters": {
                "type": "object",
                "properties": {
                    "dni": {"type": "string", "description": "DNI del cliente (búsqueda exacta)"},
                    "nombre": {"type": "string", "description": "Nombre o apellido parcial"},
                    "email": {"type": "string", "description": "Email del cliente"},
                    "telefono": {"type": "string", "description": "Teléfono del cliente"}
                },
                "required": []
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "crear_cliente",
            "description": "Registra un nuevo cliente en la base de datos. Requiere DNI único.",
            "parameters": {
                "type": "object",
                "properties": {
                    "dni": {"type": "string", "description": "DNI único del cliente (obligatorio)"},
                    "nombre": {"type": "string", "description": "Nombre del cliente (obligatorio)"},
                    "apellido": {"type": "string", "description": "Apellido del cliente (obligatorio)"},
                    "email": {"type": "string", "description": "Email del cliente"},
                    "telefono": {"type": "string", "description": "Teléfono del cliente"},
                    "calle": {"type": "string", "description": "Calle/dirección"},
                    "altura": {"type": "string", "description": "Número/altura"},
                    "ciudad": {"type": "string", "description": "Ciudad"},
                    "provincia": {"type": "string", "description": "Provincia"},
                    "fecha_nacimiento": {"type": "string", "description": "Fecha nacimiento YYYY-MM-DD"}
                },
                "required": ["dni", "nombre", "apellido"]
            }
        }
    },
    # 💰 VENTAS
    {
        "type": "function",
        "function": {
            "name": "crear_venta",
            "description": "Registra una venta completa (valida stock, crea venta + detalle_ventas, actualiza stock). Transacción atómica.",
            "parameters": {
                "type": "object",
                "properties": {
                    "cliente_dni": {"type": "string", "description": "DNI del cliente (debe existir)"},
                    "items": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "producto_id": {"type": "integer", "description": "ID del producto (obligatorio)"},
                                "cantidad": {"type": "integer", "description": "Cantidad a vender (obligatorio)"}
                            },
                            "required": ["producto_id", "cantidad"]
                        },
                        "description": "Lista de items a vender",
                        "minItems": 1
                    },
                    "usuario_id": {"type": "integer", "description": "ID del vendedor/usuario (opcional)"}
                },
                "required": ["cliente_dni", "items"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "consultar_historial_cliente",
            "description": "Obtiene el historial de compras de un cliente por DNI.",
            "parameters": {
                "type": "object",
                "properties": {
                    "cliente_dni": {"type": "string", "description": "DNI del cliente"},
                    "limite": {"type": "integer", "description": "Máximo ventas a retornar (default: 10)"}
                },
                "required": ["cliente_dni"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "obtener_estadisticas_ventas",
            "description": "Obtiene estadísticas de ventas agrupadas por categoría, producto o día. Útil para reportes.",
            "parameters": {
                "type": "object",
                "properties": {
                    "periodo_dias": {"type": "integer", "description": "Período en días hacia atrás (default: 30)"},
                    "agrupar_por": {"type": "string", "enum": ["categoria", "producto", "dia"], "description": "Agrupación: categoria, producto, dia (default: categoria)"}
                },
                "required": []
            }
        }
    },
]

# Mapa nombre -> función async para despacho dinámico
def _permitir_null_en_opcionales(tools):
    """
    Los modelos suelen mandar null en los parámetros opcionales que no usan, y Groq rechaza
    el pedido completo (error 400) si el esquema dice solo 'string'. Se declara que aceptan null.
    """
    for tool in tools:
        params = tool["function"]["parameters"]
        obligatorios = set(params.get("required", []))
        for nombre, spec in params.get("properties", {}).items():
            if nombre not in obligatorios and isinstance(spec.get("type"), str):
                spec["type"] = [spec["type"], "null"]


_permitir_null_en_opcionales(TODAS_LAS_TOOLS)

TOOL_FUNCTIONS = {
    "consultar_stock": consultar_stock,
    "buscar_productos": buscar_productos,
    "obtener_categorias": obtener_categorias,
    "buscar_cliente": buscar_cliente,
    "crear_cliente": crear_cliente,
    "crear_venta": crear_venta,
    "consultar_historial_cliente": consultar_historial_cliente,
    "obtener_estadisticas_ventas": obtener_estadisticas_ventas,
}

# Lista de nombres para validación rápida
TOOL_NAMES = list(TOOL_FUNCTIONS.keys())