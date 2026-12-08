"""Plantilla de módulo de web para MCP-MAKER.

Copia este archivo como sites/<site>.py y adáptalo. Los archivos que empiezan por "_" no se
cargan como webs. Especificación completa: docs/CONTRATO_SITES.md

Los endpoints de abajo son ficticios (example.com): solo ilustran la forma del contrato.
"""

from __future__ import annotations

from playwright.async_api import BrowserContext

SITE = "example"                          # id ASCII: prefijo de tools y nombre de profiles/<SITE>
BASE_URL = "https://example.com"
LOGIN_URL: str | None = "https://example.com/login"
WRITE_TOOLS: set[str] = {"add_favorite"}  # funciones que modifican datos
MIN_INTERVAL_S = 1.0                      # pausa mínima entre peticiones a esta web
HEADLESS = True
SMOKE_TESTS: dict[str, dict] = {          # solo funciones de lectura
    "search_items": {"query": "test", "limit": 3},
}
# Opcional: preferencias del usuario con su valor por defecto; se leen en ctx.settings["..."]
# y se cambian con `python -m mcp_maker.tools settings example language=es`.
# SETTINGS = {"language": "en"}


async def search_items(ctx: BrowserContext, query: str, limit: int = 10) -> list[dict]:
    """Busca elementos por texto. Devuelve id, título y url de cada resultado."""
    r = await ctx.request.get(f"{BASE_URL}/api/search", params={"q": query, "limit": limit})
    _check(r.status, "search_items")
    data = await r.json()
    return [
        {"id": it["id"], "title": it["title"], "url": f"{BASE_URL}{it['path']}"}
        for it in data["results"][:limit]
    ]


async def add_favorite(ctx: BrowserContext, item_id: str) -> dict:
    """Marca un elemento como favorito en la cuenta del usuario (modifica datos)."""
    r = await ctx.request.post(
        f"{BASE_URL}/api/favorites",
        form={"id": item_id, "csrf": await _csrf_token(ctx)},
    )
    _check(r.status, "add_favorite")
    return {"item_id": item_id, "favorite": True}


async def _csrf_token(ctx: BrowserContext) -> str:
    """Lee el token CSRF de las cookies del perfil en tiempo de ejecución (nunca hardcodeado)."""
    for c in await ctx.cookies(BASE_URL):
        if c["name"] == "csrf":
            return c["value"]
    raise RuntimeError("SESSION_EXPIRED: no hay cookie csrf; inicia sesión con mcp_maker.login")


def _check(status: int, fn: str) -> None:
    if status in (401, 403):
        raise RuntimeError(f"SESSION_EXPIRED: {fn} devolvió HTTP {status}")
    if status >= 400:
        raise RuntimeError(f"{fn}: HTTP {status}")
