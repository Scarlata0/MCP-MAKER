"""Doctor: ejecuta los SMOKE_TESTS de cada web para detectar funciones rotas.

Uso: python -m mcp_maker.doctor [site]

Para cada función de `SMOKE_TESTS` la llama con sus argumentos de ejemplo usando el perfil de la
web y clasifica el resultado:

- OK: no lanza excepción y devuelve algo no vacío.
- SESION: sesión caducada (`SESSION_EXPIRED`); hay que volver a iniciar sesión, no es un fallo
  del módulo.
- ANTIBOT: la web muestra un reto antibot (`ANTIBOT`); no es un fallo del módulo y MCP-MAKER no
  lo elude (regla 7): avisar al usuario.
- VACIO: no falla pero no devuelve nada; probablemente cambió la web.
- ROTA: lanza una excepción; probablemente cambió la web → regrabar la tarea y regenerar.
- INVALIDO: el módulo no se puede cargar o no cumple el contrato.

Código de salida: 0 si todo está OK, 2 si solo hay sesiones caducadas o retos antibot (acción
del usuario, no del código), 1 en cualquier otro caso.
Las funciones de escritura nunca se ejecutan.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from types import ModuleType
from typing import Any

from mcp_maker import paths
from mcp_maker.runtime import (
    ANTIBOT as ANTIBOT_PREFIX,
    SESSION_EXPIRED,
    BrowserPool,
    RateLimiter,
    ThrottledContext,
    begin_call,
    error_message,
    merge_settings,
    public_functions,
)

OK, SESSION, EMPTY, BROKEN, INVALID = "OK", "SESION", "VACIO", "ROTA", "INVALIDO"
ANTIBOT = "ANTIBOT"
DEFAULT_TIMEOUT_S = 60.0


@dataclass
class Result:
    site: str
    function: str  # "-" si el problema es del módulo entero
    status: str
    detail: str = ""
    seconds: float = 0.0


def _is_empty(value: Any) -> bool:
    return value is None or (isinstance(value, (str, list, dict, tuple, set)) and len(value) == 0)


def _summary(value: Any) -> str:
    if isinstance(value, (list, tuple)):
        return f"{len(value)} elementos"
    if isinstance(value, dict):
        keys = ", ".join(list(value)[:5])
        return f"dict con {len(value)} campos ({keys})"
    text = str(value)
    return text if len(text) <= 60 else text[:57] + "..."


async def check_module(
    module: ModuleType,
    get_context: Callable[[ModuleType], Any],
    timeout_s: float = DEFAULT_TIMEOUT_S,
    settings: dict[str, Any] | None = None,
) -> list[Result]:
    """Ejecuta los SMOKE_TESTS de un módulo ya validado, con los ajustes del usuario."""
    site = module.SITE
    try:
        effective = merge_settings(module, settings)
    except ValueError as e:
        return [Result(site, "-", INVALID, f"config.toml: {e}")]
    try:
        ctx = await get_context(module)
    except Exception as e:
        return [Result(site, "-", BROKEN, f"no se pudo abrir el navegador: {error_message(e)}")]

    funcs = public_functions(module)
    limiter = RateLimiter(module.MIN_INTERVAL_S)
    ctx = ThrottledContext(ctx, limiter, effective)  # intervalo también entre peticiones internas
    results: list[Result] = []
    for fname, kwargs in module.SMOKE_TESTS.items():
        await begin_call(limiter)
        started = time.monotonic()
        try:
            value = await asyncio.wait_for(funcs[fname](ctx, **kwargs), timeout_s)
        except asyncio.TimeoutError:
            results.append(Result(site, fname, BROKEN, f"sin respuesta en {timeout_s:.0f}s",
                                  time.monotonic() - started))
            continue
        except Exception as e:
            msg = error_message(e)
            if msg.startswith(SESSION_EXPIRED):
                status = SESSION
            elif msg.startswith(ANTIBOT_PREFIX):
                status = ANTIBOT
            else:
                status = BROKEN
            results.append(Result(site, fname, status, msg, time.monotonic() - started))
            continue
        elapsed = time.monotonic() - started
        if _is_empty(value):
            results.append(Result(site, fname, EMPTY, "devolvió un resultado vacío", elapsed))
        else:
            results.append(Result(site, fname, OK, _summary(value), elapsed))
    return results


def untested_functions(module: ModuleType) -> list[str]:
    """Funciones de lectura sin entrada en SMOKE_TESTS (el doctor no puede vigilarlas)."""
    return sorted(
        f for f in public_functions(module)
        if f not in module.SMOKE_TESTS and f not in module.WRITE_TOOLS
    )


def exit_code(results: list[Result]) -> int:
    statuses = {r.status for r in results}
    if statuses <= {OK}:
        return 0
    if statuses <= {OK, SESSION, ANTIBOT}:
        return 2
    return 1


def print_report(results: list[Result], untested: dict[str, list[str]], out=sys.stdout) -> None:
    current = None
    for r in results:
        if r.site != current:
            current = r.site
            print(f"\n{r.site}", file=out)
        time_txt = f" ({r.seconds:.1f}s)" if r.function != "-" else ""
        print(f"  [{r.status:<8}] {r.function}{time_txt}: {r.detail}", file=out)
        if r.status == SESSION:
            print(f"             → inicia sesión: python -m mcp_maker.login {r.site}", file=out)
        elif r.status == ANTIBOT:
            print("             → la web pide verificación humana: no se elude (regla 7); "
                  "documenta la tool como no compatible o espera y vuelve a probar", file=out)
    for site, funcs in untested.items():
        if funcs:
            print(f"  aviso {site}: sin SMOKE_TESTS para {', '.join(funcs)}", file=out)

    counts: dict[str, int] = {}
    for r in results:
        counts[r.status] = counts.get(r.status, 0) + 1
    resumen = ", ".join(f"{n} {s}" for s, n in sorted(counts.items())) or "nada que comprobar"
    print(f"\nResumen: {resumen}", file=out)
    if any(r.status in (BROKEN, EMPTY) for r in results):
        print("Para reparar: regraba la tarea rota con mcp_maker.recorder y pide a Claude Code "
              "que actualice el módulo (docs/GENERADOR.md).", file=out)


async def run(site: str | None, timeout_s: float = DEFAULT_TIMEOUT_S) -> int:
    from mcp_maker.server import load_sites

    paths.load_env()
    modules, problems = load_sites(site)
    results = [Result(name, "-", INVALID, problem) for name, problem in problems.items()]
    untested: dict[str, list[str]] = {}
    if not modules and not problems:
        print("No hay webs en sites/ (los archivos que empiezan por '_' no cuentan).")
        return 0
    from mcp_maker import config

    cfg = config.load_or_default()
    pool = BrowserPool(paths.profile_dir)
    try:
        for module in modules:
            print(f"Comprobando {module.SITE}...", flush=True)
            results += await check_module(module, pool.get, timeout_s, cfg.site(module.SITE).settings)
            untested[module.SITE] = untested_functions(module)
    finally:
        await pool.close()
    results.sort(key=lambda r: r.site)
    print_report(results, untested)
    return exit_code(results)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m mcp_maker.doctor", description=__doc__.splitlines()[0])
    parser.add_argument("site", nargs="?", help="id de la web (por defecto, todas)")
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT_S,
                        help=f"segundos máximos por función (por defecto {DEFAULT_TIMEOUT_S:.0f})")
    args = parser.parse_args(argv)
    if args.site:
        try:
            paths.check_site(args.site)
        except ValueError as e:
            sys.exit(str(e))
    sys.exit(asyncio.run(run(args.site, args.timeout)))


if __name__ == "__main__":
    main()
