"""
Corre las evaluaciones del asistente contra el modelo REAL (consume tokens de Groq).

Uso (desde la carpeta nexcell-ai-api, con el venv activado y GROQ_API_KEY en el .env):
    py -m evals.run_evals                  # todos los casos, una vez cada uno
    py -m evals.run_evals --repeat 3       # cada caso 3 veces (el modelo no es determinista)
    py -m evals.run_evals --solo venta_completa
    py -m evals.run_evals --lista          # solo muestra los casos

Cada caso usa una base SQLite temporal con datos de ejemplo: tu MySQL no se toca.
"""
import argparse
import asyncio
import json
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path
from typing import Callable, List, Optional

import nexcell_ai.database as database
from openai import RateLimitError
from nexcell_ai.agent import AgenteNexcell
from nexcell_ai.tenants import Tenant, TenantConfig, hash_api_key
from nexcell_ai.tools import TOOL_NAMES

from evals.casos import CASOS
from evals.datos import crear_base
from evals.evaluar import Caso, Corrida, evaluar

CARPETA_RESULTADOS = Path(__file__).parent / "resultados"


def tenant_de_evaluacion() -> Tenant:
    config = TenantConfig(id="evaluacion", nombre="Evaluacion", api_key_hash_env="X", tools=list(TOOL_NAMES))
    return Tenant(config=config, api_key_hash=hash_api_key("no-se-usa"))


async def ejecutar_caso(caso: Caso, fabrica_agente: Optional[Callable[[], AgenteNexcell]] = None) -> dict:
    """Ejecuta un caso sobre una base nueva y devuelve el resultado con sus fallos."""
    fabrica_agente = fabrica_agente or AgenteNexcell
    corrida = Corrida()
    fallos_base: List[str] = []

    with tempfile.TemporaryDirectory() as carpeta:
        ruta = Path(carpeta) / "eval.db"
        crear_base(ruta)
        manager = database.DatabaseManager(database.DBConfig(dialect="sqlite", database=str(ruta)))
        await manager.connect()
        anterior = database.db_manager
        database.db_manager = manager
        try:
            agente = fabrica_agente()

            original_tool = agente._ejecutar_tool

            async def espiar_tool(nombre, argumentos, tenant):
                corrida.tools.append(nombre)
                return await original_tool(nombre, argumentos, tenant)

            agente._ejecutar_tool = espiar_tool

            original_create = agente.client.chat.completions.create

            async def espiar_llm(**kwargs):
                try:
                    respuesta = await original_create(**kwargs)
                except RateLimitError:
                    # El agente puede tragarse este error y responder un aviso: se anota aparte
                    corrida.limite_groq = True
                    raise
                corrida.llamadas_llm += 1
                corrida.tokens += getattr(getattr(respuesta, "usage", None), "total_tokens", 0) or 0
                return respuesta

            agente.client.chat.completions.create = espiar_llm

            tenant = tenant_de_evaluacion()
            inicio = time.monotonic()
            try:
                for mensaje in caso.mensajes:
                    corrida.respuesta = await agente.procesar_mensaje(mensaje, tenant, "evaluacion")
            except Exception as e:  # el modelo caído, límite de Groq, etc.
                corrida.error = f"{type(e).__name__}: {str(e)[:200]}"
            corrida.segundos = time.monotonic() - inicio

            if caso.verificar and not corrida.error:
                problema = await caso.verificar(manager)
                if problema:
                    fallos_base.append(f"base de datos: {problema}")
        finally:
            database.db_manager = anterior
            await manager.disconnect()

    fallos = evaluar(caso, corrida) + fallos_base
    return {
        "caso": caso.id,
        "ok": not fallos,
        "limite_groq": corrida.limite_groq or bool(corrida.error and "RateLimitError" in corrida.error),
        "fallos": fallos,
        "tools": corrida.tools,
        "llamadas_llm": corrida.llamadas_llm,
        "tokens": corrida.tokens,
        "segundos": round(corrida.segundos, 2),
        "respuesta": corrida.respuesta,
    }


async def correr(casos: List[Caso], repeticiones: int, pausa: float,
                 fabrica_agente: Optional[Callable[[], AgenteNexcell]] = None) -> List[dict]:
    resultados = []
    for caso in casos:
        corridas = []
        for _ in range(repeticiones):
            corridas.append(await ejecutar_caso(caso, fabrica_agente))
            if corridas[-1]["limite_groq"]:
                break
            if pausa:
                await asyncio.sleep(pausa)
        if corridas[-1]["limite_groq"]:
            print(f"\nPARADO  Groq alcanzó su límite de uso en el caso '{caso.id}'. "
                  f"Esto NO es un fallo del chatbot: faltan {len(casos) - len(resultados)} caso(s) por correr.")
            print("        Probá más tarde, con --repeat 1 o con --solo para gastar menos pedidos.\n")
            resultados.append({"caso": caso.id, "descripcion": caso.descripcion, "pasadas": 0,
                               "total": repeticiones, "corridas": corridas, "interrumpido": True})
            return resultados
        pasadas = sum(c["ok"] for c in corridas)
        resultados.append({"caso": caso.id, "descripcion": caso.descripcion, "pasadas": pasadas,
                           "total": repeticiones, "corridas": corridas})
        _imprimir_caso(resultados[-1])
    return resultados


def _imprimir_caso(r: dict) -> None:
    estado = "PASA " if r["pasadas"] == r["total"] else ("FALLA" if r["pasadas"] == 0 else "MIXTO")
    ultima = r["corridas"][-1]
    print(f"{estado}  {r['caso']:<26} {r['pasadas']}/{r['total']}  "
          f"({ultima['llamadas_llm']} llamadas, {ultima['segundos']}s, {ultima['tokens']} tokens)")
    if r["pasadas"] != r["total"]:
        vistos = set()
        for c in r["corridas"]:
            for f in c["fallos"]:
                if f not in vistos:
                    vistos.add(f)
                    print(f"        - {f}")
        mala = next(c for c in r["corridas"] if not c["ok"])
        print(f"        tools usadas: {mala['tools'] or 'ninguna'}")
        print(f"        respuesta: {mala['respuesta'][:160]!r}")


def _resumen(resultados: List[dict]) -> int:
    if any(r.get("interrumpido") for r in resultados):
        resultados = [r for r in resultados if not r.get("interrumpido")]
        print("\n(La corrida se interrumpió por el límite de Groq: el resumen cubre solo los casos que llegaron a correr.)")
    corridas = [c for r in resultados for c in r["corridas"]]
    ok = sum(c["ok"] for c in corridas)
    print("\n" + "=" * 60)
    print(f"Corridas que pasaron: {ok}/{len(corridas)} ({100 * ok // max(1, len(corridas))}%)")
    print(f"Casos sin fallos en ninguna repetición: {sum(r['pasadas'] == r['total'] for r in resultados)}/{len(resultados)}")
    print(f"Promedio: {sum(c['llamadas_llm'] for c in corridas) / max(1, len(corridas)):.1f} llamadas al modelo, "
          f"{sum(c['tokens'] for c in corridas) // max(1, len(corridas))} tokens por caso")
    return 0 if ok == len(corridas) else 1


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Evaluaciones del asistente de Nexcell")
    parser.add_argument("--repeat", type=int, default=1, help="veces que se corre cada caso")
    parser.add_argument("--solo", help="id de un caso, o varios separados por coma (ej: venta_completa,crear_cliente)")
    parser.add_argument("--pausa", type=float, default=1.0, help="segundos de espera entre corridas (límites de Groq)")
    parser.add_argument("--lista", action="store_true", help="solo mostrar los casos")
    args = parser.parse_args(argv)

    pedidos = [p.strip() for p in args.solo.split(",")] if args.solo else []
    desconocidos = [p for p in pedidos if p not in {c.id for c in CASOS}]
    if desconocidos:
        print(f"No existe el caso '{desconocidos[0]}'. Casos: {', '.join(c.id for c in CASOS)}")
        return 2
    casos = [c for c in CASOS if not pedidos or c.id in pedidos]
    if args.lista:
        for c in casos:
            print(f"{c.id:<26} {c.descripcion}")
        return 0

    try:
        from dotenv import load_dotenv
        load_dotenv()
    except ImportError:
        pass

    print(f"Ejecutando {len(casos)} caso(s) x {args.repeat} contra el modelo real...")
    print(f"Gasto estimado: unos {round(len(casos) * args.repeat * 2.3)} pedidos a Groq (tu límite diario es chico: revisalo en console.groq.com).\n")
    resultados = asyncio.run(correr(casos, args.repeat, args.pausa))

    CARPETA_RESULTADOS.mkdir(exist_ok=True)
    archivo = CARPETA_RESULTADOS / f"{datetime.now():%Y%m%d-%H%M%S}.json"
    archivo.write_text(json.dumps(resultados, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nDetalle guardado en {archivo}")
    return _resumen(resultados)


if __name__ == "__main__":
    sys.exit(main())
