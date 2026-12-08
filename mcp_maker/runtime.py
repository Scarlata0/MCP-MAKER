"""Núcleo del runtime de MCP-MAKER: convierte módulos de web en un servidor MCP (FastMCP).

IMPORTANTE: este archivo debe ser AUTOCONTENIDO. Solo puede importar la biblioteca estándar,
`mcp` y `playwright`, nunca otros módulos de `mcp_maker`, porque el exportador (Fase 5) lo copia
tal cual dentro de cada servidor independiente.

Qué hace:
- Valida cada módulo contra docs/CONTRATO_SITES.md.
- Registra cada función async pública como tool (`<site>__<función>` o solo `<función>`), sin el
  parámetro `ctx` en el esquema, con el docstring como descripción y anotaciones
  `readOnlyHint`/`destructiveHint` según `WRITE_TOOLS`.
- Abre de forma perezosa un contexto persistente de Chromium por web y lo reutiliza.
- Aplica `MIN_INTERVAL_S` entre llamadas a la misma web.
- Convierte las excepciones en errores de tool legibles. Los logs van a stderr, nunca a stdout.
"""

from __future__ import annotations

import asyncio
import contextvars
import inspect
import logging
import os
import re
import sys
import time
import typing
from collections.abc import Callable, Iterable
from contextlib import asynccontextmanager
from pathlib import Path
from types import ModuleType
from typing import Any

from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from mcp.types import ToolAnnotations

log = logging.getLogger("mcp_maker")

TOOL_NAME_RE = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")
FUNC_NAME_RE = re.compile(r"^[a-z][a-z0-9_]*$")
SITE_RE = re.compile(r"^[a-z0-9][a-z0-9_]{0,40}$")
SESSION_EXPIRED = "SESSION_EXPIRED"
DEFAULT_LOGIN_HINT = "python -m mcp_maker.login {site}"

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

    for w in module.WRITE_TOOLS:
        if w not in funcs:
            errors.append(f"WRITE_TOOLS menciona {w!r}, que no es una función pública")
    for s, kwargs in module.SMOKE_TESTS.items():
        if s not in funcs:
            errors.append(f"SMOKE_TESTS menciona {s!r}, que no es una función pública")
        elif s in module.WRITE_TOOLS:
            errors.append(f"SMOKE_TESTS no puede incluir {s!r}: modifica datos")
        if not isinstance(kwargs, dict):
            errors.append(f"SMOKE_TESTS[{s!r}] debe ser un dict de argumentos")
    return errors


# --------------------------------------------------------------------------- navegador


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
    de Chromium concreto. `launch_kwargs` se pasan a `launch_persistent_context`.
    """
    user_data_dir = Path(user_data_dir)
    user_data_dir.mkdir(parents=True, exist_ok=True)
    lock = ProfileLock(user_data_dir)
    lock.acquire()
    kwargs: dict[str, Any] = dict(launch_kwargs)
    if exe := os.environ.get("MCP_CHROMIUM_PATH"):
        kwargs["executable_path"] = exe
    try:
        context = await playwright.chromium.launch_persistent_context(
            str(user_data_dir), headless=headless, **kwargs
        )
    except Exception as e:
        lock.release()
        raise RuntimeError(launch_error_message(user_data_dir, e)) from e
    context.on("close", lambda *_: lock.release())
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

    Las páginas (`ctx.new_page()` y la navegación) no pasan por aquí; el intervalo entre
    llamadas a tools sí se aplica siempre.
    """

    def __init__(self, ctx: Any, limiter: RateLimiter):
        self._ctx = ctx
        request = getattr(ctx, "request", None)
        self.request = _ThrottledRequest(request, limiter) if request is not None else None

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
) -> Callable[..., Any]:
    """Envuelve `fn(ctx, ...)` en `tool(...)`: inyecta el contexto y oculta `ctx` del esquema."""
    hints = typing.get_type_hints(fn)
    sig = inspect.signature(fn)
    params = [
        p.replace(annotation=hints.get(p.name, p.annotation))
        for p in list(sig.parameters.values())[1:]
    ]
    ret = hints.get("return", sig.return_annotation)
    site = module.SITE

    async def tool(**kwargs: Any) -> Any:
        started = time.monotonic()
        try:
            await begin_call(limiter)
            ctx = ThrottledContext(await get_context(module), limiter)
            result = await fn(ctx, **kwargs)
        except ToolError:
            raise
        except Exception as e:
            msg = error_message(e)
            log.warning("%s falló: %s", name, msg)
            if msg.startswith(SESSION_EXPIRED):
                msg += f". Inicia sesión de nuevo con: {login_hint.format(site=site)}"
            raise ToolError(msg) from e
        log.info("%s ok en %.2fs", name, time.monotonic() - started)
        return result

    tool.__name__ = fn.__name__
    tool.__qualname__ = fn.__name__
    tool.__doc__ = inspect.cleandoc(fn.__doc__ or "")
    tool.__signature__ = sig.replace(parameters=params, return_annotation=ret)  # type: ignore[attr-defined]
    tool.__annotations__ = {p.name: p.annotation for p in params} | {"return": ret}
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
) -> FastMCP:
    """Crea un servidor FastMCP con las funciones públicas de cada módulo como tools.

    - `profile_dir(site)` devuelve la carpeta del perfil persistente de cada web.
    - `prefix_tools=True` → tools `<site>__<función>` (servidor principal);
      `False` → solo `<función>` (servidores exportados de una sola web).
    - `pool` permite inyectar otro proveedor de contextos (tests); debe tener
      `async get(module)` y `async close()`.
    Lanza ValueError si algún módulo no cumple el contrato o hay nombres repetidos.
    """
    modules = list(modules)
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
        for fname, fn in public_functions(module).items():
            tname = tool_name(module.SITE, fname, prefix_tools)
            if tname in seen_tools:
                raise ValueError(f"tool {tname!r} repetida")
            seen_tools.add(tname)
            writes = fname in module.WRITE_TOOLS
            annotations = ToolAnnotations(
                readOnlyHint=not writes,
                destructiveHint=writes,
                openWorldHint=True,
            )
            server.add_tool(
                _make_tool(fn, module, tname, pool.get, limiter, login_hint),
                name=tname,
                description=inspect.cleandoc(fn.__doc__ or ""),
                annotations=annotations,
            )
            log.debug("tool registrada: %s (%s)", tname, "escritura" if writes else "lectura")
    return server
