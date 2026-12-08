"""Abre el perfil de una web en un navegador visible para iniciar sesión a mano.

Uso: python -m mcp_maker.login <site> [url]

La URL por defecto es LOGIN_URL (o BASE_URL) de sites/<site>.py. Si el módulo aún no existe
(p. ej. antes de grabar), pasa la URL a mano. El código nunca ve ni guarda contraseñas: la
sesión queda en las cookies de profiles/<site>/.

También sirve para resolver a mano un captcha o reto antibot (Cloudflare): la verificación
(`cf_clearance`) queda en el perfil y las tools la reutilizan mientras no caduque.
"""

from __future__ import annotations

import argparse
import asyncio

from playwright.async_api import async_playwright

from mcp_maker import paths
from mcp_maker.console import wait_for_close_or_line
from mcp_maker.runtime import launch_context


def default_url(site: str) -> str | None:
    from mcp_maker.server import import_site

    try:
        module = import_site(site)
    except ImportError:
        return None
    return getattr(module, "LOGIN_URL", None) or getattr(module, "BASE_URL", None)


async def login(site: str, url: str | None) -> None:
    url = url or default_url(site)
    if not url:
        raise SystemExit(f"No existe sites/{site}.py: indica la URL, p. ej. login {site} https://...")
    async with async_playwright() as pw:
        context = await launch_context(pw, paths.profile_dir(site), headless=False)
        page = context.pages[0] if context.pages else await context.new_page()
        await page.goto(url)
        print(f"Inicia sesión o resuelve la verificación en la ventana del navegador ({url}).")
        print("Cuando termines, pulsa Enter aquí o cierra el navegador.")
        await wait_for_close_or_line(context)
        try:
            await context.close()
        except Exception:
            pass
    print(f"Sesión y verificaciones guardadas en profiles/{site}/.")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m mcp_maker.login", description=__doc__.splitlines()[0])
    parser.add_argument("site", help="id de la web (p. ej. letterboxd)")
    parser.add_argument("url", nargs="?", help="URL de inicio de sesión (por defecto, LOGIN_URL del módulo)")
    args = parser.parse_args(argv)
    paths.check_site(args.site)
    paths.load_env()  # MCP_STEALTH debe valer lo mismo que en el servidor (cf_clearance)
    asyncio.run(login(args.site, args.url))


if __name__ == "__main__":
    main()
