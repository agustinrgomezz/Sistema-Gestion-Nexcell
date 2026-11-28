"""
Agente Nexcell unificado - Async nativo con Function Calling.
Combina lo mejor de agente.py (contexto) + agente_llm.py (tools).
"""
import json
import logging
import os
from typing import Any, Dict, List, Optional

from openai import AsyncOpenAI

from nexcell_ai.database import get_db_manager
from nexcell_ai.tools import TODAS_LAS_TOOLS, TOOL_FUNCTIONS, TOOL_NAMES

logger = logging.getLogger(__name__)


class AgenteNexcell:
    """
    Agente de ventas con Function Calling para Nexcell.
    - Async nativo compatible con FastAPI
    - Historial por conversation_id (header X-Conversation-ID)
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

        # Historiales por conversation_id (en memoria, para Iteración 3 pasar a BD/Redis)
        self._conversations: Dict[str, List[Dict[str, Any]]] = {}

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
            "5. Para stock exacto de un modelo usa 'consultar_stock'.\n"
            "6. Para reportes usa 'obtener_estadisticas_ventas' o 'consultar_historial_cliente'.\n"
            "7. Sé conciso, profesional y útil. Usa formato claro con emojis.\n"
            "8. Si no sabes algo, di que no lo sabes y usa la tool apropiada."
        )

    def _get_history(self, conversation_id: str) -> List[Dict[str, Any]]:
        """Obtiene o crea historial para conversation_id."""
        if conversation_id not in self._conversations:
            self._conversations[conversation_id] = [
                {"role": "system", "content": self.default_system_prompt}
            ]
        return self._conversations[conversation_id]

    def _clean_message(self, message: Dict[str, Any]) -> Dict[str, Any]:
        """Limpia campos no soportados por Groq (audio, annotations, etc.)."""
        # Solo mantener campos estándar de OpenAI chat completion
        allowed_keys = {"role", "content", "tool_calls", "tool_call_id", "name"}
        cleaned = {k: v for k, v in message.items() if k in allowed_keys}

        # Si tiene tool_calls, limpiar cada uno
        if "tool_calls" in cleaned and cleaned["tool_calls"]:
            for tc in cleaned["tool_calls"]:
                if isinstance(tc, dict):
                    # tool_call solo permite: id, type, function
                    tc_allowed = {"id", "type", "function"}
                    tc_cleaned = {k: v for k, v in tc.items() if k in tc_allowed}
                    if "function" in tc_cleaned and isinstance(tc_cleaned["function"], dict):
                        # function solo permite: name, arguments
                        func_allowed = {"name", "arguments"}
                        tc_cleaned["function"] = {k: v for k, v in tc_cleaned["function"].items() if k in func_allowed}
                    # Reemplazar en la lista
                    idx = cleaned["tool_calls"].index(tc)
                    cleaned["tool_calls"][idx] = tc_cleaned
        return cleaned

    def _trim_history(self, history: List[Dict[str, Any]], max_messages: int = 20) -> List[Dict[str, Any]]:
        """Mantiene system prompt + últimos N mensajes (pares user/assistant)."""
        if len(history) <= max_messages + 1:  # +1 por system
            return history

        system_msg = history[0]
        recent = history[-(max_messages):]
        return [system_msg] + recent

    async def procesar_mensaje(
        self,
        mensaje: str,
        conversation_id: str = "default"
    ) -> str:
        """
        Procesa un mensaje del usuario y retorna la respuesta del agente.
        Maneja function calling automáticamente.
        """
        history = self._get_history(conversation_id)
        history.append({"role": "user", "content": mensaje})
        history = self._trim_history(history)
        self._conversations[conversation_id] = history

        try:
            # Primera llamada al LLM con tools
            response = await self.client.chat.completions.create(
                model=self.model,
                messages=history,
                tools=TODAS_LAS_TOOLS,
                tool_choice="auto",
                temperature=0.6,
                max_tokens=800
            )

            message = response.choices[0].message
            # Limpiar mensaje antes de guardar en historial
            cleaned_message = self._clean_message(message.model_dump())
            history.append(cleaned_message)
            self._conversations[conversation_id] = history

            # Si hay tool calls, ejecutarlos
            if message.tool_calls:
                for tool_call in message.tool_calls:
                    tool_name = tool_call.function.name
                    if tool_name not in TOOL_NAMES:
                        logger.warning(f"Tool desconocida: {tool_name}")
                        continue

                    try:
                        args = json.loads(tool_call.function.arguments)
                        logger.info(f"🔧 Ejecutando tool: {tool_name}({args})")

                        # Ejecutar función async
                        func = TOOL_FUNCTIONS[tool_name]
                        result = await func(**args)

                        logger.info(f"✅ Tool {tool_name} completada")

                        history.append({
                            "role": "tool",
                            "tool_call_id": tool_call.id,
                            "name": tool_name,
                            "content": result
                        })

                    except json.JSONDecodeError as e:
                        logger.error(f"Error parseando args de {tool_name}: {e}")
                        history.append({
                            "role": "tool",
                            "tool_call_id": tool_call.id,
                            "name": tool_name,
                            "content": f"Error: argumentos inválidos - {e}"
                        })
                    except Exception as e:
                        logger.error(f"Error ejecutando {tool_name}: {e}")
                        history.append({
                            "role": "tool",
                            "tool_call_id": tool_call.id,
                            "name": tool_name,
                            "content": f"Error ejecutando tool: {e}"
                        })

                # Segunda llamada para respuesta final con resultados de tools
                self._conversations[conversation_id] = self._trim_history(history)

                final_response = await self.client.chat.completions.create(
                    model=self.model,
                    messages=history,
                    temperature=0.6,
                    max_tokens=800
                )

                final_message = final_response.choices[0].message.content or ""
                # Limpiar respuesta final
                history.append(self._clean_message({"role": "assistant", "content": final_message}))
                self._conversations[conversation_id] = self._trim_history(history)

                return final_message

            else:
                # Respuesta directa sin tools
                content = message.content or ""
                history[-1] = self._clean_message({"role": "assistant", "content": content})
                self._conversations[conversation_id] = self._trim_history(history)
                return content

        except Exception as e:
            logger.error(f"Error en agente: {e}", exc_info=True)
            return f"❌ Error procesando tu mensaje: {str(e)}"

    def limpiar_historial(self, conversation_id: str) -> bool:
        """Limpia el historial de una conversación específica."""
        if conversation_id in self._conversations:
            del self._conversations[conversation_id]
            return True
        return False

    def obtener_historial(self, conversation_id: str) -> List[Dict[str, Any]]:
        """Retorna el historial actual (sin el system prompt)."""
        history = self._conversations.get(conversation_id, [])
        return history[1:] if history else []  # Excluir system prompt

    async def health_check(self) -> Dict[str, Any]:
        """Verifica salud de BD y LLM."""
        results = {"database": False, "llm": False, "model": self.model}

        # Check BD
        try:
            db = await get_db_manager()
            results["database"] = await db.health_check()
        except Exception as e:
            logger.error(f"Health check DB falló: {e}")
            results["database_error"] = str(e)

        # Check LLM (simple request)
        try:
            await self.client.chat.completions.create(
                model=self.model,
                messages=[{"role": "user", "content": "ping"}],
                max_tokens=5
            )
            results["llm"] = True
        except Exception as e:
            logger.error(f"Health check LLM falló: {e}")
            results["llm_error"] = str(e)

        results["healthy"] = results["database"] and results["llm"]
        return results


# Instancia global para compatibilidad (se usa en routes.py)
agente_global: Optional[AgenteNexcell] = None


async def get_agente() -> AgenteNexcell:
    """Dependency para FastAPI - retorna agente global."""
    global agente_global
    if agente_global is None:
        agente_global = AgenteNexcell()
    return agente_global