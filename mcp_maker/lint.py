"""Análisis estático de los módulos de `sites/` (sin ejecutarlos): lo básico de la revisión.

Uso: python -m mcp_maker.lint [site]

Errores (el módulo no se carga en el servidor y el doctor lo marca INVALIDO):
- Código dinámico o peligroso: `eval`, `exec`, `compile`, `__import__`, `importlib`,
  `subprocess`, `os.system`/`os.popen`, `pickle`, `marshal`, `ctypes` (reglas 2 y 4).
- Una tool de lectura que envía POST/PUT/PATCH/DELETE (directamente o a través de un auxiliar
  del módulo) sin estar en `WRITE_TOOLS` ni en `READ_POST_TOOLS` (regla 5). `READ_POST_TOOLS`
  es para lecturas que la web hace por POST (GraphQL, buscadores).

Avisos (se muestran, no bloquean):
- URLs literales de otros dominios distintos del de `BASE_URL`.
- `ctx.cookies()` fuera de un auxiliar `_csrf*` (las cookies solo deberían servir para el CSRF).
- Cadenas con pinta de secreto (token largo, `Bearer ...`): regla 2.

No sustituye a la revisión del usuario: la hace más rápida y detecta lo grave.
"""

from __future__ import annotations

import argparse
import ast
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType
from urllib.parse import urlparse

FORBIDDEN_CALLS = {"eval", "exec", "compile", "__import__"}
FORBIDDEN_MODULES = {"subprocess", "pickle", "marshal", "ctypes", "importlib", "shelve"}
FORBIDDEN_ATTRS = {("os", "system"), ("os", "popen"), ("os", "execv"), ("os", "execl"),
                   ("os", "spawnl"), ("os", "startfile")}
MUTATING_METHODS = {"post", "put", "patch", "delete"}
URL_RE = re.compile(r"^https?://[^\s\"']+$")
SECRET_RES = (
    re.compile(r"^Bearer\s+\S{12,}$", re.I),
    re.compile(r"^(?=.*\d)(?=.*[a-zA-Z])[A-Za-z0-9_\-]{32,}$"),  # token largo alfanumérico
    re.compile(r"^eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}"),  # JWT
)


@dataclass
class LintReport:
    site: str
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _base_domain(url: str) -> str:
    host = (urlparse(url).hostname or "").lower()
    parts = host.split(".")
    return ".".join(parts[-2:]) if len(parts) >= 2 else host


def _is_request_mutation(node: ast.Call) -> str | None:
    """`ctx.request.post(...)` → "post"; `ctx.request.fetch(..., method="POST")` → "post"."""
    func = node.func
    if not (isinstance(func, ast.Attribute) and isinstance(func.value, ast.Attribute)
            and func.value.attr == "request"):
        return None
    if func.attr in MUTATING_METHODS:
        return func.attr
    if func.attr == "fetch":
        for kw in node.keywords:
            if kw.arg == "method" and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
                if kw.value.value.lower() in MUTATING_METHODS:
                    return kw.value.value.lower()
            elif kw.arg == "method":
                return "fetch(method=?)"
    return None


def _string_set(tree: ast.Module, name: str) -> set[str]:
    for node in tree.body:
        targets = []
        if isinstance(node, ast.Assign):
            targets, value = node.targets, node.value
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            targets, value = [node.target], node.value
        for t in targets:
            if isinstance(t, ast.Name) and t.id == name:
                try:
                    v = ast.literal_eval(value)
                except ValueError:  # set() u otra expresión: sin nombres literales
                    return set()
                if isinstance(v, (set, frozenset, list, tuple)):
                    return {x for x in v if isinstance(x, str)}
                return set()
    return set()


def _string_const(tree: ast.Module, name: str) -> str | None:
    for node in tree.body:
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            value = node.value
            if any(isinstance(t, ast.Name) and t.id == name for t in targets):
                if isinstance(value, ast.Constant) and isinstance(value.value, str):
                    return value.value
    return None


def lint_source(source: str, site: str = "?") -> LintReport:
    """Analiza el código fuente de un módulo de web."""
    report = LintReport(site)
    try:
        tree = ast.parse(source)
    except SyntaxError as e:
        report.errors.append(f"error de sintaxis: {e}")
        return report

    # --- código peligroso
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""]
            for n in names:
                if n.split(".")[0] in FORBIDDEN_MODULES:
                    report.errors.append(f"línea {node.lineno}: importa {n} (prohibido en sites/)")
            if isinstance(node, ast.ImportFrom) and node.module == "os":
                for a in node.names:
                    if ("os", a.name) in FORBIDDEN_ATTRS:
                        report.errors.append(f"línea {node.lineno}: importa os.{a.name} (prohibido)")
        elif isinstance(node, ast.Call):
            f = node.func
            if isinstance(f, ast.Name) and f.id in FORBIDDEN_CALLS:
                report.errors.append(f"línea {node.lineno}: llama a {f.id}() (código dinámico prohibido)")
            if isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) and (f.value.id, f.attr) in FORBIDDEN_ATTRS:
                report.errors.append(f"línea {node.lineno}: llama a {f.value.id}.{f.attr}() (prohibido)")

    # --- escrituras no declaradas (con cierre transitivo por auxiliares del módulo)
    functions = {n.name: n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
    direct: dict[str, set[str]] = {}
    calls: dict[str, set[str]] = {}
    cookie_users: set[str] = set()
    for name, fn in functions.items():
        direct[name] = set()
        calls[name] = set()
        for node in ast.walk(fn):
            if isinstance(node, ast.Call):
                if m := _is_request_mutation(node):
                    direct[name].add(f"{m} (línea {node.lineno})")
                if isinstance(node.func, ast.Name) and node.func.id in functions:
                    calls[name].add(node.func.id)
                if isinstance(node.func, ast.Attribute) and node.func.attr == "cookies":
                    cookie_users.add(name)

    def mutations(name: str, seen: set[str]) -> set[str]:
        if name in seen:
            return set()
        seen.add(name)
        found = set(direct.get(name, set()))
        for callee in calls.get(name, set()):
            found |= mutations(callee, seen)
        return found

    writes = _string_set(tree, "WRITE_TOOLS")
    read_posts = _string_set(tree, "READ_POST_TOOLS")
    public = [n for n, f in functions.items() if not n.startswith("_") and isinstance(f, ast.AsyncFunctionDef)]
    for name in public:
        if name in writes or name in read_posts:
            continue
        found = mutations(name, set())
        if found:
            report.errors.append(
                f"{name}: envía {', '.join(sorted(found))} pero no está en WRITE_TOOLS. Si modifica "
                f"datos, añádela a WRITE_TOOLS; si es una lectura por POST (GraphQL, buscador), a "
                f"READ_POST_TOOLS"
            )
    for name in sorted(cookie_users):
        if not name.startswith("_csrf"):
            report.warnings.append(f"{name}: usa ctx.cookies(); las cookies solo deberían leerse en un auxiliar _csrf*")

    # --- dominios y secretos en literales
    base = _string_const(tree, "BASE_URL")
    allowed = {_base_domain(base)} if base else set()
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Constant) and isinstance(node.value, str)):
            continue
        text = node.value.strip()
        if URL_RE.match(text) and allowed and _base_domain(text) not in allowed:
            report.warnings.append(f"línea {node.lineno}: URL de otro dominio ({urlparse(text).hostname})")
        if len(text) >= 20 and not URL_RE.match(text) and any(r.match(text) for r in SECRET_RES):
            report.warnings.append(f"línea {node.lineno}: cadena con pinta de token o secreto (regla 2)")
    report.errors = list(dict.fromkeys(report.errors))
    report.warnings = list(dict.fromkeys(report.warnings))
    return report


def lint_module(module: ModuleType) -> LintReport:
    """Analiza el archivo de un módulo ya importado (sin archivo: informe vacío)."""
    site = getattr(module, "SITE", module.__name__)
    file = getattr(module, "__file__", None)
    if not file or not Path(file).is_file():
        return LintReport(site)
    return lint_source(Path(file).read_text(encoding="utf-8"), site)


def main(argv: list[str] | None = None) -> None:
    import sites
    from mcp_maker import paths
    from mcp_maker.server import site_names

    parser = argparse.ArgumentParser(prog="python -m mcp_maker.lint", description=__doc__.splitlines()[0])
    parser.add_argument("site", nargs="?", help="id de la web (por defecto, todas)")
    ns = parser.parse_args(argv)
    names = [paths.check_site(ns.site)] if ns.site else site_names()
    failed = False
    for name in names:
        file = Path(sites.__path__[0]) / f"{name}.py"
        if file.is_file():
            report = lint_source(file.read_text(encoding="utf-8"), name)
        else:
            report = LintReport(name, [f"no existe sites/{name}.py"])
        status = "ERROR" if report.errors else "OK"
        print(f"{name}: {status}")
        for e in report.errors:
            print(f"  error: {e}")
        for w in report.warnings:
            print(f"  aviso: {w}")
        failed |= bool(report.errors)
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
