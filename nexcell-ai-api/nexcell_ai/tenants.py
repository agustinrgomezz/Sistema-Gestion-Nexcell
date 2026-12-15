"""
Tenants: configuración por cliente (YAML sin secretos) y autenticación por API key.

El YAML solo guarda el *nombre* de la variable de entorno que contiene el hash
SHA-256 de la API key. La key en sí nunca se guarda: solo se compara su hash.
"""
import hashlib
import hmac
import os
import re
from pathlib import Path
from typing import Dict, List, Optional

import yaml
from pydantic import BaseModel, Field, ValidationError

from nexcell_ai.tools import TOOL_NAMES

DIRECTORIO_POR_DEFECTO = Path(__file__).resolve().parent.parent / "config" / "tenants"
_HASH_SHA256 = re.compile(r"^[0-9a-f]{64}$")


class RateLimit(BaseModel):
    requests: int = Field(60, ge=1)
    window_seconds: int = Field(60, ge=1)


class TenantConfig(BaseModel):
    id: str = Field(..., pattern=r"^[a-z0-9_-]{1,32}$")
    nombre: str
    api_key_hash_env: str = Field(..., min_length=1)
    rate_limit: RateLimit = RateLimit()
    tools: List[str] = []
    system_prompt: Optional[str] = None


class Tenant(BaseModel):
    """Configuración ya validada, con el hash de la key resuelto desde el entorno."""
    config: TenantConfig
    api_key_hash: str

    @property
    def id(self) -> str:
        return self.config.id

    @property
    def nombre(self) -> str:
        return self.config.nombre

    @property
    def tools(self) -> frozenset:
        return frozenset(self.config.tools)

    @property
    def system_prompt(self) -> Optional[str]:
        return self.config.system_prompt

    @property
    def rate_limit(self) -> RateLimit:
        return self.config.rate_limit


def hash_api_key(api_key: str) -> str:
    return hashlib.sha256(api_key.encode("utf-8")).hexdigest()


class RegistroTenants:
    def __init__(self, tenants: List[Tenant]):
        self._tenants: Dict[str, Tenant] = {}
        hashes = set()
        for tenant in tenants:
            if tenant.id in self._tenants:
                raise ValueError(f"Tenant duplicado: '{tenant.id}'")
            if tenant.api_key_hash in hashes:
                raise ValueError(f"Dos tenants comparten la misma API key (tenant '{tenant.id}')")
            hashes.add(tenant.api_key_hash)
            self._tenants[tenant.id] = tenant
        if not self._tenants:
            raise ValueError("No hay ningún tenant configurado")

    def __len__(self) -> int:
        return len(self._tenants)

    def obtener(self, tenant_id: str) -> Optional[Tenant]:
        return self._tenants.get(tenant_id)

    def autenticar(self, api_key: Optional[str]) -> Optional[Tenant]:
        """Devuelve el tenant dueño de la key, o None. Compara hashes en tiempo constante."""
        if not api_key:
            return None
        recibido = hash_api_key(api_key)
        encontrado = None
        for tenant in self._tenants.values():  # sin corte anticipado
            if hmac.compare_digest(recibido, tenant.api_key_hash):
                encontrado = tenant
        return encontrado


def _cargar_archivo(ruta: Path) -> Tenant:
    try:
        datos = yaml.safe_load(ruta.read_text(encoding="utf-8")) or {}
        config = TenantConfig(**datos)
    except (yaml.YAMLError, ValidationError, TypeError) as e:
        raise ValueError(f"Configuración inválida en {ruta.name}: {e}") from e

    desconocidas = sorted(set(config.tools) - set(TOOL_NAMES))
    if desconocidas:
        raise ValueError(f"{ruta.name}: herramientas inexistentes: {', '.join(desconocidas)}")

    valor = (os.getenv(config.api_key_hash_env) or "").strip().lower()
    if not valor:
        raise ValueError(
            f"{ruta.name}: falta la variable de entorno {config.api_key_hash_env} "
            "(generala con: py -m nexcell_ai.keygen)"
        )
    if not _HASH_SHA256.match(valor):
        raise ValueError(
            f"{ruta.name}: {config.api_key_hash_env} debe ser un hash SHA-256 en hexadecimal (64 caracteres)"
        )
    return Tenant(config=config, api_key_hash=valor)


def cargar_tenants(directorio: Optional[Path] = None) -> RegistroTenants:
    directorio = Path(directorio or os.getenv("NEXCELL_TENANTS_DIR") or DIRECTORIO_POR_DEFECTO)
    archivos = sorted(directorio.glob("*.yaml")) + sorted(directorio.glob("*.yml"))
    if not archivos:
        raise ValueError(f"No hay archivos .yaml de tenants en {directorio}")
    return RegistroTenants([_cargar_archivo(a) for a in archivos])


_registro: Optional[RegistroTenants] = None


def get_registro() -> RegistroTenants:
    global _registro
    if _registro is None:
        _registro = cargar_tenants()
    return _registro
