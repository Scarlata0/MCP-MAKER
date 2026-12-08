"""Gestiona qué webs y tools carga el servidor, sus permisos y sus ajustes (`config.toml`).

Uso:
  python -m mcp_maker.tools list [site]                       estado de webs, tools y permisos
  python -m mcp_maker.tools enable <site> [tool]              activa una web o una tool
  python -m mcp_maker.tools disable <site> [tool]             desactiva una web o una tool
  python -m mcp_maker.tools permission <site> <tool|writes> <off|ask|auto>
  python -m mcp_maker.tools review <site>                     aprueba el código actual del módulo
  python -m mcp_maker.tools settings <site> [clave=valor ...] ve o cambia los ajustes de la web
  python -m mcp_maker.tools log [n]                           últimas llamadas a tools

Lo que se desactiva no se registra en el servidor y no ocupa contexto del agente.
Permisos: `auto` se ejecuta sin preguntar; `ask` pide confirmación al usuario en el cliente
MCP; `off` no se registra. Por defecto, las lecturas son `auto` y las escrituras `ask`.

Dar `auto` a una escritura y aprobar un módulo (`review`) solo se puede hacer desde una consola
interactiva: así el agente no puede concederse permisos a sí mismo. Si el módulo cambia después,
sus escrituras vuelven a pedir confirmación hasta que lo apruebes otra vez.

Los cambios se aplican al reiniciar el servidor MCP (reinicia Claude Code).
"""

from __future__ import annotations

import argparse
import json
import sys
from types import ModuleType
from typing import Any

from mcp_maker import config, paths
from mcp_maker.lint import lint_module
from mcp_maker.runtime import PERMISSIONS, merge_settings, public_functions

WRITES_KEY = "writes"


class UsageError(Exception):
    """Error de uso que se muestra al usuario sin traza."""


def _module(site: str) -> ModuleType:
    from mcp_maker.server import load_sites

    paths.check_site(site)
    modules, problems = load_sites(site)
    if problems:
        raise UsageError(f"sites/{site}.py no se puede cargar: {problems[site]}")
    return modules[0]


def _check_tool(module: ModuleType, tool: str) -> None:
    funcs = public_functions(module)
    if tool not in funcs:
        raise UsageError(f"{module.SITE} no tiene la tool {tool!r}. Disponibles: "
                         f"{', '.join(sorted(funcs))}")


def _require_console(action: str) -> None:
    """Las acciones que conceden permisos exigen una persona en una consola interactiva."""
    if not sys.stdin.isatty():
        raise UsageError(
            f"{action} solo se puede hacer desde una consola interactiva (no desde el agente). "
            f"Ejecútalo tú en la consola."
        )
    answer = input(f"{action}. ¿Confirmas? [s/N] ").strip().lower()
    if answer not in ("s", "si", "sí", "y", "yes"):
        raise UsageError("cancelado")


def _parse_value(text: str) -> Any:
    try:
        return json.loads(text)
    except ValueError:
        return text


# --------------------------------------------------------------------------- comandos


def cmd_list(cfg: config.Config, site: str | None) -> str:
    from mcp_maker.server import load_sites

    modules, problems = load_sites(site)
    lines = [f"Configuración: {config.config_path()}"
             + ("" if config.config_path().is_file() else " (no existe: valores por defecto)"),
             f"Escrituras por defecto: {cfg.writes}"]
    for module in modules:
        sc = cfg.site(module.SITE)
        fp = config.fingerprint(module)
        state = "activa" if sc.enabled else "DESACTIVADA"
        review = ""
        if module.WRITE_TOOLS:
            review = ("; módulo aprobado" if sc.reviewed and sc.reviewed == fp
                      else "; módulo cambiado desde la aprobación" if sc.reviewed
                      else "; módulo sin aprobar")
        lines += ["", f"{module.SITE} ({state}; huella {fp or '?'}{review})"]
        for fname in sorted(public_functions(module)):
            writes = fname in module.WRITE_TOOLS
            configured = cfg.configured_permission(module.SITE, fname, writes)
            perm = cfg.permission(module.SITE, fname, writes, fp)
            if not sc.enabled or fname in sc.disabled_tools or perm == "off":
                status = "no se carga"
            elif perm != configured:
                status = f"{perm} (pide confirmación: módulo sin aprobar; usa `review`)"
            else:
                status = perm
            kind = "escritura" if writes else "lectura"
            lines.append(f"  {module.SITE}__{fname:<34} {kind:<10} {status}")
        if getattr(module, "SETTINGS", None):
            effective = merge_settings(module, {k: v for k, v in sc.settings.items()
                                                if k in module.SETTINGS})
            lines.append("  ajustes: " + ", ".join(f"{k}={v!r}" for k, v in effective.items()))
    for name, problem in problems.items():
        lines += ["", f"{name}: NO VÁLIDO ({problem})"]
    unknown = sorted(set(cfg.sites) - {m.SITE for m in modules} - set(problems))
    if unknown and not site:
        lines += ["", f"Aviso: config.toml menciona webs que no existen en sites/: {', '.join(unknown)}"]
    return "\n".join(lines)


def cmd_enable(cfg: config.Config, site: str, tool: str | None, enabled: bool) -> str:
    module = _module(site)
    sc = cfg.edit(site)
    if tool is None:
        sc.enabled = enabled
        return f"{site}: web {'activada' if enabled else 'desactivada'}"
    _check_tool(module, tool)
    if enabled:
        sc.disabled_tools = [t for t in sc.disabled_tools if t != tool]
    elif tool not in sc.disabled_tools:
        sc.disabled_tools.append(tool)
    note = "" if sc.enabled or not enabled else " (la web sigue desactivada: `enable " + site + "`)"
    return f"{site}__{tool}: {'activada' if enabled else 'desactivada'}{note}"


def cmd_permission(cfg: config.Config, site: str, target: str, perm: str) -> str:
    if perm not in PERMISSIONS:
        raise UsageError(f"permiso {perm!r} no válido: usa {', '.join(PERMISSIONS)}")
    module = _module(site)
    is_write = target == WRITES_KEY or target in module.WRITE_TOOLS
    if target != WRITES_KEY:
        _check_tool(module, target)
    fp = config.fingerprint(module)
    if perm == "auto" and is_write:
        what = "todas las escrituras de " + site if target == WRITES_KEY else f"{site}__{target}"
        _require_console(f"Permitir que {what} se ejecute SIN pedir confirmación "
                         f"(módulo {fp})")
    sc = cfg.edit(site)
    if target == WRITES_KEY:
        sc.writes = perm
    else:
        sc.permissions[target] = perm
    if perm == "auto" and is_write:
        sc.reviewed = fp
    return f"{site} {target}: {perm}"


def cmd_review(cfg: config.Config, site: str) -> str:
    module = _module(site)
    fp = config.fingerprint(module)
    if fp is None:
        raise UsageError(f"no se encuentra el archivo de sites/{site}.py")
    report = lint_module(module)
    for w in report.warnings:
        print(f"aviso: {w}")
    _require_console(f"Aprobar el código actual de sites/{site}.py (huella {fp}). Revísalo antes "
                     f"(git diff / git log -p sites/{site}.py)")
    cfg.edit(site).reviewed = fp
    return f"{site}: módulo {fp} aprobado"


def cmd_settings(cfg: config.Config, site: str, pairs: list[str]) -> str:
    module = _module(site)
    declared = getattr(module, "SETTINGS", {})
    if not declared:
        raise UsageError(f"{site} no declara SETTINGS: no tiene ajustes")
    sc = cfg.edit(site)
    if pairs:
        updates = {}
        for pair in pairs:
            if "=" not in pair:
                raise UsageError(f"argumento no válido {pair!r}: usa clave=valor")
            key, value = pair.split("=", 1)
            updates[key] = _parse_value(value)
            if isinstance(declared.get(key), str) and not isinstance(updates[key], str):
                updates[key] = value  # p. ej. language=123 en un ajuste de texto
        try:
            merge_settings(module, {**sc.settings, **updates})
        except ValueError as e:
            raise UsageError(str(e)) from None
        sc.settings.update(updates)
    effective = merge_settings(module, sc.settings)
    return "\n".join(f"{k} = {v!r}" + ("" if k in sc.settings else "  (por defecto)")
                     for k, v in effective.items())


def cmd_log(limit: int) -> str:
    events = config.read_audit(limit)
    if not events:
        return f"Sin llamadas registradas ({config.audit_path()})"
    return "\n".join(
        f"{config.format_ts(e.get('ts', 0))}  {e.get('outcome', '?'):<15} {e.get('tool', '?')}"
        f"  ({e.get('permission', '?')}, {e.get('seconds', 0):.2f}s)"
        for e in events
    )


# --------------------------------------------------------------------------- consola


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m mcp_maker.tools", description=__doc__.splitlines()[0],
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="\n".join(__doc__.splitlines()[2:]),
    )
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("list", help="estado de webs, tools y permisos")
    p.add_argument("site", nargs="?")
    for name in ("enable", "disable"):
        p = sub.add_parser(name, help=f"{'activa' if name == 'enable' else 'desactiva'} una web o una tool")
        p.add_argument("site")
        p.add_argument("tool", nargs="?")
    p = sub.add_parser("permission", help="permiso de una tool o de todas las escrituras de una web")
    p.add_argument("site")
    p.add_argument("target", help="nombre de la tool, o 'writes' para todas las escrituras")
    p.add_argument("permission", choices=PERMISSIONS)
    p = sub.add_parser("review", help="aprueba el código actual del módulo de la web")
    p.add_argument("site")
    p = sub.add_parser("settings", help="ve o cambia los ajustes de la web")
    p.add_argument("site")
    p.add_argument("pairs", nargs="*", help="clave=valor")
    p = sub.add_parser("log", help="últimas llamadas a tools")
    p.add_argument("n", nargs="?", type=int, default=20)
    return parser


def run(argv: list[str] | None = None) -> str:
    """Ejecuta un comando y devuelve el texto a mostrar. Lanza UsageError o ConfigError."""
    ns = build_parser().parse_args(argv)
    if ns.command == "log":
        return cmd_log(ns.n)
    cfg = config.load()
    if ns.command == "list":
        return cmd_list(cfg, ns.site)
    if ns.command in ("enable", "disable"):
        out = cmd_enable(cfg, ns.site, ns.tool, ns.command == "enable")
    elif ns.command == "permission":
        out = cmd_permission(cfg, ns.site, ns.target, ns.permission)
    elif ns.command == "review":
        out = cmd_review(cfg, ns.site)
    else:
        out = cmd_settings(cfg, ns.site, ns.pairs)
        if not ns.pairs:
            return out
    config.save(cfg)
    return out + "\nReinicia el servidor MCP (Claude Code) para aplicar el cambio."


def main(argv: list[str] | None = None) -> None:
    try:
        print(run(argv))
    except (UsageError, config.ConfigError, ValueError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
