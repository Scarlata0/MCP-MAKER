"""Llama a una función de un módulo de web desde la consola, para verificarla.

Uso: python -m mcp_maker.call <site> <función> [clave=valor ...]

Los valores se interpretan como JSON si se puede (3, true, ["a"]) y si no como texto. La llamada
pasa por el mismo camino que el servidor MCP (validación de argumentos, contexto del perfil,
errores legibles), así que lo que funciona aquí funciona como tool.

Solo ejecuta funciones de LECTURA: las de WRITE_TOOLS se rechazan siempre. Las de escritura se
prueban como tools MCP, con la confirmación del usuario.

Solo ejecuta funciones ya escritas en sites/<site>.py: nunca código arbitrario.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from typing import Any

from mcp_maker import config, paths
from mcp_maker.runtime import BrowserPool, create_server, public_functions


def parse_args_list(pairs: list[str]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for pair in pairs:
        if "=" not in pair:
            raise ValueError(f"argumento no válido {pair!r}: usa clave=valor")
        key, value = pair.split("=", 1)
        try:
            out[key] = json.loads(value)
        except ValueError:
            out[key] = value
    return out


def _to_jsonable(result: Any) -> Any:
    """Extrae el resultado de lo que devuelve FastMCP.call_tool (contenido y/o estructurado)."""
    if isinstance(result, tuple) and len(result) == 2:
        content, structured = result
        if isinstance(structured, dict) and set(structured) == {"result"}:
            return structured["result"]
        return structured
    texts = [getattr(c, "text", None) for c in result] if isinstance(result, list) else []
    if texts and all(t is not None for t in texts):
        parsed = []
        for t in texts:
            try:
                parsed.append(json.loads(t))
            except ValueError:
                parsed.append(t)
        return parsed[0] if len(parsed) == 1 else parsed
    return str(result)


async def call(site: str, function: str, kwargs: dict[str, Any]) -> Any:
    from mcp_maker.server import load_sites

    modules, problems = load_sites(site)
    if problems:
        raise SystemExit(f"sites/{site}.py no es válido: {problems[site]}")
    module = modules[0]
    if function not in public_functions(module):
        disponibles = ", ".join(sorted(public_functions(module)))
        raise SystemExit(f"{site} no tiene la función {function!r}. Disponibles: {disponibles}")
    if function in module.WRITE_TOOLS:
        raise SystemExit(
            f"{function} modifica datos en la web: este comando solo ejecuta lecturas. "
            f"Pruébala como tool MCP ({site}__{function}) con la confirmación del usuario."
        )
    pool = BrowserPool(paths.profile_dir)
    policy = config.SettingsPolicy(config.load_or_default())  # ajustes del usuario (ctx.settings)
    server = create_server([module], profile_dir=paths.profile_dir, pool=pool, policy=policy)
    try:
        result = await server.call_tool(f"{site}__{function}", kwargs)
    finally:
        await pool.close()
    return _to_jsonable(result)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m mcp_maker.call", description=__doc__.splitlines()[0])
    parser.add_argument("site")
    parser.add_argument("function")
    parser.add_argument("args", nargs="*", help="argumentos clave=valor")
    ns = parser.parse_args(argv)
    try:
        paths.check_site(ns.site)
        paths.load_env()
        kwargs = parse_args_list(ns.args)
        result = asyncio.run(call(ns.site, ns.function, kwargs))
    except SystemExit:
        raise
    except Exception as e:
        from mcp_maker.runtime import error_message

        print(f"ERROR: {error_message(e)}", file=sys.stderr)
        sys.exit(1)
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    main()
