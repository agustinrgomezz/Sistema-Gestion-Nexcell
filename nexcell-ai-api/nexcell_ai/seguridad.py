"""Autenticación por API key y límite de pedidos por tenant."""
import time
from collections import defaultdict, deque
from typing import Callable, Deque, Dict, Optional, Tuple

from fastapi import Header, HTTPException

from nexcell_ai.tenants import Tenant, get_registro


class LimitadorTasa:
    """Ventana deslizante en memoria. Válido para una sola instancia del servicio."""

    def __init__(self, reloj: Callable[[], float] = time.monotonic):
        self._reloj = reloj
        self._pedidos: Dict[str, Deque[float]] = defaultdict(deque)

    def permitir(self, clave: str, maximo: int, ventana: int) -> Tuple[bool, int]:
        """Devuelve (permitido, segundos_para_reintentar)."""
        ahora = self._reloj()
        cola = self._pedidos[clave]
        while cola and ahora - cola[0] >= ventana:
            cola.popleft()
        if len(cola) >= maximo:
            return False, max(1, int(ventana - (ahora - cola[0])) + 1)
        cola.append(ahora)
        return True, 0


_limitador: Optional[LimitadorTasa] = None


def get_limitador() -> LimitadorTasa:
    global _limitador
    if _limitador is None:
        _limitador = LimitadorTasa()
    return _limitador


async def tenant_actual(x_api_key: Optional[str] = Header(None, alias="X-API-Key")) -> Tenant:
    """Dependency: exige X-API-Key válida y aplica el límite de pedidos del tenant."""
    tenant = get_registro().autenticar(x_api_key)
    if tenant is None:
        raise HTTPException(
            status_code=401,
            detail="API key inválida o ausente",
            headers={"WWW-Authenticate": "ApiKey"},
        )
    ok, espera = get_limitador().permitir(
        tenant.id, tenant.rate_limit.requests, tenant.rate_limit.window_seconds
    )
    if not ok:
        raise HTTPException(
            status_code=429,
            detail="Demasiados pedidos, intentá de nuevo en unos segundos",
            headers={"Retry-After": str(espera)},
        )
    return tenant
