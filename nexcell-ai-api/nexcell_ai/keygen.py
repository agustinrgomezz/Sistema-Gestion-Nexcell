"""Genera una API key nueva y su hash.  Uso:  py -m nexcell_ai.keygen"""
import secrets

from nexcell_ai.tenants import hash_api_key


def main() -> None:
    api_key = "nxc_" + secrets.token_urlsafe(32)
    print("API key (entregala al cliente; se muestra UNA sola vez, no se guarda en ningún lado):")
    print(f"  {api_key}")
    print()
    print("Hash (esto sí va en el .env del servidor):")
    print(f"  NEXCELL_API_KEY_HASH={hash_api_key(api_key)}")


if __name__ == "__main__":
    main()
