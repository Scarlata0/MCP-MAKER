"""Servidor MCP principal (stdio): carga todos los sites/*.py y los expone como tools.

Uso:
  python -m mcp_maker.server                          stdio (lo arranca Claude Code)
  python -m mcp_maker.server --http [--host H] [--port P]   Streamable HTTP en /mcp (Fase 4)
  python -m mcp_maker.server --new-token              genera un token para MCP_MAKER_TOKEN

En modo HTTP el token (`MCP_MAKER_TOKEN`, en .env) es obligatorio en cada petición
(`Authorization: Bearer <token>`); sin él el servidor no arranca. Por defecto solo escucha en
127.0.0.1: otra interfaz hay que pedirla con --host (pensado para una VM en red privada).

Los módulos que no se pueden importar o no cumplen el contrato se omiten con un aviso en
stderr; el resto de webs sigue funcionando.

La configuración local (`config.toml`, ver `mcp_maker/config.py`) decide qué webs y tools se
cargan, qué escrituras piden confirmación al usuario y los ajustes de cada web. Las llamadas se
anotan en `logs/audit.jsonl` (sin los valores de los argumentos).
"""

from __future__ import annotations

import argparse
import hmac
import importlib
import logging
import os
import pkgutil
import secrets
import sys
from types import ModuleType

import sites
from mcp_maker import config, paths
from mcp_maker.lint import lint_module
from mcp_maker.runtime import configure_logging, create_server, merge_settings, validate_module

log = logging.getLogger("mcp_maker")

INSTRUCTIONS = (
    "Tools generadas por MCP-MAKER: cada una usa una web concreta con la sesión del navegador "
    "del usuario. Se llaman <web>__<función>. Si una tool devuelve SESSION_EXPIRED, pide al "
    "usuario que inicie sesión con el comando indicado; no reintentes en bucle. Algunas tools "
    "piden confirmación al usuario antes de ejecutarse: si la rechaza, no insistas."
)


def site_names() -> list[str]:
    """Nombres de los módulos de sites/ que se cargan (los que empiezan por '_' no)."""
    return sorted(m.name for m in pkgutil.iter_modules(sites.__path__) if not m.name.startswith("_"))


def import_site(name: str) -> ModuleType:
    """Importa sites.<name>. Lanza ImportError/ValueError si no existe o no es válido."""
    paths.check_site(name)
    return importlib.import_module(f"sites.{name}")


def load_sites(only: str | None = None) -> tuple[list[ModuleType], dict[str, str]]:
    """Importa, valida y analiza (`lint`) los módulos de sites/.

    Devuelve (módulos válidos, {nombre: error}). Los avisos del análisis van a stderr.
    """
    names = [only] if only else site_names()
    modules: list[ModuleType] = []
    problems: dict[str, str] = {}
    for name in names:
        try:
            module = import_site(name)
        except Exception as e:
            problems[name] = f"no se pudo importar: {type(e).__name__}: {e}"
            continue
        errors = validate_module(module, prefix_tools=True)
        report = lint_module(module)
        for warning in report.warnings:
            log.warning("sites/%s.py: %s", name, warning)
        if errors:
            problems[name] = "; ".join(errors)
        elif report.errors:
            problems[name] = "análisis estático: " + "; ".join(report.errors)
        elif module.SITE != name:
            problems[name] = f"SITE={module.SITE!r} debe coincidir con el nombre del archivo"
        else:
            modules.append(module)
    return modules, problems


def build_server(cfg: config.Config | None = None, audit_file=None):
    cfg = cfg if cfg is not None else config.load_or_default()
    modules, problems = load_sites()
    for name, problem in problems.items():
        log.warning("se omite sites/%s.py: %s", name, problem)
    disabled = [m.SITE for m in modules if not cfg.site_enabled(m.SITE)]
    modules = [m for m in modules if cfg.site_enabled(m.SITE)]
    for module in list(modules):
        try:
            merge_settings(module, cfg.site(module.SITE).settings)
        except ValueError as e:  # un ajuste de config.toml que no encaja con el módulo
            log.warning("se omite %s: %s", module.SITE, e)
            modules.remove(module)
    log.info("webs cargadas: %s", ", ".join(m.SITE for m in modules) or "(ninguna)")
    if disabled:
        log.info("webs desactivadas en %s: %s", config.CONFIG_FILE, ", ".join(disabled))
    policy = config.ConfigPolicy(cfg, modules, audit_file=audit_file or config.audit_path())
    return create_server(
        modules,
        profile_dir=paths.profile_dir,
        prefix_tools=True,
        name="mcp-maker",
        instructions=INSTRUCTIONS,
        policy=policy,
    )


# --------------------------------------------------------------------------- HTTP (Fase 4)

TOKEN_ENV = "MCP_MAKER_TOKEN"
MIN_TOKEN_LEN = 32
DEFAULT_HTTP_PORT = 8765
LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "::1")


class BearerTokenMiddleware:
    """ASGI: exige `Authorization: Bearer <token>` en cada petición HTTP (401 si falta o no
    coincide). La comparación es de tiempo constante. El resto de mensajes (lifespan) pasan."""

    def __init__(self, app, token: str):
        self.app = app
        self._token = token.encode()

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            headers = dict(scope.get("headers") or [])
            auth = headers.get(b"authorization", b"")
            scheme, _, value = auth.partition(b" ")
            if scheme.lower() != b"bearer" or not hmac.compare_digest(value.strip(), self._token):
                log.warning("petición HTTP rechazada sin token válido desde %s",
                            (scope.get("client") or ("?",))[0])
                body = b'{"error":"unauthorized","detail":"falta el token o no es valido"}'
                await send({"type": "http.response.start", "status": 401, "headers": [
                    (b"content-type", b"application/json"),
                    (b"www-authenticate", b'Bearer realm="mcp-maker"'),
                    (b"content-length", str(len(body)).encode()),
                ]})
                await send({"type": "http.response.body", "body": body})
                return
        await self.app(scope, receive, send)


def check_token(token: str | None) -> str:
    """Devuelve el token si es válido; si no, lanza ValueError con lo que hay que hacer."""
    if not token:
        raise ValueError(
            f"falta {TOKEN_ENV}: el modo HTTP exige un token. Genera uno con "
            f"`python -m mcp_maker.server --new-token` y añádelo al archivo .env como "
            f"{TOKEN_ENV}=<token>"
        )
    if len(token) < MIN_TOKEN_LEN or token.strip() != token:
        raise ValueError(f"{TOKEN_ENV} es demasiado corto: usa al menos {MIN_TOKEN_LEN} caracteres "
                         f"(`python -m mcp_maker.server --new-token`)")
    return token


def http_app(server, token: str, host: str = "127.0.0.1"):
    """App ASGI (Streamable HTTP en /mcp) protegida con el token.

    En 127.0.0.1 FastMCP activa la protección contra DNS rebinding (solo acepta Host locales).
    En otra interfaz se desactiva, porque los clientes llegan con la IP de la VM como Host; el
    token sigue siendo obligatorio en todas las peticiones.
    """
    from mcp.server.transport_security import TransportSecuritySettings

    if host not in LOOPBACK_HOSTS:
        server.settings.transport_security = TransportSecuritySettings(
            enable_dns_rebinding_protection=False)
    return BearerTokenMiddleware(server.streamable_http_app(), check_token(token))


def run_http(host: str, port: int) -> None:
    import uvicorn

    token = check_token(os.environ.get(TOKEN_ENV))
    if host not in LOOPBACK_HOSTS:
        log.warning("escuchando en %s: el servidor es accesible desde la red. Úsalo solo en una "
                    "red privada (PC ↔ VM), nunca expuesto a la LAN ni a internet", host)
    app = http_app(build_server(), token, host)
    log.info("servidor MCP en http://%s:%d/mcp (token obligatorio)", host, port)
    uvicorn.run(app, host=host, port=port, log_level="warning")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m mcp_maker.server",
                                     description="Servidor MCP principal de MCP-MAKER.")
    parser.add_argument("--http", action="store_true",
                        help=f"Streamable HTTP en /mcp con token ({TOKEN_ENV}) en vez de stdio")
    parser.add_argument("--host", default="127.0.0.1",
                        help="interfaz en modo HTTP (por defecto 127.0.0.1; otra IP la expone a la red)")
    parser.add_argument("--port", type=int, default=DEFAULT_HTTP_PORT,
                        help=f"puerto en modo HTTP (por defecto {DEFAULT_HTTP_PORT})")
    parser.add_argument("--new-token", action="store_true",
                        help="imprime un token aleatorio para MCP_MAKER_TOKEN y sale")
    ns = parser.parse_args(argv)
    if ns.new_token:
        print(secrets.token_urlsafe(32))
        return
    if (ns.host != "127.0.0.1" or ns.port != DEFAULT_HTTP_PORT) and not ns.http:
        parser.error("--host y --port solo tienen sentido con --http")
    configure_logging()
    paths.load_env()
    if not ns.http:
        build_server().run("stdio")
        return
    try:
        run_http(ns.host, ns.port)
    except ValueError as e:
        log.error("%s", e)
        sys.exit(2)


if __name__ == "__main__":
    main()
