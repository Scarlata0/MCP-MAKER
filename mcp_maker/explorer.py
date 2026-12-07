"""Explorador: servidor MCP (stdio) con el que Claude Code investiga una web por sí mismo.

Uso: python -m mcp_maker.explorer   (lo arranca Claude Code; ver .mcp.json)

Claude Code lo usa durante la generación (docs/GENERADOR.md): abre la web con el perfil del
usuario, navega, hace clic, escribe, lee la página y estudia las peticiones de red. Todo el
tráfico se guarda saneado en captures/<site>/explore-<timestamp>.jsonl, con el mismo formato
que el grabador manual.

Salvaguardas:
- Las peticiones que pueden modificar datos (todo lo que no sea GET/HEAD/OPTIONS) se BLOQUEAN
  hasta que se llame a `allow_mutations`, que no debe estar preautorizada: así el usuario
  aprueba cada vez que se permiten escrituras.
- `fetch_get` solo hace GET.
- Avisa si detecta captchas o páginas antibot: no se resuelven (regla 7 de CLAUDE.md).
- No hay ninguna tool para ejecutar JavaScript arbitrario.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections.abc import Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlsplit

from mcp.server.fastmcp import FastMCP, Image
from mcp.server.fastmcp.exceptions import ToolError
from mcp.types import ToolAnnotations

from mcp_maker import paths
from mcp_maker.recorder import TASK_RE, UNLABELED, Recorder, build_record, is_text, redact_url
from mcp_maker.runtime import configure_logging, error_message, launch_context

log = logging.getLogger("mcp_maker")

SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
REF_RE = re.compile(r"^e\d+$")
NOISE_HOSTS = (
    "google-analytics", "googletagmanager", "doubleclick", "googlesyndication", "googleadservices",
    "facebook.", "fbcdn", "connect.facebook", "sentry", "hotjar", "segment.", "amplitude",
    "mixpanel", "clarity.ms", "newrelic", "nr-data", "datadoghq", "bugsnag", "optimizely",
    "quantserve", "scorecardresearch", "adsrvr", "criteo", "taboola", "outbrain", "cookielaw",
    "onetrust", "cookiebot", "cloudflareinsights", "intercom", "tiktok", "bing.com/bat",
)
CAPTCHA_URL_HINTS = (
    "recaptcha", "hcaptcha", "challenges.cloudflare.com", "turnstile", "arkoselabs", "funcaptcha",
    "captcha-delivery", "px-captcha", "perimeterx", "geo.captcha",
)
CAPTCHA_TEXT_HINTS = (
    "verify you are human", "are you a robot", "unusual traffic", "just a moment...",
    "just a moment…", "performing security verification", "checking your browser",
    "verifica que eres humano", "no soy un robot", "comprobando tu navegador", "captcha",
    "un momento…", "verificación de seguridad en curso",
)
# Marcas en el HTML de las páginas de reto, independientes del idioma. `_cf_chl_opt` solo
# aparece en el reto de Cloudflare, no en el script pasivo (`jsd/oneshot`) de las páginas normales.
CAPTCHA_HTML_HINTS = ("window._cf_chl_opt", "/orchestrate/chl_page/")
CAPTCHA_WARNING = (
    "posible captcha o control antibot. NO intentes resolverlo ni eludirlo: para, avisa al "
    "usuario y documenta la web como no compatible (regla 7 de CLAUDE.md)."
)


def is_noise(url: str) -> bool:
    low = url.lower()
    return any(h in low for h in NOISE_HOSTS)


def compact(record: dict[str, Any], rid: int) -> dict[str, Any]:
    """Resumen de una petición capturada para listarla."""
    url = record["url"]
    return {
        "id": rid,
        "task": record["task"],
        "method": record["method"],
        "status": record["status"],
        "type": record["resource_type"],
        "content_type": (record["content_type"] or "").split(";")[0],
        "url": url if len(url) <= 200 else url[:197] + "...",
        "body_chars": len(record["body"]) if record["body"] else 0,
    }


class Explorer:
    """Estado de una sesión de exploración (una web a la vez)."""

    def __init__(
        self,
        profile_dir: Callable[[str], Path] = paths.profile_dir,
        captures_dir: Callable[[str], Path] = paths.captures_dir,
    ):
        self._profile_dir = profile_dir
        self._captures_dir = captures_dir
        self.site: str | None = None
        self.mutations_allowed = False
        self.blocked: list[dict[str, Any]] = []
        self._pw: Any = None
        self._context: Any = None
        self._page: Any = None
        self._rec: Recorder | None = None
        self._inflight = 0
        self._last_activity = 0.0

    # ------------------------------------------------------------------ ciclo de vida

    def _require(self) -> tuple[Any, Recorder]:
        if self._context is None or self._rec is None:
            raise RuntimeError("no hay ninguna web abierta: llama antes a open_site")
        if self._page is None or self._page.is_closed():
            raise RuntimeError("la pestaña se cerró: usa navigate para abrir una URL")
        return self._page, self._rec

    async def open(self, site: str, url: str, headless: bool = False) -> dict[str, Any]:
        paths.check_site(site)
        if self._context is not None:
            await self.close()
        from playwright.async_api import async_playwright

        out_dir = self._captures_dir(site)
        out_dir.mkdir(parents=True, exist_ok=True)
        out_file = out_dir / f"explore-{time.strftime('%Y%m%d-%H%M%S')}.jsonl"
        self._pw = await async_playwright().start()
        try:
            self._context = await launch_context(
                self._pw, self._profile_dir(site), headless=headless, service_workers="block"
            )
        except Exception:
            await self._pw.stop()
            self._pw = None
            raise
        self.site = site
        self.mutations_allowed = False
        self.blocked = []
        self._rec = Recorder(out_file)
        await self._context.route("**/*", self._route)
        self._context.on("response", self._rec.on_response)
        self._context.on("page", self._on_page)
        self._inflight = 0
        self._context.on("request", self._on_request_start)
        self._context.on("requestfinished", self._on_request_end)
        self._context.on("requestfailed", self._on_request_end)
        self._page = self._context.pages[0] if self._context.pages else await self._context.new_page()
        result = await self._act(lambda page: page.goto(url, wait_until="domcontentloaded"))
        result["captures_file"] = str(out_file)
        return result

    async def close(self) -> dict[str, Any]:
        summary: dict[str, Any] = {"closed": self.site}
        if self._rec is not None:
            await self._rec.finish()
            summary["captures_file"] = str(self._rec.out_file)
            summary["requests_by_task"] = dict(self._rec.counts)
        if self._context is not None:
            try:
                await self._context.close()
            except Exception:
                pass
        if self._pw is not None:
            await self._pw.stop()
        self._pw = self._context = self._page = self._rec = None
        self.site = None
        return summary

    def _on_request_start(self, _request: Any) -> None:
        self._inflight += 1
        self._last_activity = time.monotonic()

    def _on_request_end(self, _request: Any) -> None:
        self._inflight = max(0, self._inflight - 1)
        self._last_activity = time.monotonic()

    def _on_page(self, page: Any) -> None:
        self._page = page  # nueva pestaña o popup: pasa a ser la activa

    async def _route(self, route: Any) -> None:
        req = route.request
        if req.method.upper() in SAFE_METHODS or self.mutations_allowed:
            await route.continue_()
            return
        self.blocked.append({
            "method": req.method,
            "url": redact_url(req.url),
            "task": self._rec.task if self._rec else UNLABELED,
        })
        await route.abort("blockedbyclient")

    # ------------------------------------------------------------------ acciones

    async def _locator(self, page: Any, target: str) -> Any:
        target = target.strip()
        selector = f"aria-ref={target}" if REF_RE.match(target) else target
        loc = page.locator(selector).first
        if REF_RE.match(target):
            try:
                found = await loc.count()
            except Exception:
                found = 0
            if not found:
                raise ValueError(
                    f"la referencia {target} no existe en la página actual: las referencias "
                    f"cambian al navegar, vuelve a llamar a snapshot"
                )
        return loc

    async def _settle(self, page: Any, quiet_s: float = 0.5, max_s: float = 8.0) -> None:
        """Espera a que cargue la página y a que la red lleve `quiet_s` sin actividad.

        No basta con wait_for_load_state("networkidle"): ese estado se alcanza una vez por
        página y no espera a las peticiones que lance un clic posterior.
        """
        try:
            await page.wait_for_load_state("domcontentloaded", timeout=10_000)
        except Exception:
            pass
        deadline = time.monotonic() + max_s
        self._last_activity = max(self._last_activity, time.monotonic())
        while time.monotonic() < deadline:
            if self._inflight == 0 and time.monotonic() - self._last_activity >= quiet_s:
                return
            await asyncio.sleep(0.1)

    async def _act(self, action: Callable[[Any], Any]) -> dict[str, Any]:
        page, rec = self._require()
        before_records, before_blocked = len(rec.records), len(self.blocked)
        await action(page)
        page = self._page  # puede haber cambiado (popup)
        await self._settle(page)
        await rec.drain()
        new = [
            compact(r, i + 1)
            for i, r in enumerate(rec.records[before_records:], start=before_records)
            if not is_noise(r["url"])
        ]
        result: dict[str, Any] = {
            "url": page.url,
            "title": await page.title(),
            "task": rec.task,
            "new_requests": new[-30:],
        }
        if len(new) > 30:
            result["new_requests_omitted"] = len(new) - 30
        blocked = self.blocked[before_blocked:]
        if blocked:
            result["blocked_mutations"] = blocked[-10:]
            result["note"] = (
                "Se bloquearon peticiones que podrían modificar datos. Si son lecturas (p. ej. "
                "una búsqueda por POST/GraphQL) o una escritura que el usuario aprobó, llama a "
                "allow_mutations explicando el motivo y repite la acción."
            )
        warning = await self._captcha_warning(page)
        if warning:
            result["warning"] = warning
        return result

    async def _captcha_warning(self, page: Any) -> str | None:
        try:
            if any(h in f.url.lower() for f in page.frames for h in CAPTCHA_URL_HINTS):
                return CAPTCHA_WARNING
            html = await page.content()
            if any(h in html for h in CAPTCHA_HTML_HINTS):
                return CAPTCHA_WARNING
            body = await page.locator("body").inner_text(timeout=2_000)
            text = ((await page.title()) + " " + body[:5_000]).lower()
        except Exception as e:
            log.debug("no se pudo comprobar si hay captcha: %s", error_message(e))
            return None
        return CAPTCHA_WARNING if any(h in text for h in CAPTCHA_TEXT_HINTS) else None

    async def navigate(self, url: str) -> dict[str, Any]:
        if self._context is not None and (self._page is None or self._page.is_closed()):
            self._page = await self._context.new_page()
        page, _ = self._require()
        absolute = urljoin(page.url, url) if page.url.startswith("http") else url
        return await self._act(lambda p: p.goto(absolute, wait_until="domcontentloaded"))

    async def go_back(self) -> dict[str, Any]:
        return await self._act(lambda p: p.go_back(wait_until="domcontentloaded"))

    async def click(self, target: str) -> dict[str, Any]:
        async def action(p: Any) -> None:
            await (await self._locator(p, target)).click(timeout=10_000)

        return await self._act(action)

    async def fill(self, target: str, text: str, submit: bool = False) -> dict[str, Any]:
        async def action(p: Any) -> None:
            loc = await self._locator(p, target)
            await loc.fill(text, timeout=10_000)
            if submit:
                await loc.press("Enter")

        return await self._act(action)

    async def press(self, key: str, target: str | None = None) -> dict[str, Any]:
        async def action(p: Any) -> None:
            if target:
                await (await self._locator(p, target)).press(key, timeout=10_000)
            else:
                await p.keyboard.press(key)

        return await self._act(action)

    async def select_option(self, target: str, value: str) -> dict[str, Any]:
        async def action(p: Any) -> None:
            await (await self._locator(p, target)).select_option(value, timeout=10_000)

        return await self._act(action)

    async def snapshot(self, max_chars: int = 20_000) -> dict[str, Any]:
        page, rec = self._require()
        text = await page.locator("body").aria_snapshot(mode="ai")
        result: dict[str, Any] = {"url": page.url, "title": await page.title(), "task": rec.task}
        if len(text) > max_chars:
            result["truncated_from"] = len(text)
            text = text[:max_chars]
        result["snapshot"] = text
        warning = await self._captcha_warning(page)
        if warning:
            result["warning"] = warning
        return result

    async def screenshot(self, full_page: bool = False) -> bytes:
        page, _ = self._require()
        return await page.screenshot(type="jpeg", quality=60, full_page=full_page)

    def set_task(self, name: str) -> dict[str, Any]:
        _, rec = self._require()
        if name != UNLABELED and not TASK_RE.match(name):
            raise ValueError("nombre de tarea no válido: usa snake_case ASCII en inglés")
        rec.task = name
        return {"task": name}

    def allow_mutations(self, enabled: bool, reason: str) -> dict[str, Any]:
        self._require()
        self.mutations_allowed = enabled
        log.info("allow_mutations=%s (%s)", enabled, reason)
        return {"mutations_allowed": enabled, "reason": reason}

    def list_requests(
        self,
        task: str | None = None,
        contains: str = "",
        api_only: bool = True,
        hide_noise: bool = True,
        since_id: int = 0,
        limit: int = 50,
    ) -> dict[str, Any]:
        _, rec = self._require()
        items = []
        for i, r in enumerate(rec.records[since_id:], start=since_id + 1):
            if task and r["task"] != task:
                continue
            if api_only and r["resource_type"] == "document" and "json" not in (r["content_type"] or ""):
                # los documentos HTML se listan solo si se piden (api_only=False)
                continue
            if hide_noise and is_noise(r["url"]):
                continue
            if contains and contains.lower() not in r["url"].lower():
                continue
            items.append(compact(r, i))
        return {"total": len(items), "requests": items[-limit:]}

    def get_request(self, request_id: int, max_body_chars: int = 8_000) -> dict[str, Any]:
        _, rec = self._require()
        if not 1 <= request_id <= len(rec.records):
            raise ValueError(f"no existe la petición {request_id}")
        record = dict(rec.records[request_id - 1])
        body = record.get("body")
        if body and len(body) > max_body_chars:
            record["body"] = body[:max_body_chars]
            record["body_truncated_from"] = len(body)
        return record

    async def fetch_get(self, url: str, params: dict[str, str] | None = None) -> dict[str, Any]:
        """GET con las cookies del perfil, para probar variaciones de un endpoint."""
        page, rec = self._require()
        absolute = urljoin(page.url, url)
        if urlsplit(absolute).scheme not in ("http", "https"):
            raise ValueError("solo URLs http(s)")
        response = await self._context.request.get(absolute, params=params or None, timeout=20_000)
        content_type = response.headers.get("content-type", "")
        body = await response.text() if is_text(content_type) else None
        record = build_record(
            task=rec.task, method="GET", url=response.url, req_headers={}, post_data=None,
            status=response.status, content_type=content_type, body=body, resource_type="fetch",
        )
        rec.records.append(record)
        rec.counts[rec.task] += 1
        return {"id": len(rec.records), **{k: record[k] for k in ("url", "status", "content_type")},
                "body": (record["body"] or "")[:8_000]}


# ---------------------------------------------------------------------- servidor MCP

INSTRUCTIONS = (
    "Explorador de MCP-MAKER. Úsalo para investigar una web y generar sites/<site>.py siguiendo "
    "docs/GENERADOR.md. Flujo: open_site → snapshot → navegar/clic/escribir con las referencias "
    "(e12) del snapshot → set_task antes de cada tarea → list_requests/get_request para encontrar "
    "los endpoints → fetch_get para probar parámetros → close_site antes de usar el doctor o el "
    "login (un perfil solo admite un proceso). Las escrituras están bloqueadas hasta "
    "allow_mutations, que requiere aprobación del usuario. Si aparece un captcha, para."
)

READ = ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=True)
ACT = ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=True)
DANGER = ToolAnnotations(readOnlyHint=False, destructiveHint=True, openWorldHint=True)


def build_server(explorer: Explorer | None = None) -> FastMCP:
    ex = explorer or Explorer()

    @asynccontextmanager
    async def lifespan(_server: FastMCP):
        try:
            yield {}
        finally:
            if ex.site is not None:
                await ex.close()

    mcp = FastMCP("mcp-maker-explorer", instructions=INSTRUCTIONS, lifespan=lifespan)

    async def guard(coro):
        try:
            return await coro
        except ToolError:
            raise
        except Exception as e:
            raise ToolError(error_message(e)) from e

    @mcp.tool(annotations=ACT)
    async def open_site(site: str, url: str, headless: bool = False) -> dict:
        """Abre la web con el perfil persistente de profiles/<site> (con la sesión del usuario) y
        empieza a guardar el tráfico. Devuelve url, título y peticiones nuevas. headless=False
        muestra el navegador al usuario."""
        return await guard(ex.open(site, url, headless))

    @mcp.tool(annotations=ACT)
    async def close_site() -> dict:
        """Cierra el navegador y el archivo de capturas. Necesario antes de usar el doctor, el
        login o el servidor principal con la misma web. Devuelve el resumen por tarea."""
        return await guard(ex.close())

    @mcp.tool(annotations=READ)
    async def snapshot(max_chars: int = 20000) -> dict:
        """Árbol de accesibilidad de la página actual, con referencias [ref=eN] que se pueden
        pasar como target a click, fill, press y select_option."""
        return await guard(ex.snapshot(max_chars))

    @mcp.tool(annotations=READ)
    async def screenshot(full_page: bool = False) -> Image:
        """Captura de pantalla JPEG de la página actual, para entender el diseño visual."""
        return Image(data=await guard(ex.screenshot(full_page)), format="jpeg")

    @mcp.tool(annotations=ACT)
    async def navigate(url: str) -> dict:
        """Abre una URL (absoluta o relativa a la página actual). Devuelve url, título y las
        peticiones de red nuevas."""
        return await guard(ex.navigate(url))

    @mcp.tool(annotations=ACT)
    async def go_back() -> dict:
        """Vuelve a la página anterior. Devuelve url, título y peticiones nuevas."""
        return await guard(ex.go_back())

    @mcp.tool(annotations=ACT)
    async def click(target: str) -> dict:
        """Hace clic en un elemento: una referencia del snapshot (e12) o un selector de
        Playwright (role=button[name="Buscar"], text=..., css=...). Devuelve peticiones nuevas
        y las peticiones de escritura bloqueadas."""
        return await guard(ex.click(target))

    @mcp.tool(annotations=ACT)
    async def fill(target: str, text: str, submit: bool = False) -> dict:
        """Escribe texto en un campo (referencia eN o selector). submit=True pulsa Enter después.
        Nunca escribas contraseñas: el usuario inicia sesión con mcp_maker.login."""
        return await guard(ex.fill(target, text, submit))

    @mcp.tool(annotations=ACT)
    async def press(key: str, target: str | None = None) -> dict:
        """Pulsa una tecla (Enter, Escape, End, PageDown…), en un elemento o en la página."""
        return await guard(ex.press(key, target))

    @mcp.tool(annotations=ACT)
    async def select_option(target: str, value: str) -> dict:
        """Elige una opción de un desplegable <select> (por valor o texto visible)."""
        return await guard(ex.select_option(target, value))

    @mcp.tool(annotations=READ)
    async def set_task(name: str) -> dict:
        """Etiqueta el tráfico que venga a partir de ahora con el nombre de la tool que se está
        investigando (snake_case en inglés, p. ej. search_film; 'unlabeled' para ninguna)."""
        return await guard(_sync(ex.set_task, name))

    @mcp.tool(annotations=READ)
    async def list_requests(
        task: str | None = None,
        contains: str = "",
        api_only: bool = True,
        hide_noise: bool = True,
        since_id: int = 0,
        limit: int = 50,
    ) -> dict:
        """Lista las peticiones capturadas (id, tarea, método, estado, tipo, url, tamaño).
        api_only oculta documentos HTML; hide_noise oculta analítica y publicidad."""
        return await guard(_sync(ex.list_requests, task, contains, api_only, hide_noise, since_id, limit))

    @mcp.tool(annotations=READ)
    async def get_request(request_id: int, max_body_chars: int = 8000) -> dict:
        """Detalle saneado de una petición: url, cabeceras (sin cookies ni tokens), cuerpo
        enviado, estado y cuerpo de la respuesta (truncado)."""
        return await guard(_sync(ex.get_request, request_id, max_body_chars))

    @mcp.tool(annotations=READ)
    async def fetch_get(url: str, params: dict[str, str] | None = None) -> dict:
        """Hace un GET con las cookies del perfil para probar un endpoint con otros parámetros.
        Solo GET. Devuelve estado, tipo y cuerpo (truncado)."""
        return await guard(ex.fetch_get(url, params))

    @mcp.tool(annotations=DANGER)
    async def allow_mutations(enabled: bool, reason: str) -> dict:
        """Permite (o vuelve a bloquear) las peticiones que pueden modificar datos (POST, PUT,
        DELETE…). Pide antes permiso al usuario y explica en reason qué acción vas a hacer.
        Vuelve a llamarla con enabled=False en cuanto termines."""
        return await guard(_sync(ex.allow_mutations, enabled, reason))

    return mcp


async def _sync(fn: Callable[..., Any], *args: Any) -> Any:
    return fn(*args)


def main() -> None:
    configure_logging()
    build_server().run("stdio")


if __name__ == "__main__":
    main()
