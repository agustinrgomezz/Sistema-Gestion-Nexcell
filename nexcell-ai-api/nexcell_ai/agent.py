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

from nexcell_ai.conversaciones import AlmacenConversaciones, get_almacen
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
MAX_MENSAJES_CARGADOS = 60  # al retomar una conversación guardada, se leen los últimos N mensajes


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
        almacen: Optional[AlmacenConversaciones] = None,
    ):
        self.api_key = api_key or os.getenv("GROQ_API_KEY")
        self.base_url = base_url or "https://api.groq.com/openai/v1"
        self.model = model or os.getenv("LLM_MODEL", "openai/gpt-oss-120b")

        if not self.api_key:
            raise ValueError("GROQ_API_KEY es obligatorio")

        self.client = AsyncOpenAI(api_key=self.api_key, base_url=self.base_url)

        # Si hay almacén, la base de datos es la fuente de verdad y la memoria queda como
        # caché de respaldo (por si la base falla). Sin almacén, todo vive en memoria.
        self.almacen = almacen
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

    def _mensaje_sistema(self, tenant: Tenant) -> Dict[str, Any]:
        return {"role": "system", "content": tenant.system_prompt or self.default_system_prompt}

    def _get_history(self, tenant: Tenant, conversation_id: str) -> List[Dict[str, Any]]:
        """Historial en memoria de (tenant, conversation_id), o uno nuevo (sin guardarlo)."""
        clave = (tenant.id, conversation_id)
        if clave in self._conversations:
            self._conversations.move_to_end(clave)
            return self._conversations[clave]
        return [self._mensaje_sistema(tenant)]

    async def _historial_inicial(self, tenant: Tenant, conversation_id: str) -> List[Dict[str, Any]]:
        """Historial para atender un pedido: primero la base de datos, y si no hay, la memoria."""
        if self.almacen is not None:
            try:
                previos = await self.almacen.cargar(tenant.id, conversation_id, MAX_MENSAJES_CARGADOS)
                if previos:
                    return self._trim_history([self._mensaje_sistema(tenant)] + previos)
            except Exception:
                logger.exception("No se pudo leer la conversación de la base; se usa la memoria")
        return self._get_history(tenant, conversation_id)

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
    ) -> str:
        """
        Procesa un mensaje y retorna la respuesta del agente.
        Permite varias rondas de function calling (ej: buscar cliente y luego vender).
        Si el LLM falla antes de ejecutar tools, la excepción se propaga.
        """
        # Se trabaja sobre una copia: si algo falla, el historial no queda a medias
        history = list(await self._historial_inicial(tenant, conversation_id))
        history.append({"role": "user", "content": mensaje})
        history = self._trim_history(history)
        inicio_turno = len(history) - 1  # desde acá son los mensajes nuevos de este turno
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

        self._guardar(tenant, conversation_id, self._trim_history(history))
        if self.almacen is not None:
            try:
                await self.almacen.agregar(tenant.id, conversation_id, history[inicio_turno:])
            except Exception:
                # La respuesta ya está lista: un fallo de la base no debe perderla
                logger.exception("No se pudo guardar la conversación en la base de datos")
        return history[-1]["content"]

    async def limpiar_historial(self, tenant: Tenant, conversation_id: str) -> bool:
        """Borra una conversación del tenant (memoria y base de datos)."""
        en_memoria = self._conversations.pop((tenant.id, conversation_id), None) is not None
        en_bd = False
        if self.almacen is not None:
            # Si falla, se deja propagar: no hay que decir "borrada" si los datos siguen en la base
            en_bd = await self.almacen.eliminar(tenant.id, conversation_id)
        return en_memoria or en_bd

    async def obtener_historial(self, tenant: Tenant, conversation_id: str) -> List[Dict[str, Any]]:
        """Mensajes de la conversación (sin el system prompt). Con base de datos: la transcripción completa."""
        if self.almacen is not None:
            try:
                guardados = await self.almacen.cargar(tenant.id, conversation_id, 500)
                if guardados:
                    return guardados
            except Exception:
                logger.exception("No se pudo leer la conversación de la base; se usa la memoria")
        history = self._conversations.get((tenant.id, conversation_id), [])
        return history[1:] if history else []  # Excluir system prompt

    async def listar_conversaciones(self, tenant: Tenant, limite: int = 50) -> List[Dict[str, Any]]:
        """Conversaciones del tenant, las más recientes primero."""
        if self.almacen is not None:
            return await self.almacen.listar(tenant.id, limite)
        propias = [(cid, h) for (tid, cid), h in self._conversations.items() if tid == tenant.id]
        return [{"conversation_id": cid, "creada_en": None, "actualizada_en": None, "mensajes": len(h) - 1}
                for cid, h in reversed(propias)][:limite]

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
        agente_global = AgenteNexcell(almacen=get_almacen())
    return agente_global