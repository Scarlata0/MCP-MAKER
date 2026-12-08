"""Plantilla de módulo para una web con API pública y gratuita (BROWSER = False).

Cuando la web ofrece una API oficial, se usa la API: es más rápida, más estable y no le afectan
los cambios de diseño ni los controles antibot. Con BROWSER = False el runtime no abre Chromium
ni usa el perfil: `ctx.request` es un cliente HTTP de Playwright.

Si la API exige clave, la escribe el usuario en `.env` (nunca en el código ni en el chat) y se
lee aquí con `os.environ` en tiempo de ejecución. Ver docs/CONTRATO_SITES.md.

Los endpoints de abajo son ficticios (example.org): solo ilustran la forma del contrato.
"""

from __future__ import annotations

import os

SITE = "example_api"
BASE_URL = "https://api.example.org/v1"
LOGIN_URL: str | None = None   # los módulos de API no usan la sesión del navegador
BROWSER = False                # sin Chromium: solo peticiones a la API
WRITE_TOOLS: set[str] = set()
MIN_INTERVAL_S = 1.0           # respeta el límite de peticiones de la documentación de la API
SMOKE_TESTS: dict[str, dict] = {
    "search_items": {"query": "test", "limit": 3},
}

API_KEY_ENV = "EXAMPLE_API_KEY"  # nombre de la variable en .env (el valor nunca va en el código)
HEADERS = {"User-Agent": "mcp-maker (uso personal)"}


async def search_items(ctx, query: str, limit: int = 10) -> list[dict]:
    """Busca elementos por texto en la API. Devuelve id, título y url de cada resultado."""
    r = await ctx.request.get(
        f"{BASE_URL}/search",
        params={"q": query, "limit": limit},
        headers={**HEADERS, "X-Api-Key": _api_key()},
    )
    _check(r.status, "search_items")
    data = await r.json()
    return [
        {"id": it["id"], "title": it["title"], "url": it["web_url"]}
        for it in data["results"][:limit]
    ]


def _api_key() -> str:
    key = os.environ.get(API_KEY_ENV)
    if not key:
        raise RuntimeError(
            f"falta la clave de la API: añade {API_KEY_ENV}=<tu clave> al archivo .env del proyecto"
        )
    return key


def _check(status: int, fn: str) -> None:
    if status in (401, 403):
        raise RuntimeError(f"{fn}: la API rechazó la clave (HTTP {status}); revisa {API_KEY_ENV} en .env")
    if status == 429:
        raise RuntimeError(f"{fn}: límite de peticiones de la API superado (HTTP 429); sube MIN_INTERVAL_S")
    if status >= 400:
        raise RuntimeError(f"{fn}: HTTP {status}")
