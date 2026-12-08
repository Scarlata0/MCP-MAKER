"""Núcleo del runtime de MCP-MAKER: convierte módulos de web en un servidor MCP (FastMCP).

IMPORTANTE: este archivo debe ser AUTOCONTENIDO. Solo puede importar la biblioteca estándar,
`mcp` (y `pydantic`, que viene con `mcp`) y `playwright`, nunca otros módulos de `mcp_maker`,
porque el exportador (Fase 5) lo copia tal cual dentro de cada servidor independiente.

Qué hace:
- Valida cada módulo contra docs/CONTRATO_SITES.md.
- Registra cada función async pública como tool (`<site>__<función>` o solo `<función>`), sin el
  parámetro `ctx` en el esquema, con el docstring como descripción y anotaciones
  `readOnlyHint`/`destructiveHint` según `WRITE_TOOLS`.
- Abre de forma perezosa un contexto persistente de Chromium por web y lo reutiliza.
- Aplica `MIN_INTERVAL_S` entre llamadas a la misma web.
- Aplica una `ToolPolicy`: qué tools se exponen, su permiso (`off` / `ask` / `auto`; `ask` pide
  confirmación al usuario con la *elicitation* de MCP), los ajustes de cada web (`ctx.settings`) y
  el registro de auditoría. La política por defecto lo expone todo sin preguntar.
- Convierte las excepciones en errores de tool legibles, con una pista según su categoría
  (`SESSION_EXPIRED:`, `ANTIBOT:`, `RATE_LIMITED:`, `NOT_FOUND:`, `INVALID_INPUT:`). Los logs van
  a stderr, nunca a stdout.
- Modo sigiloso OPCIONAL (`MCP_STEALTH=1`, desactivado por defecto): quita las marcas de
  automatización (`navigator.webdriver`, `--enable-automation`) y en headless sustituye
  `HeadlessChrome` por `Chrome` en el user-agent, también en `ctx.request`.
  `MCP_BROWSER_CHANNEL=chrome` usa el Chrome instalado en vez del Chromium de Playwright.
- Retos antibot: `challenge_present`, `is_challenge_response`, `pass_challenge` y
  `wait_for_human` los detectan y, con navegador visible, esperan a que **el usuario** los
  resuelva a mano. Nunca se resuelven de forma automática (regla 7).
- `browser_fetch` hace un GET desde la propia página (huella y cookies del navegador real).
"""

from __future__ import annotations

import asyncio
import contextvars
import inspect
import json
import logging
import os
import re
import json
import sys
import time
import typing
from collections.abc import Callable, Iterable
from contextlib import asynccontextmanager
from pathlib import Path
from types import ModuleType
from typing import Any

from mcp.server.fastmcp import Context, FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import BaseModel, Field

log = logging.getLogger("mcp_maker")

TOOL_NAME_RE = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")
FUNC_NAME_RE = re.compile(r"^[a-z][a-z0-9_]*$")
SITE_RE = re.compile(r"^[a-z0-9][a-z0-9_]{0,40}$")
SESSION_EXPIRED = "SESSION_EXPIRED"
ANTIBOT = "ANTIBOT"
RATE_LIMITED = "RATE_LIMITED"
NOT_FOUND = "NOT_FOUND"
INVALID_INPUT = "INVALID_INPUT"
DEFAULT_LOGIN_HINT = "python -m mcp_maker.login {site}"
# Prefijo del mensaje de error → pista para el agente ({login}: comando de login de la web).
ERROR_HINTS = {
    SESSION_EXPIRED: "Inicia sesión de nuevo con: {login}",
    ANTIBOT: ("La web pide una verificación humana (control antibot). No reintentes: pide al "
              "usuario que la resuelva él a mano con: {login} (la verificación queda en su "
              "perfil y las siguientes llamadas la reutilizan)"),
    RATE_LIMITED: "La web limita el ritmo de peticiones: espera unos minutos antes de reintentar",
    NOT_FOUND: "No existe: no reintentes con los mismos argumentos",
    INVALID_INPUT: "Argumentos no válidos: corrígelos antes de reintentar",
}
# Nombre anterior de la categoría ANTIBOT: los mensajes que empiezan por él cuentan como ANTIBOT.
CHALLENGE_REQUIRED = ANTIBOT
_LEGACY_PREFIXES = {"CHALLENGE_REQUIRED": ANTIBOT}

# Marcas de captchas y retos antibot. Sirven para DETECTARLOS: el runtime para y, si hay
# ventana, espera a que el usuario los resuelva; nunca se resuelven de forma automática.
CHALLENGE_URL_HINTS = (
    "recaptcha", "hcaptcha", "challenges.cloudflare.com", "turnstile", "arkoselabs", "funcaptcha",
    "captcha-delivery", "px-captcha", "perimeterx", "geo.captcha",
)
CHALLENGE_TEXT_HINTS = (
    "verify you are human", "are you a robot", "unusual traffic", "just a moment...",
    "just a moment…", "performing security verification", "checking your browser",
    "verifica que eres humano", "no soy un robot", "comprobando tu navegador", "captcha",
    "un momento…", "verificación de seguridad en curso",
)
# Marcas en el HTML de las páginas de reto, independientes del idioma. `_cf_chl_opt` solo
# aparece en el reto de Cloudflare, no en el script pasivo (`jsd/oneshot`) de las páginas normales.
CHALLENGE_HTML_HINTS = ("window._cf_chl_opt", "/orchestrate/chl_page/")
PERMISSIONS = ("off", "ask", "auto")
SETTING_TYPES = (str, int, float, bool)
MCP_CTX_PARAM = "mcp_request_ctx"  # parámetro oculto por el que FastMCP inyecta su Context (confirmaciones)

# (nombre, tipos aceptados, obligatoria)
_CONSTANTS: list[tuple[str, tuple[type, ...], bool]] = [
    ("SITE", (str,), True),
    ("BASE_URL", (str,), True),
    ("LOGIN_URL", (str, type(None)), True),
    ("WRITE_TOOLS", (set, frozenset), True),
    ("MIN_INTERVAL_S", (int, float), True),
    ("HEADLESS", (bool,), False),
    ("BROWSER", (bool,), False),
    ("SMOKE_TESTS", (dict,), True),
    ("SETTINGS", (dict,), False),
    ("READ_POST_TOOLS", (set, frozenset), False),
]


def configure_logging(level: int = logging.INFO) -> None:
    """Envía los logs de mcp_maker a stderr (stdout está reservado para JSON-RPC en stdio)."""
    if any(getattr(h, "_mcp_maker", False) for h in log.handlers):
        return
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    handler._mcp_maker = True  # type: ignore[attr-defined]
    log.addHandler(handler)
    log.setLevel(level)
    log.propagate = False


def error_message(exc: BaseException) -> str:
    """Mensaje legible de una excepción, sin el "Call log" de Playwright.

    Ese registro incluye las cabeceras de la petición (que pueden llevar cookies), así que no
    debe llegar ni al agente ni a los logs.
    """
    msg = str(exc).split("Call log:", 1)[0].strip()
    return msg or type(exc).__name__


def error_category(message: str) -> str | None:
    """Categoría de un mensaje de error según su prefijo (`ANTIBOT: ...` → `ANTIBOT`), o None."""
    head = message.split(":", 1)[0].strip()
    head = _LEGACY_PREFIXES.get(head, head)
    return head if head in ERROR_HINTS else None


def is_challenge_response(status: int, headers: dict[str, str] | None = None, body: str = "") -> bool:
    """True si una respuesta HTTP es un reto antibot (Cloudflare u otros). Solo detecta."""
    low = {k.lower(): v for k, v in (headers or {}).items()}
    if low.get("cf-mitigated", "").lower() == "challenge":
        return True
    if status in (403, 429, 503):
        text = (body or "")[:20_000]
        if any(h in text for h in CHALLENGE_HTML_HINTS):
            return True
        if any(h in text.lower() for h in ("just a moment", "captcha", "verify you are human")):
            return True
    return False


def check_http(fn: str, status: int, *, headers: dict[str, str] | None = None, body: str = "",
               session: bool = True) -> None:
    """Lanza el RuntimeError con la categoría adecuada si `status` es un error; si no, nada.

    - Reto antibot → `ANTIBOT:` (se comprueba primero: suele llegar como 403 o 503).
    - 401/403 → `SESSION_EXPIRED:` si la web usa la sesión del navegador (`session=True`); en
      módulos de API (`session=False`) es una clave rechazada y queda sin categoría.
    - 404 → `NOT_FOUND:`; 429 → `RATE_LIMITED:`; 400/422 → `INVALID_INPUT:`; resto ≥ 400 sin
      categoría.
    """
    if is_challenge_response(status, headers, body):
        raise RuntimeError(f"{ANTIBOT}: {fn}: la web muestra un reto antibot (HTTP {status})")
    if status < 400:
        return
    if status in (401, 403):
        if session:
            raise RuntimeError(f"{SESSION_EXPIRED}: {fn}: HTTP {status}")
        raise RuntimeError(f"{fn}: acceso denegado (HTTP {status}); revisa la clave de la API")
    category = {404: NOT_FOUND, 429: RATE_LIMITED, 400: INVALID_INPUT, 422: INVALID_INPUT}.get(status)
    prefix = f"{category}: " if category else ""
    raise RuntimeError(f"{prefix}{fn}: HTTP {status}")


# --------------------------------------------------------------------------- validación


def public_functions(module: ModuleType) -> dict[str, Callable[..., Any]]:
    """Funciones async públicas definidas en el módulo (las que se exponen como tools)."""
    return {
        name: obj
        for name, obj in vars(module).items()
        if not name.startswith("_")
        and inspect.iscoroutinefunction(obj)
        and getattr(obj, "__module__", None) == module.__name__
    }


def tool_name(site: str, func_name: str, prefix_tools: bool) -> str:
    return f"{site}__{func_name}" if prefix_tools else func_name


def validate_module(module: ModuleType, prefix_tools: bool = True) -> list[str]:
    """Comprueba que el módulo cumple el contrato. Devuelve la lista de problemas (vacía = ok)."""
    errors: list[str] = []
    for name, types_, required in _CONSTANTS:
        if not hasattr(module, name):
            if required:
                errors.append(f"falta la constante {name}")
            continue
        if not isinstance(getattr(module, name), types_):
            errors.append(f"{name} tiene un tipo no válido: {type(getattr(module, name)).__name__}")
    if errors:
        return errors

    site = module.SITE
    if not SITE_RE.match(site):
        errors.append(f"SITE={site!r} no válido (minúsculas ASCII, dígitos y '_')")
    if module.MIN_INTERVAL_S < 0:
        errors.append("MIN_INTERVAL_S no puede ser negativo")
    if getattr(module, "BROWSER", True) is False and module.LOGIN_URL is not None:
        errors.append(
            "con BROWSER = False, LOGIN_URL debe ser None: los módulos de API no usan la sesión "
            "del navegador"
        )

    funcs = public_functions(module)
    if not funcs:
        errors.append("no define ninguna función async pública")
    for fname, fn in funcs.items():
        tname = tool_name(site, fname, prefix_tools)
        if not FUNC_NAME_RE.match(fname):
            errors.append(f"{fname}: el nombre debe ser snake_case ASCII")
        if not TOOL_NAME_RE.match(tname):
            errors.append(f"{fname}: el nombre de tool {tname!r} no cumple ^[a-zA-Z0-9_-]{{1,64}}$")
        if not (fn.__doc__ or "").strip():
            errors.append(f"{fname}: falta el docstring (es la descripción que lee el agente)")
        params = list(inspect.signature(fn).parameters.values())
        if not params or params[0].name != "ctx":
            errors.append(f"{fname}: el primer parámetro debe ser ctx")
            continue
        try:
            hints = typing.get_type_hints(fn)
        except Exception as e:  # anotación que no se puede resolver
            errors.append(f"{fname}: no se pueden resolver los type hints ({e})")
            continue
        for p in params[1:]:
            if p.kind in (p.VAR_POSITIONAL, p.VAR_KEYWORD):
                errors.append(f"{fname}: no se admiten *args ni **kwargs")
            elif p.name not in hints:
                errors.append(f"{fname}: el parámetro {p.name!r} no tiene type hint")
            elif p.name == MCP_CTX_PARAM:
                errors.append(f"{fname}: el nombre de parámetro {p.name!r} está reservado")

    for w in module.WRITE_TOOLS:
        if w not in funcs:
            errors.append(f"WRITE_TOOLS menciona {w!r}, que no es una función pública")
    for r in getattr(module, "READ_POST_TOOLS", set()):
        if r not in funcs:
            errors.append(f"READ_POST_TOOLS menciona {r!r}, que no es una función pública")
        elif r in module.WRITE_TOOLS:
            errors.append(f"{r!r} no puede estar en WRITE_TOOLS y en READ_POST_TOOLS a la vez")
    for key, value in getattr(module, "SETTINGS", {}).items():
        if not isinstance(key, str) or not FUNC_NAME_RE.match(key):
            errors.append(f"SETTINGS: la clave {key!r} debe ser snake_case ASCII")
        elif not isinstance(value, SETTING_TYPES):
            errors.append(f"SETTINGS[{key!r}]: el valor por defecto debe ser str, int, float o bool")
    for s, kwargs in module.SMOKE_TESTS.items():
        if s not in funcs:
            errors.append(f"SMOKE_TESTS menciona {s!r}, que no es una función pública")
        elif s in module.WRITE_TOOLS:
            errors.append(f"SMOKE_TESTS no puede incluir {s!r}: modifica datos")
        if not isinstance(kwargs, dict):
            errors.append(f"SMOKE_TESTS[{s!r}] debe ser un dict de argumentos")
    return errors


def merge_settings(module: ModuleType, overrides: dict[str, Any] | None) -> dict[str, Any]:
    """Ajustes efectivos de una web: los `SETTINGS` del módulo con los valores del usuario encima.

    Solo se aceptan las claves que el módulo declara y con el mismo tipo que su valor por
    defecto (un `int` vale donde se espera `float`). Lanza ValueError si algo no encaja.
    """
    defaults: dict[str, Any] = dict(getattr(module, "SETTINGS", {}))
    for key, value in (overrides or {}).items():
        if key not in defaults:
            known = ", ".join(sorted(defaults)) or "(ninguno)"
            raise ValueError(f"{module.SITE}: ajuste desconocido {key!r}; disponibles: {known}")
        expected = type(defaults[key])
        ok = isinstance(value, expected) and not (expected is not bool and isinstance(value, bool))
        if expected is float and isinstance(value, int) and not isinstance(value, bool):
            value, ok = float(value), True
        if not ok:
            raise ValueError(
                f"{module.SITE}: el ajuste {key!r} debe ser {expected.__name__}, no "
                f"{type(value).__name__}"
            )
        defaults[key] = value
    return defaults


class ToolPolicy:
    """Decide qué se expone y cómo. Esta versión por defecto lo expone todo sin preguntar.

    El servidor principal usa una subclase que lee la configuración local del usuario
    (`mcp_maker/config.py`); los servidores exportados pueden usar esta tal cual.
    """

    def enabled(self, site: str, function: str, writes: bool) -> bool:
        """Si la tool se registra. Las que no, no ocupan contexto del agente."""
        return True

    def permission(self, site: str, function: str, writes: bool) -> str:
        """`auto` (se ejecuta), `ask` (pide confirmación al usuario) u `off` (no se registra)."""
        return "auto"

    def settings(self, site: str) -> dict[str, Any]:
        """Valores del usuario para los `SETTINGS` de la web (se validan con `merge_settings`)."""
        return {}

    def allow_hint(self, site: str, function: str) -> str:
        """Cómo permitir una tool sin confirmación, para el error cuando el cliente no sabe pedirla."""
        return "cambia su permiso a 'auto' en la configuración del servidor"

    def audit(self, event: dict[str, Any]) -> None:
        """Recibe un evento por llamada (sin valores de argumentos). Por defecto no guarda nada."""


class Confirmation(BaseModel):
    """Respuesta que se pide al usuario antes de ejecutar una tool con permiso `ask`."""

    confirm: bool = Field(description="Marca para permitir esta acción")


def _preview_args(kwargs: dict[str, Any], limit: int = 600) -> str:
    text = json.dumps(kwargs, ensure_ascii=False, default=str)
    return text if len(text) <= limit else text[: limit - 3] + "..."


async def confirm_call(mcp_ctx: Any, name: str, site: str, writes: bool, kwargs: dict[str, Any],
                       allow_hint: str) -> None:
    """Pide al usuario que apruebe la llamada (elicitation de MCP). Lanza ToolError si no la aprueba.

    Si el cliente no admite confirmaciones, la llamada se rechaza: nunca se ejecuta una tool
    `ask` sin que una persona la haya aprobado.
    """
    session = None
    try:
        session = mcp_ctx.session if mcp_ctx is not None else None
    except Exception:  # Context sin petición en curso (llamada directa, tests)
        session = None
    params = getattr(session, "client_params", None)
    caps = getattr(params, "capabilities", None)
    if session is None or getattr(caps, "elicitation", None) is None:
        raise ToolError(
            f"{name} necesita la confirmación del usuario, pero este cliente MCP no admite "
            f"confirmaciones (elicitation). No se ha ejecutado. Para permitirla sin preguntar, "
            f"el usuario debe ejecutar: {allow_hint}"
        )
    what = "modificar datos en" if writes else "usar"
    message = f"¿Permitir que {name} vaya a {what} {site}?\nArgumentos: {_preview_args(kwargs)}"
    try:
        result = await mcp_ctx.elicit(message=message, schema=Confirmation)
    except Exception as e:
        raise ToolError(f"{name}: no se pudo pedir la confirmación ({error_message(e)}); "
                        f"no se ha ejecutado") from e
    if getattr(result, "action", None) != "accept" or not result.data.confirm:
        raise ToolError(f"{name}: el usuario no lo ha aprobado; no se ha ejecutado. No reintentes "
                        f"sin que lo pida.")


# --------------------------------------------------------------------------- navegador


def stealth_enabled() -> bool:
    """Modo sigiloso: solo si el usuario lo activa con `MCP_STEALTH=1` (en `.env`).

    Debe valer lo mismo para el login y para el servidor: la verificación de Cloudflare
    (`cf_clearance`) va ligada al user-agent con el que se resolvió.
    """
    return os.environ.get("MCP_STEALTH", "0").strip().lower() in ("1", "true", "yes", "on")


def stealth_launch_kwargs(launch_kwargs: dict[str, Any]) -> dict[str, Any]:
    """Añade a los argumentos de lanzamiento lo que quita las marcas de automatización."""
    kwargs = dict(launch_kwargs)
    args = list(kwargs.get("args") or [])
    if not any(a.startswith("--disable-blink-features") for a in args):
        args.append("--disable-blink-features=AutomationControlled")
    kwargs["args"] = args
    ignored = kwargs.get("ignore_default_args")
    if ignored is not True:
        ignored = list(ignored or [])
        if "--enable-automation" not in ignored:
            ignored.append("--enable-automation")
        kwargs["ignore_default_args"] = ignored
    return kwargs


def real_user_agent(user_agent: str) -> str:
    """El user-agent que enviaría el mismo navegador con ventana."""
    return user_agent.replace("HeadlessChrome", "Chrome")


async def _apply_stealth(context: Any) -> None:
    """En headless, hace que páginas y `context.request` usen el user-agent de Chrome normal."""
    page = context.pages[0] if context.pages else await context.new_page()
    ua = await page.evaluate("navigator.userAgent")
    real = real_user_agent(ua)
    if real == ua:
        return
    await context.set_extra_http_headers({"User-Agent": real})
    script = (
        "(() => { const ua = %s; const av = ua.replace(/^Mozilla\\//, '');"
        " Object.defineProperty(Navigator.prototype, 'userAgent', {get: () => ua});"
        " Object.defineProperty(Navigator.prototype, 'appVersion', {get: () => av}); })();"
    ) % json.dumps(real)
    await context.add_init_script(script)


async def challenge_present(page: Any) -> bool:
    """True si la página muestra un captcha o un reto antibot."""
    try:
        if any(h in f.url.lower() for f in page.frames for h in CHALLENGE_URL_HINTS):
            return True
        html = await page.content()
        if any(h in html for h in CHALLENGE_HTML_HINTS):
            return True
        body = await page.locator("body").inner_text(timeout=2_000)
        text = ((await page.title()) + " " + body[:5_000]).lower()
    except Exception as e:
        log.debug("no se pudo comprobar si hay reto: %s", error_message(e))
        return False
    return any(h in text for h in CHALLENGE_TEXT_HINTS)


async def wait_for_human(page: Any, timeout_s: float = 180.0, poll_s: float = 1.0) -> bool:
    """Espera a que el usuario resuelva el reto en la ventana. True si desaparece a tiempo."""
    deadline = time.monotonic() + timeout_s
    log.info("reto antibot en %s: esperando a que el usuario lo resuelva (%.0fs)", page.url, timeout_s)
    while time.monotonic() < deadline:
        if page.is_closed():
            return False
        if not await challenge_present(page):
            try:
                await page.wait_for_load_state("domcontentloaded", timeout=10_000)
            except Exception:
                pass
            return True
        await asyncio.sleep(poll_s)
    return False


def is_headless(context: Any) -> bool:
    """Si el contexto se abrió sin ventana (lo anota `launch_context`)."""
    return getattr(context, "_mcp_headless", True)


async def pass_challenge(page: Any, timeout_s: float = 180.0) -> None:
    """Para módulos: si la página muestra un reto, lo deja en manos del usuario.

    Con ventana (`HEADLESS = False`) espera a que lo resuelva; sin ventana, o si no lo resuelve a
    tiempo, lanza `CHALLENGE_REQUIRED` y el runtime indica cómo resolverlo con `mcp_maker.login`.
    """
    if not await challenge_present(page):
        return
    if not is_headless(page.context) and await wait_for_human(page, timeout_s):
        return
    raise RuntimeError(f"{CHALLENGE_REQUIRED}: la web pide verificación humana en {page.url}")


_FETCH_JS = """async ([url]) => {
  const r = await fetch(url, {credentials: 'include'});
  const headers = {};
  r.headers.forEach((v, k) => { headers[k] = v; });
  return {url: r.url, status: r.status, headers, body: await r.text()};
}"""


def _origin(url: str) -> str:
    from urllib.parse import urlsplit

    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}"


async def browser_fetch(context: Any, url: str, base_url: str | None = None) -> dict[str, Any]:
    """GET hecho por la propia página con `fetch` (código fijo, no lo escribe el agente).

    Sale con la huella completa del navegador (user-agent, client hints, TLS) y sus cookies,
    incluida `cf_clearance`, así que pasa donde `ctx.request` recibe el reto. Usa una pestaña de
    la misma web (o abre `base_url`, o la URL pedida). Devuelve url, status, headers y body.
    Lanza `CHALLENGE_REQUIRED` si la respuesta es un reto.
    """
    origin = _origin(url)
    page = next((p for p in context.pages if not p.is_closed() and _origin(p.url) == origin), None)
    if page is None:
        page = context.pages[0] if context.pages else await context.new_page()
        await page.goto(base_url or url, wait_until="domcontentloaded")
        await pass_challenge(page)
    result = await page.evaluate(_FETCH_JS, [url])
    if is_challenge_response(result["status"], result["headers"], result["body"]):
        raise RuntimeError(f"{CHALLENGE_REQUIRED}: la web pide verificación humana en {url}")
    return result



class ProfileLock:
    """Bloqueo exclusivo de un perfil, en `<perfil>.lock` junto a la carpeta del perfil.

    Chromium no lo garantiza en todos los sistemas: en Linux rechaza abrir un perfil en uso,
    pero en Windows puede abrirlo dos veces y corromper las cookies. El bloqueo es del sistema
    operativo (fcntl/msvcrt), así que se libera solo si el proceso muere.
    """

    def __init__(self, user_data_dir: Path):
        user_data_dir = Path(user_data_dir)
        self.path = user_data_dir.with_name(user_data_dir.name + ".lock")
        self._fh: Any = None

    def acquire(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fh = open(self.path, "a+b")
        try:
            if os.name == "nt":
                import msvcrt

                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            fh.close()
            raise RuntimeError(
                f"el perfil {self.path.with_suffix('')} ya está abierto. Un perfil solo puede "
                f"usarlo un proceso a la vez: cierra el grabador, el login u otro servidor que "
                f"lo esté usando."
            ) from None
        self._fh = fh

    def release(self) -> None:
        if self._fh is None:
            return
        try:
            if os.name == "nt":
                import msvcrt

                self._fh.seek(0)
                msvcrt.locking(self._fh.fileno(), msvcrt.LK_UNLCK, 1)
        except OSError:
            pass
        self._fh.close()
        self._fh = None


async def launch_context(
    playwright: Any, user_data_dir: Path, *, headless: bool, **launch_kwargs: Any
) -> Any:
    """Abre un contexto persistente de Chromium sobre `user_data_dir`, con bloqueo exclusivo.

    El bloqueo se libera al cerrar el contexto. `MCP_CHROMIUM_PATH` permite usar un ejecutable
    de Chromium concreto y `MCP_BROWSER_CHANNEL` un navegador instalado (`chrome`, `msedge`).
    Con el modo sigiloso (`MCP_STEALTH`) se quitan las marcas de automatización.
    `launch_kwargs` se pasan a `launch_persistent_context`.
    """
    user_data_dir = Path(user_data_dir)
    user_data_dir.mkdir(parents=True, exist_ok=True)
    lock = ProfileLock(user_data_dir)
    lock.acquire()
    kwargs: dict[str, Any] = dict(launch_kwargs)
    if exe := os.environ.get("MCP_CHROMIUM_PATH"):
        kwargs["executable_path"] = exe
    elif channel := os.environ.get("MCP_BROWSER_CHANNEL"):
        kwargs.setdefault("channel", channel)
    stealth = stealth_enabled()
    if stealth:
        kwargs = stealth_launch_kwargs(kwargs)
    try:
        context = await playwright.chromium.launch_persistent_context(
            str(user_data_dir), headless=headless, **kwargs
        )
    except Exception as e:
        lock.release()
        raise RuntimeError(launch_error_message(user_data_dir, e)) from e
    context.on("close", lambda *_: lock.release())
    context._mcp_headless = headless
    if stealth and headless:
        try:
            await _apply_stealth(context)
        except Exception as e:
            log.warning("no se pudo aplicar el modo sigiloso: %s", error_message(e))
    return context


def launch_error_message(user_data_dir: Path, exc: BaseException) -> str:
    """Explica por qué no arrancó Chromium. El perfil en uso ya lo detecta `ProfileLock`
    antes de llegar aquí, así que no se da por hecho que sea esa la causa."""
    detail = error_message(exc).splitlines()[0]
    if "executable doesn't exist" in detail.lower():
        return (
            "Chromium no está instalado para Playwright: ejecuta `python -m playwright install "
            "chromium` con el entorno virtual del proyecto activado (o define MCP_CHROMIUM_PATH "
            f"con un ejecutable de Chromium). Detalle: {detail}"
        )
    return (
        f"no se pudo abrir Chromium con el perfil {user_data_dir}. Si otro proceso (explorador, "
        f"login, grabador, servidor) lo está usando, ciérralo. Detalle: {detail}"
    )


class ApiContext:
    """Contexto ligero para módulos de API (`BROWSER = False`): sin Chromium ni perfil.

    Solo ofrece `ctx.request` (un APIRequestContext de Playwright), así que el código de las
    funciones es el mismo que en un módulo con navegador.
    """

    def __init__(self, request: Any):
        self.request = request

    async def close(self) -> None:
        await self.request.dispose()


class BrowserPool:
    """Un contexto por web, abierto la primera vez que se necesita.

    Persistente de Chromium (con el perfil y la sesión del usuario) para los módulos normales,
    o `ApiContext` para los que declaran `BROWSER = False`.
    """

    def __init__(self, profile_dir: Callable[[str], Path]):
        self._profile_dir = profile_dir
        self._pw: Any = None
        self._contexts: dict[str, Any] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        self._pw_lock = asyncio.Lock()

    async def get(self, module: ModuleType) -> Any:
        site = module.SITE
        lock = self._locks.setdefault(site, asyncio.Lock())
        async with lock:
            if site in self._contexts:
                return self._contexts[site]
            async with self._pw_lock:
                if self._pw is None:
                    from playwright.async_api import async_playwright

                    self._pw = await async_playwright().start()
            if getattr(module, "BROWSER", True) is False:
                log.info("contexto de API para %s (sin navegador)", site)
                ctx = ApiContext(await self._pw.request.new_context())
                self._contexts[site] = ctx
                return ctx
            path = self._profile_dir(site)
            headless = getattr(module, "HEADLESS", True)
            log.info("abriendo perfil de %s en %s (headless=%s)", site, path, headless)
            ctx = await launch_context(self._pw, path, headless=headless)
            ctx.on("close", lambda *_: self._contexts.pop(site, None))
            self._contexts[site] = ctx
            return ctx

    async def close(self) -> None:
        for site, ctx in list(self._contexts.items()):
            try:
                await ctx.close()
            except Exception as e:
                log.warning("error al cerrar el contexto de %s: %s", site, e)
        self._contexts.clear()
        if self._pw is not None:
            await self._pw.stop()
            self._pw = None


class RateLimiter:
    """Garantiza al menos `interval` segundos entre dos usos consecutivos (llamadas o peticiones)."""

    def __init__(self, interval: float):
        self.interval = float(interval)
        self._lock = asyncio.Lock()
        self._last = float("-inf")

    async def wait(self) -> None:
        async with self._lock:
            delay = self._last + self.interval - time.monotonic()
            if delay > 0:
                await asyncio.sleep(delay)
            self._last = time.monotonic()


# La primera petición de cada llamada no espera: la llamada ya esperó al empezar.
_FIRST_REQUEST_FREE: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "mcp_maker_first_request_free", default=False
)
_REQUEST_METHODS = {"get", "post", "put", "patch", "delete", "head", "fetch"}


async def begin_call(limiter: RateLimiter) -> None:
    """Espera el intervalo de la web al empezar una llamada; su primera petición sale sin esperar."""
    await limiter.wait()
    _FIRST_REQUEST_FREE.set(True)


class _ThrottledRequest:
    """Envuelve `ctx.request`: cada petición respeta `MIN_INTERVAL_S` de la web.

    Así las funciones que hacen varias peticiones en una sola llamada (paginación, consultas
    compuestas) tampoco superan el ritmo permitido.
    """

    def __init__(self, request: Any, limiter: RateLimiter):
        self._request = request
        self._limiter = limiter

    def __getattr__(self, name: str) -> Any:
        attr = getattr(self._request, name)
        if name not in _REQUEST_METHODS:
            return attr

        async def throttled(*args: Any, **kwargs: Any) -> Any:
            if _FIRST_REQUEST_FREE.get():
                _FIRST_REQUEST_FREE.set(False)
            else:
                await self._limiter.wait()
            return await attr(*args, **kwargs)

        return throttled


class ThrottledContext:
    """Contexto que se pasa a las funciones: igual que el real, pero con `request` limitado.

    `ctx.settings` tiene los ajustes efectivos de la web (`SETTINGS` del módulo + usuario).

    Las páginas (`ctx.new_page()` y la navegación) no pasan por aquí; el intervalo entre
    llamadas a tools sí se aplica siempre.
    """

    def __init__(self, ctx: Any, limiter: RateLimiter, settings: dict[str, Any] | None = None):
        self._ctx = ctx
        request = getattr(ctx, "request", None)
        self.request = _ThrottledRequest(request, limiter) if request is not None else None
        self.settings: dict[str, Any] = dict(settings or {})

    def __getattr__(self, name: str) -> Any:
        return getattr(self._ctx, name)

    def __repr__(self) -> str:
        return repr(self._ctx)

    def __str__(self) -> str:
        return str(self._ctx)


# --------------------------------------------------------------------------- tools


def _make_tool(
    fn: Callable[..., Any],
    module: ModuleType,
    name: str,
    get_context: Callable[[ModuleType], Any],
    limiter: RateLimiter,
    login_hint: str,
    *,
    policy: ToolPolicy | None = None,
    permission: str = "auto",
    settings: dict[str, Any] | None = None,
) -> Callable[..., Any]:
    """Envuelve `fn(ctx, ...)` en `tool(...)`: inyecta el contexto y oculta `ctx` del esquema.

    Con `permission="ask"` pide confirmación al usuario antes de ejecutar. Cada llamada se
    notifica a `policy.audit` con el resultado, sin los valores de los argumentos.
    """
    policy = policy or ToolPolicy()
    hints = typing.get_type_hints(fn)
    sig = inspect.signature(fn)
    params = [
        p.replace(annotation=hints.get(p.name, p.annotation))
        for p in list(sig.parameters.values())[1:]
    ]
    ret = hints.get("return", sig.return_annotation)
    site = module.SITE
    writes = fn.__name__ in module.WRITE_TOOLS
    settings = dict(settings or {})

    def audit(outcome: str, started: float, kwargs: dict[str, Any]) -> None:
        try:
            policy.audit({
                "ts": round(time.time(), 3), "tool": name, "site": site, "function": fn.__name__,
                "write": writes, "permission": permission, "outcome": outcome,
                "seconds": round(time.monotonic() - started, 3), "args": sorted(kwargs),
            })
        except Exception as e:  # el registro nunca debe romper la tool
            log.warning("no se pudo registrar la llamada a %s: %s", name, e)

    async def tool(**kwargs: Any) -> Any:
        mcp_ctx = kwargs.pop(MCP_CTX_PARAM, None)
        started = time.monotonic()
        if permission == "ask":
            try:
                await confirm_call(mcp_ctx, name, site, writes, kwargs,
                                   policy.allow_hint(site, fn.__name__))
            except ToolError:
                audit("denied", started, kwargs)
                raise
        try:
            await begin_call(limiter)
            ctx = ThrottledContext(await get_context(module), limiter, settings)
            result = await fn(ctx, **kwargs)
        except ToolError:
            audit("error", started, kwargs)
            raise
        except Exception as e:
            msg = error_message(e)
            log.warning("%s falló: %s", name, msg)
            category = error_category(msg)
            if category:
                msg += ". " + ERROR_HINTS[category].format(login=login_hint.format(site=site))
            audit(category.lower() if category else "error", started, kwargs)
            raise ToolError(msg) from e
        log.info("%s ok en %.2fs", name, time.monotonic() - started)
        audit("ok", started, kwargs)
        return result

    # FastMCP inyecta su Context en el parámetro anotado con Context y lo quita del esquema.
    ctx_param = inspect.Parameter(MCP_CTX_PARAM, inspect.Parameter.KEYWORD_ONLY, default=None,
                                  annotation=Context)
    exposed = params + [ctx_param]

    tool.__name__ = fn.__name__
    tool.__qualname__ = fn.__name__
    tool.__doc__ = inspect.cleandoc(fn.__doc__ or "")
    tool.__signature__ = sig.replace(parameters=exposed, return_annotation=ret)  # type: ignore[attr-defined]
    tool.__annotations__ = {p.name: p.annotation for p in exposed} | {"return": ret}
    return tool


def create_server(
    modules: Iterable[ModuleType],
    *,
    profile_dir: Callable[[str], Path],
    prefix_tools: bool = True,
    name: str = "mcp-maker",
    instructions: str | None = None,
    login_hint: str = DEFAULT_LOGIN_HINT,
    pool: Any = None,
    policy: ToolPolicy | None = None,
) -> FastMCP:
    """Crea un servidor FastMCP con las funciones públicas de cada módulo como tools.

    - `profile_dir(site)` devuelve la carpeta del perfil persistente de cada web.
    - `prefix_tools=True` → tools `<site>__<función>` (servidor principal);
      `False` → solo `<función>` (servidores exportados de una sola web).
    - `pool` permite inyectar otro proveedor de contextos (tests); debe tener
      `async get(module)` y `async close()`.
    - `policy` decide qué tools se registran, su permiso, los ajustes y la auditoría (por
      defecto, `ToolPolicy()`: todo expuesto y sin confirmación).
    Lanza ValueError si algún módulo no cumple el contrato, hay nombres repetidos o los ajustes
    del usuario no encajan con los `SETTINGS` del módulo.
    """
    modules = list(modules)
    policy = policy or ToolPolicy()
    pool = pool or BrowserPool(profile_dir)

    @asynccontextmanager
    async def lifespan(_server: FastMCP):
        try:
            yield {}
        finally:
            await pool.close()

    server = FastMCP(name, instructions=instructions, lifespan=lifespan)
    seen_sites: set[str] = set()
    seen_tools: set[str] = set()
    for module in modules:
        errors = validate_module(module, prefix_tools)
        if errors:
            raise ValueError(f"{module.__name__}: " + "; ".join(errors))
        if module.SITE in seen_sites:
            raise ValueError(f"SITE {module.SITE!r} repetido")
        seen_sites.add(module.SITE)
        limiter = RateLimiter(module.MIN_INTERVAL_S)
        settings = merge_settings(module, policy.settings(module.SITE))
        for fname, fn in public_functions(module).items():
            tname = tool_name(module.SITE, fname, prefix_tools)
            if tname in seen_tools:
                raise ValueError(f"tool {tname!r} repetida")
            seen_tools.add(tname)
            writes = fname in module.WRITE_TOOLS
            if not policy.enabled(module.SITE, fname, writes):
                log.debug("tool desactivada: %s", tname)
                continue
            permission = policy.permission(module.SITE, fname, writes)
            if permission not in PERMISSIONS:
                raise ValueError(f"{tname}: permiso {permission!r} no válido (off, ask o auto)")
            if permission == "off":
                log.debug("tool con permiso off: %s", tname)
                continue
            annotations = ToolAnnotations(
                readOnlyHint=not writes,
                destructiveHint=writes,
                openWorldHint=True,
            )
            server.add_tool(
                _make_tool(fn, module, tname, pool.get, limiter, login_hint,
                           policy=policy, permission=permission, settings=settings),
                name=tname,
                description=inspect.cleandoc(fn.__doc__ or ""),
                annotations=annotations,
            )
            log.debug("tool registrada: %s (%s, %s)", tname,
                      "escritura" if writes else "lectura", permission)
    return server
