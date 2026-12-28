"""
Agente Nexcell unificado - Async nativo con Function Calling.
Combina lo mejor de agente.py (contexto) + agente_llm.py (tools).
"""
import json
import logging
import os
from collections import OrderedDict
from typing import Any, Dict, List, Optional, Tuple

from openai import AsyncOpenAI

from nexcell_ai import historial
from nexcell_ai.database import get_db_manager
from nexcell_ai.tenants import Tenant
from nexcell_ai.tools import TODAS_LAS_TOOLS, TOOL_FUNCTIONS, TOOL_NAMES

logger = logging.getLogger(__name__)

MAX_RONDAS_TOOLS = 5
AVISO_SIN_TOOLS = (
    "Ya no podés usar herramientas. Respondé ahora con la información que ya tenés; "
    "si no alcanza, decile al usuario qué te faltó."
)
MENSAJE_RESPUESTA_VACIA = "No pude armar una respuesta. ¿Podés reformular la pregunta?"
MAX_CONVERSACIONES = 1000  # tope en memoria; al superarlo se descarta la menos usada


class AgenteNexcell:
    """
    Agente de ventas con Function Calling para Nexcell.
    - Async nativo compatible con FastAPI
    - Historial por (tenant, conversation_id): un tenant nunca ve el de otro
    - Limpieza automatica de historial (max 20 mensajes)
    - Health check de BD y LLM
    """

    def __init__(
        self,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        model: Optional[str] = None,
        system_prompt: Optional[str] = None,
    ):
        self.api_key = api_key or os.getenv("GROQ_API_KEY")
        self.base_url = base_url or "https://api.groq.com/openai/v1"
        self.model = model or os.getenv("LLM_MODEL", "openai/gpt-oss-120b")

        if not self.api_key:
            raise ValueError("GROQ_API_KEY es obligatorio")

        self.client = AsyncOpenAI(api_key=self.api_key, base_url=self.base_url)

        # Historiales por (tenant_id, conversation_id), en memoria (Iteración 4: persistirlos)
        self._conversations: "OrderedDict[Tuple[str, str], List[Dict[str, Any]]]" = OrderedDict()

        # Prompt sistema por defecto
        self.default_system_prompt = system_prompt or (
            "Eres el asistente virtual de ventas de Nexcell, un e-commerce de tecnología. "
            "Tu objetivo es ayudar a los clientes a encontrar productos, consultar stock, "
            "registrar ventas y gestionar clientes. "
            "\n\n"
            "REGLAS IMPORTANTES:\n"
            "1. NO tienes el inventario en memoria. Para stock/precios DEBES usar tools.\n"
            "2. Para registrar una venta USA 'crear_venta' (valida stock y actualiza BD).\n"
            "3. Antes de crear venta, verifica cliente con 'buscar_cliente' o créalo con 'crear_cliente'.\n"
            "4. Para búsquedas generales usa 'buscar_productos' con filtros.\n"
            "5. Para stock exacto de un modelo usa 'consultar_stock'. "
            "Si una herramienta no devuelve resultados, NO repitas la misma búsqueda con otras palabras: "
            "informa que no hay.\n"
            "6. Para reportes usa 'obtener_estadisticas_ventas' o 'consultar_historial_cliente'.\n"
            "7. Sé conciso, profesional y útil. Usa formato claro con emojis.\n"
            "8. Si no sabes algo, di que no lo sabes y usa la tool apropiada.\n"
            "9. Para 'crear_venta' usa el ID numérico (campo 'ID') que figura en los resultados de "
            "'consultar_stock' o 'buscar_productos'. NUNCA inventes un ID: si no lo tienes, búscalo primero.\n"
            "10. Si faltan datos para una venta (cliente, producto o cantidad), pídelos antes de usar 'crear_venta'."
        )

    def _get_history(self, tenant: Tenant, conversation_id: str) -> List[Dict[str, Any]]:
        """Obtiene el historial de (tenant, conversation_id), o arma uno nuevo (sin guardarlo)."""
        clave = (tenant.id, conversation_id)
        if clave in self._conversations:
            self._conversations.move_to_end(clave)
            return self._conversations[clave]
        return [{"role": "system", "content": tenant.system_prompt or self.default_system_prompt}]

    def _guardar(self, tenant: Tenant, conversation_id: str, history: List[Dict[str, Any]]) -> None:
        clave = (tenant.id, conversation_id)
        self._conversations[clave] = history
        self._conversations.move_to_end(clave)
        while len(self._conversations) > MAX_CONVERSACIONES:
            self._conversations.popitem(last=False)

    @staticmethod
    def _tools_del_tenant(tenant: Tenant) -> List[Dict[str, Any]]:
        return [t for t in TODAS_LAS_TOOLS if t["function"]["name"] in tenant.tools]

    def _clean_message(self, message: Any) -> Dict[str, Any]:
        """Convierte la respuesta del LLM a un mensaje con solo los campos que acepta Groq."""
        cleaned: Dict[str, Any] = {"role": "assistant", "content": message.content or ""}
        if message.tool_calls:
            cleaned["tool_calls"] = [
                {
                    "id": tc.id,
                    "type": "function",
                    "function": {"name": tc.function.name, "arguments": tc.function.arguments},
                }
                for tc in message.tool_calls
            ]
        return cleaned

    def _trim_history(self, history: List[Dict[str, Any]], max_messages: int = 20) -> List[Dict[str, Any]]:
        """
        Mantiene el system prompt y los turnos más recientes.
        Siempre corta en un mensaje 'user', para no separar una tool de su llamada.
        """
        if len(history) <= max_messages + 1:  # +1 por system
            return history

        usuarios = [i for i, m in enumerate(history) if m["role"] == "user"]
        if not usuarios:
            return history[:1]
        limite = len(history) - max_messages
        inicio = next((i for i in usuarios if i >= limite), usuarios[-1])
        return [history[0]] + history[inicio:]

    async def _ejecutar_tool(self, nombre: str, argumentos: str, tenant: Tenant) -> str:
        """Ejecuta una tool y siempre devuelve un texto como resultado."""
        if nombre not in TOOL_NAMES:
            logger.warning(f"Tool desconocida: {nombre}")
            return f"Error: la herramienta '{nombre}' no existe."
        if nombre not in tenant.tools:
            logger.warning(f"Tool no permitida para el tenant {tenant.id}: {nombre}")
            return f"Error: la herramienta '{nombre}' no está disponible."
        try:
            args = json.loads(argumentos or "{}")
            # Los modelos mandan null en los opcionales que no usan: se descartan
            args = {k: v for k, v in args.items() if v is not None}
            logger.info(f"🔧 Ejecutando tool: {nombre}")
            return await TOOL_FUNCTIONS[nombre](**args)
        except (json.JSONDecodeError, TypeError) as e:
            logger.error(f"Argumentos inválidos para {nombre}: {e}")
            return "Error: argumentos inválidos."
        except Exception:
            logger.exception(f"Error ejecutando {nombre}")
            return "Error interno ejecutando la herramienta."

    async def procesar_mensaje(
        self,
        mensaje: str,
        tenant: Tenant,
        conversation_id: str,
        usuario_id: Optional[int] = None,
    ) -> str:
        """
        Procesa un mensaje y retorna la respuesta del agente.
        Con usuario_id, la conversación se guarda en la base y se puede retomar tras un reinicio.
        Permite varias rondas de function calling (ej: buscar cliente y luego vender).
        Si el LLM falla antes de ejecutar tools, la excepción se propaga.
        """
        db = None
        if usuario_id is not None:
            db = await get_db_manager()
            if (tenant.id, conversation_id) not in self._conversations:
                # Conversación que no está en memoria (la API se reinició): se retoma desde la base
                previos = await historial.cargar_mensajes(db, tenant.id, conversation_id)
                if previos:
                    sistema = {"role": "system", "content": tenant.system_prompt or self.default_system_prompt}
                    self._guardar(tenant, conversation_id, [sistema] + previos)

        # Se trabaja sobre una copia: si algo falla, el historial no queda a medias
        history = list(self._get_history(tenant, conversation_id))
        mensaje_usuario = {"role": "user", "content": mensaje}
        history.append(mensaje_usuario)
        history = self._trim_history(history)
        ejecuto_tools = False
        tools = self._tools_del_tenant(tenant)

        try:
            for ronda in range(MAX_RONDAS_TOOLS + 1):
                opciones: Dict[str, Any] = {}
                mensajes = history
                if tools and ronda < MAX_RONDAS_TOOLS:
                    opciones["tools"] = tools
                    opciones["tool_choice"] = "auto"
                elif tools:
                    # Última vuelta: no se ofrecen tools (con tool_choice="none" el modelo a veces
                    # igual intenta usar una y Groq rechaza el pedido) y se le pide que responda.
                    mensajes = history + [{"role": "system", "content": AVISO_SIN_TOOLS}]
                response = await self.client.chat.completions.create(
                    model=self.model,
                    messages=mensajes,
                    temperature=0.6,
                    max_tokens=800,
                    **opciones
                )
                message = response.choices[0].message
                history.append(self._clean_message(message))

                if not tools or not message.tool_calls or ronda == MAX_RONDAS_TOOLS:
                    history[-1].pop("tool_calls", None)
                    break

                for tool_call in message.tool_calls:
                    ejecuto_tools = True
                    resultado = await self._ejecutar_tool(
                        tool_call.function.name, tool_call.function.arguments, tenant
                    )
                    history.append({
                        "role": "tool",
                        "tool_call_id": tool_call.id,
                        "name": tool_call.function.name,
                        "content": resultado
                    })

            if not (history[-1].get("content") or "").strip():
                # A veces el modelo termina con texto vacío: se le pide una vez más sin tools
                logger.warning("El modelo devolvió una respuesta vacía; se reintenta una vez")
                response = await self.client.chat.completions.create(
                    model=self.model,
                    messages=history[:-1] + [{"role": "system", "content": AVISO_SIN_TOOLS}],
                    temperature=0.6,
                    max_tokens=800,
                )
                texto = (response.choices[0].message.content or "").strip()
                history[-1] = {"role": "assistant", "content": texto or MENSAJE_RESPUESTA_VACIA}
        except Exception:
            if not ejecuto_tools:
                raise
            # Ya hubo operaciones: se conservan en el historial para no repetirlas
            logger.exception("Fallo del LLM después de ejecutar tools")
            aviso = ("⚠️ Se ejecutaron operaciones pero no pude generar la respuesta. "
                     "Verificá el resultado antes de repetir el pedido.")
            history.append({"role": "assistant", "content": aviso})

        if db is not None:
            # Solo los mensajes de este turno: desde la pregunta del usuario en adelante
            inicio = next(i for i in range(len(history) - 1, -1, -1) if history[i] is mensaje_usuario)
            await historial.guardar_turno(db, tenant.id, conversation_id, usuario_id, history[inicio:])

        self._guardar(tenant, conversation_id, self._trim_history(history))
        return history[-1]["content"]

    def limpiar_historial(self, tenant: Tenant, conversation_id: str) -> bool:
        """Limpia el historial de una conversación del tenant."""
        return self._conversations.pop((tenant.id, conversation_id), None) is not None

    def obtener_historial(self, tenant: Tenant, conversation_id: str) -> List[Dict[str, Any]]:
        """Retorna el historial actual del tenant (sin el system prompt)."""
        history = self._conversations.get((tenant.id, conversation_id), [])
        return history[1:] if history else []  # Excluir system prompt

    async def health_check_llm(self) -> bool:
        """Verifica el LLM. Consume tokens: no usar en healthchecks periódicos."""
        try:
            await self.client.chat.completions.create(
                model=self.model,
                messages=[{"role": "user", "content": "ping"}],
                max_tokens=5
            )
            return True
        except Exception:
            logger.exception("Health check LLM falló")
            return False


# Instancia global para compatibilidad (se usa en routes.py)
agente_global: Optional[AgenteNexcell] = None


async def get_agente() -> AgenteNexcell:
    """Dependency para FastAPI - retorna agente global."""
    global agente_global
    if agente_global is None:
        agente_global = AgenteNexcell()
    return agente_global