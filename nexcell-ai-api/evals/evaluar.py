"""Lógica de puntaje de las evaluaciones (sin llamar al modelo: se puede testear sola)."""
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Awaitable, Callable, List, Optional

Verificador = Callable[..., Awaitable[Optional[str]]]


@dataclass(frozen=True)
class Caso:
    """Un caso de prueba: qué se le dice al asistente y qué se espera de él."""
    id: str
    descripcion: str
    mensajes: List[str]
    tools_esperadas: List[str] = field(default_factory=list)   # "a|b" = cualquiera de las dos
    tools_prohibidas: List[str] = field(default_factory=list)  # "*" = ninguna herramienta
    contiene: List[str] = field(default_factory=list)          # "a|b" = cualquiera de las dos
    no_contiene: List[str] = field(default_factory=list)
    max_llamadas_llm: int = 4
    verificar: Optional[Verificador] = None                    # chequeo sobre la base de datos


@dataclass
class Corrida:
    """Lo que pasó al ejecutar un caso."""
    tools: List[str] = field(default_factory=list)
    respuesta: str = ""
    llamadas_llm: int = 0
    tokens: int = 0
    segundos: float = 0.0
    error: Optional[str] = None
    limite_groq: bool = False  # Groq cortó por límite de uso: no es un fallo del chatbot


def normalizar(texto: str) -> str:
    """Minúsculas y sin tildes, para comparar sin que importen mayúsculas ni acentos."""
    sin_tildes = unicodedata.normalize("NFD", texto.lower())
    return "".join(c for c in sin_tildes if unicodedata.category(c) != "Mn")


_SEPARADOR_DE_MILES = re.compile(r"(?<=\d)[.,\s\u202f\u00a0](?=\d{3}(?!\d))")


def sin_separadores(texto: str) -> str:
    """'1.200.000', '1,200,000' y '1 200 000' (con espacio fino) pasan a '1200000'."""
    return _SEPARADOR_DE_MILES.sub("", texto)


def _alguna_aparece(texto_normalizado: str, patron: str) -> bool:
    texto_numerico = sin_separadores(texto_normalizado)
    for opcion in patron.split("|"):
        opcion = normalizar(opcion)
        if opcion in texto_normalizado or sin_separadores(opcion) in texto_numerico:
            return True
    return False


def evaluar(caso: Caso, corrida: Corrida) -> List[str]:
    """Devuelve la lista de fallos (vacía si el caso pasó)."""
    if corrida.error:
        return [f"error al ejecutar: {corrida.error}"]

    fallos: List[str] = []
    usadas = set(corrida.tools)

    for patron in caso.tools_esperadas:
        if not usadas & set(patron.split("|")):
            fallos.append(f"no usó la herramienta esperada: {patron}")

    for prohibida in caso.tools_prohibidas:
        if prohibida == "*":
            if usadas:
                fallos.append(f"no debía usar herramientas y usó: {', '.join(sorted(usadas))}")
        elif prohibida in usadas:
            fallos.append(f"usó una herramienta prohibida: {prohibida}")

    texto = normalizar(corrida.respuesta)
    for patron in caso.contiene:
        if not _alguna_aparece(texto, patron):
            fallos.append(f"la respuesta no menciona: {patron}")
    for patron in caso.no_contiene:
        if _alguna_aparece(texto, patron):
            fallos.append(f"la respuesta menciona algo que no debía: {patron}")

    if corrida.llamadas_llm > caso.max_llamadas_llm:
        fallos.append(f"dio demasiadas vueltas: {corrida.llamadas_llm} llamadas al modelo (máx. {caso.max_llamadas_llm})")
    return fallos
