"""Genera una API key nueva y su hash.

Uso:
  py -m nexcell_ai.keygen                                    (tenant nexcell)
  py -m nexcell_ai.keygen NEXCELL_ESCRITORIO_API_KEY_HASH    (otro tenant: nombre de su variable)
"""
import re
import secrets
import sys

from nexcell_ai.tenants import hash_api_key

VARIABLE_POR_DEFECTO = "NEXCELL_API_KEY_HASH"


def main() -> None:
    variable = sys.argv[1] if len(sys.argv) > 1 else VARIABLE_POR_DEFECTO
    if not re.fullmatch(r"[A-Z][A-Z0-9_]*", variable):
        raise SystemExit("El nombre de la variable debe estar en MAYUSCULAS_Y_GUIONES_BAJOS.")
    api_key = "nxc_" + secrets.token_urlsafe(32)
    print("API key (entregala al cliente; se muestra UNA sola vez, no se guarda en ningún lado):")
    print(f"  {api_key}")
    print()
    print("Hash (esto sí va en el .env del servidor):")
    print(f"  {variable}={hash_api_key(api_key)}")


if __name__ == "__main__":
    main()
