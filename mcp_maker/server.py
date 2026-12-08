"""Servidor MCP principal (stdio): carga todos los sites/*.py y los expone como tools.

Uso: python -m mcp_maker.server

Los módulos que no se pueden importar o no cumplen el contrato se omiten con un aviso en
stderr; el resto de webs sigue funcionando.

La configuración local (`config.toml`, ver `mcp_maker/config.py`) decide qué webs y tools se
cargan, qué escrituras piden confirmación al usuario y los ajustes de cada web. Las llamadas se
anotan en `logs/audit.jsonl` (sin los valores de los argumentos).
"""

from __future__ import annotations

import importlib
import logging
import pkgutil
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


def main() -> None:
    configure_logging()
    paths.load_env()
    build_server().run("stdio")


if __name__ == "__main__":
    main()
