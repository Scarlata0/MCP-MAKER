"""Exporta una web como servidor MCP independiente (Fase 5).

Uso: python -m mcp_maker.export <site> [--out DIR] [--force]

Genera `exports/<site>/` (o DIR) con todo lo necesario para usar las tools de `sites/<site>.py`
fuera de este repositorio, sin instalar MCP-MAKER:

- `mcp_runtime.py`: copia literal de `mcp_maker/runtime.py` (por eso es autocontenido).
- `site_module.py`: copia literal de `sites/<site>.py`.
- `server.py`: arranca el servidor por stdio con las tools SIN prefijo de web, el perfil en
  `MCP_PROFILE_DIR` (por defecto `profile/` junto al servidor), `.env` opcional y un
  `config.toml` opcional (escrituras desactivadas, con confirmación o automáticas, ajustes).
- `login.py`: inicio de sesión manual en el perfil del export.
- `pyproject.toml`, `requirements.txt`, `README.md`, `config.example.toml` y `.gitignore`.

Solo se copian esos dos archivos de código: nunca `profiles/`, `captures/`, `.env`, `logs/` ni
el `config.toml` del repositorio. Sin `--force` no toca una carpeta que ya exista; con
`--force` solo reescribe los archivos generados (nunca `profile/`, `.env` ni `config.toml`, que
pueden tener la sesión, las claves o los permisos del usuario) y solo si la carpeta es de un
export anterior.
"""

from __future__ import annotations

import argparse
import ast
import datetime as _dt
import importlib.metadata
import inspect
import json
import sys
import tomllib
from pathlib import Path
from types import ModuleType

from mcp_maker import paths
from mcp_maker.lint import lint_source
from mcp_maker.runtime import public_functions, validate_module

RUNTIME_FILE = Path(__file__).resolve().with_name("runtime.py")
EXPORTS_DIR = paths.ROOT / "exports"
MARKER = ".mcp-maker-export"
# Archivos que genera el exportador (los únicos que --force reescribe).
GENERATED = (
    MARKER, "mcp_runtime.py", "site_module.py", "server.py", "login.py", "pyproject.toml",
    "requirements.txt", "README.md", "config.example.toml", ".gitignore",
)
DEPENDENCIES = ("mcp[cli]>=1.10,<2", "playwright>=1.45")
FORBIDDEN_IMPORTS = ("mcp_maker", "sites")


class ExportError(Exception):
    """El módulo no se puede exportar o la carpeta de destino no es válida."""


def mcp_maker_version() -> str:
    """Versión de MCP-MAKER: la del pyproject.toml del repo o, si no, la del paquete instalado."""
    pyproject = Path(__file__).resolve().parents[1] / "pyproject.toml"
    try:
        return tomllib.loads(pyproject.read_text(encoding="utf-8"))["project"]["version"]
    except (OSError, KeyError, tomllib.TOMLDecodeError):
        pass
    try:
        return importlib.metadata.version("mcp-maker")
    except importlib.metadata.PackageNotFoundError:
        return "desconocida"


RUNTIME_IMPORT = "from mcp_maker import runtime"
RUNTIME_IMPORT_EXPORTED = "import mcp_runtime as runtime"


def rewrite_runtime_import(source: str) -> str:
    """`from mcp_maker import runtime` (única forma admitida, en su propia línea) pasa a ser
    `import mcp_runtime as runtime`: el export lleva su copia del runtime."""
    lines = source.splitlines(keepends=True)
    return "".join(
        line.replace(RUNTIME_IMPORT, RUNTIME_IMPORT_EXPORTED, 1)
        if line.strip() == RUNTIME_IMPORT else line
        for line in lines
    )


def forbidden_imports(source: str) -> list[str]:
    """Imports de `mcp_maker` o `sites` en el código del módulo (el export no los tendría).

    Llamar con el código ya pasado por `rewrite_runtime_import`.
    """
    found = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names = [node.module]
        elif isinstance(node, ast.ImportFrom):  # import relativo (from . import x)
            names = ["." * node.level + (node.module or "")]
        else:
            continue
        for name in names:
            if name.startswith(".") or name.split(".")[0] in FORBIDDEN_IMPORTS:
                found.append(name)
    return found


def check_module(module: ModuleType, source: str) -> None:
    """Lanza ExportError si el módulo no cumple el contrato o no sería autocontenido."""
    errors = validate_module(module, prefix_tools=False)
    if bad := forbidden_imports(rewrite_runtime_import(source)):
        errors.append(f"importa {', '.join(bad)}: el servidor exportado no tendría esos módulos")
    errors += [f"análisis estático: {e}" for e in lint_source(source, getattr(module, "SITE", "?")).errors]
    if errors:
        raise ExportError(f"{getattr(module, 'SITE', module.__name__)} no se puede exportar: "
                          + "; ".join(errors))


def load_site(site: str) -> tuple[ModuleType, Path]:
    """Importa sites/<site>.py. Devuelve (módulo, ruta del archivo). Lanza ExportError."""
    from mcp_maker.server import import_site

    try:
        paths.check_site(site)
        module = import_site(site)
    except Exception as e:
        raise ExportError(f"no se pudo importar sites/{site}.py: {type(e).__name__}: {e}") from None
    if getattr(module, "SITE", None) != site:
        raise ExportError(f"SITE={getattr(module, 'SITE', None)!r} debe coincidir con el nombre "
                          f"del archivo sites/{site}.py")
    return module, Path(module.__file__)


# --------------------------------------------------------------------------- plantillas

SERVER_TEMPLATE = '''"""Servidor MCP independiente de __SITE__ (__BASE_URL__).

Exportado con MCP-MAKER __VERSION__ el __DATE__. Es una copia congelada: para recibir
mejoras del módulo o del runtime, vuelve a exportar con `python -m mcp_maker.export __SITE__`.

Uso: python server.py   (servidor MCP por stdio; lo arranca el cliente MCP, no tú)

- Las tools se llaman como las funciones del módulo, sin prefijo de web.
- Perfil del navegador: MCP_PROFILE_DIR o, por defecto, profile/ junto a este archivo.
- Claves de API (si la web las necesita): .env junto a este archivo (KEY=valor por línea).
- Permisos y ajustes: config.toml opcional junto a este archivo (ver config.example.toml).
  Por defecto, las lecturas se ejecutan sin preguntar y las escrituras piden confirmación.
- Los logs van a stderr: stdout es del protocolo MCP.
"""

from __future__ import annotations

import logging
import os
import sys
import tomllib
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:  # para importar mcp_runtime y site_module desde cualquier carpeta
    sys.path.insert(0, str(HERE))

import mcp_runtime  # noqa: E402
import site_module  # noqa: E402

log = logging.getLogger("mcp_maker")

CONFIG_FILE = HERE / "config.toml"
ENV_FILE = HERE / ".env"
LOGIN_HINT = "python login.py"
INSTRUCTIONS = (
    f"Tools de {site_module.SITE} ({site_module.BASE_URL}), generadas con MCP-MAKER. Si una "
    f"tool devuelve SESSION_EXPIRED, pide al usuario que inicie sesión con `{LOGIN_HINT}` en la "
    "carpeta del servidor; no reintentes en bucle. Algunas tools piden confirmación al usuario "
    "antes de ejecutarse: si la rechaza, no insistas."
)


def load_env(path: Path = ENV_FILE) -> None:
    """Carga KEY=valor de .env sin sobrescribir variables que ya existan (solo biblioteca estándar)."""
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip().removeprefix("export ").strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\\"'":
            value = value[1:-1]
        if key and key not in os.environ:
            os.environ[key] = value


def profile_dir(site: str) -> Path:
    """Carpeta del perfil de Chromium: MCP_PROFILE_DIR o profile/ junto al servidor."""
    return Path(os.environ.get("MCP_PROFILE_DIR") or HERE / "profile")


class ConfigError(ValueError):
    """config.toml no es válido."""


class ExportPolicy(mcp_runtime.ToolPolicy):
    """Política del servidor exportado, leída de config.toml (opcional):

        disabled_tools = ["get_diary"]   # tools que no se registran

        [defaults]
        writes = "ask"                   # permiso de las escrituras: off | ask | auto

        [permissions]                    # permiso por tool (gana a writes)
        rate_film = "auto"

        [settings]                       # valores para los SETTINGS del módulo
        language = "es"

    Las lecturas son `auto` salvo que [permissions] diga otra cosa.
    """

    def __init__(self, writes: str = "ask", disabled_tools: list[str] | None = None,
                 permissions: dict[str, str] | None = None,
                 settings: dict[str, Any] | None = None):
        self.writes = writes
        self.disabled_tools = set(disabled_tools or [])
        self.permissions = dict(permissions or {})
        self._settings = dict(settings or {})

    def enabled(self, site: str, function: str, writes: bool) -> bool:
        return function not in self.disabled_tools

    def permission(self, site: str, function: str, writes: bool) -> str:
        if function in self.permissions:
            return self.permissions[function]
        return self.writes if writes else "auto"

    def settings(self, site: str) -> dict[str, Any]:
        return self._settings

    def allow_hint(self, site: str, function: str) -> str:
        return f'añade `{function} = "auto"` en la sección [permissions] de {CONFIG_FILE}'


def _check_permission(value: Any, where: str) -> str:
    if value not in mcp_runtime.PERMISSIONS:
        raise ConfigError(f"{where}: permiso {value!r} no válido (usa off, ask o auto)")
    return value


def parse_config(data: dict[str, Any]) -> ExportPolicy:
    """Valida el contenido de config.toml y devuelve la política. Lanza ConfigError."""
    functions = set(mcp_runtime.public_functions(site_module))
    unknown = set(data) - {"defaults", "disabled_tools", "permissions", "settings"}
    if unknown:
        raise ConfigError(f"claves desconocidas: {', '.join(sorted(unknown))}")
    defaults = data.get("defaults", {})
    if not isinstance(defaults, dict) or set(defaults) - {"writes"}:
        raise ConfigError("[defaults] solo admite 'writes'")
    writes = _check_permission(defaults.get("writes", "ask"), "[defaults] writes")
    disabled = data.get("disabled_tools", [])
    if not isinstance(disabled, list) or not all(isinstance(t, str) for t in disabled):
        raise ConfigError("disabled_tools debe ser una lista de nombres de tools")
    perms = data.get("permissions", {})
    if not isinstance(perms, dict):
        raise ConfigError("[permissions] debe ser una tabla")
    for name in [*disabled, *perms]:
        if name not in functions:
            raise ConfigError(f"la tool {name!r} no existe; disponibles: {', '.join(sorted(functions))}")
    perms = {k: _check_permission(v, f"[permissions] {k}") for k, v in perms.items()}
    settings = data.get("settings", {})
    if not isinstance(settings, dict):
        raise ConfigError("[settings] debe ser una tabla")
    try:
        mcp_runtime.merge_settings(site_module, settings)
    except ValueError as e:
        raise ConfigError(f"[settings]: {e}") from None
    return ExportPolicy(writes, disabled, perms, settings)


def load_policy(path: Path = CONFIG_FILE) -> ExportPolicy:
    """Política de config.toml; si no existe o no es válido (avisa en stderr), la por defecto."""
    if not path.is_file():
        return ExportPolicy()
    try:
        return parse_config(tomllib.loads(path.read_text(encoding="utf-8")))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError, ConfigError) as e:
        log.error("se ignora %s: %s. Se usan los valores por defecto (lecturas sin preguntar, "
                  "escrituras con confirmación).", path.name, e)
        return ExportPolicy()


def build_server():
    return mcp_runtime.create_server(
        [site_module],
        profile_dir=profile_dir,
        prefix_tools=False,
        name=site_module.SITE,
        instructions=INSTRUCTIONS,
        login_hint=LOGIN_HINT,
        policy=load_policy(),
    )


def main() -> None:
    mcp_runtime.configure_logging()
    load_env()
    build_server().run("stdio")


if __name__ == "__main__":
    main()
'''

LOGIN_TEMPLATE = '''"""Abre el perfil del servidor de __SITE__ en un navegador visible para iniciar sesión a mano.

Uso: python login.py [url]

La URL por defecto es LOGIN_URL del módulo. Tu contraseña solo la escribes tú en el navegador:
la sesión queda en las cookies del perfil (MCP_PROFILE_DIR o profile/ junto a este archivo).
Cierra antes el cliente MCP que use este servidor: el perfil solo lo puede abrir un proceso.
"""

from __future__ import annotations

import asyncio
import os
import sys
import threading
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import site_module  # noqa: E402


def profile_dir() -> Path:
    return Path(os.environ.get("MCP_PROFILE_DIR") or HERE / "profile")


async def wait_for_enter_or_close(context) -> None:
    """Espera a que el usuario pulse Enter o cierre el navegador."""
    loop = asyncio.get_running_loop()
    done = asyncio.Event()

    def read_line() -> None:
        try:
            input()
        except Exception:  # stdin cerrado o no disponible
            pass
        loop.call_soon_threadsafe(done.set)

    context.on("close", lambda *_: done.set())
    threading.Thread(target=read_line, daemon=True).start()  # daemon: no bloquea la salida
    await done.wait()


async def login(url: str) -> None:
    from playwright.async_api import async_playwright

    import mcp_runtime

    async with async_playwright() as pw:
        context = await mcp_runtime.launch_context(pw, profile_dir(), headless=False)
        page = context.pages[0] if context.pages else await context.new_page()
        await page.goto(url)
        print(f"Inicia sesión en la ventana del navegador ({url}).")
        print("Cuando termines, pulsa Enter aquí o cierra el navegador.")
        await wait_for_enter_or_close(context)
        try:
            await context.close()
        except Exception:
            pass
    print(f"Sesión guardada en {profile_dir()}.")


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if getattr(site_module, "BROWSER", True) is False or (
        not argv and site_module.LOGIN_URL is None
    ):
        print(f"{site_module.SITE} no necesita iniciar sesión: sus tools no usan la sesión del "
              f"navegador. No hace falta ejecutar login.py.")
        return 0
    url = argv[0] if argv else site_module.LOGIN_URL
    asyncio.run(login(url))
    return 0


if __name__ == "__main__":
    sys.exit(main())
'''

GITIGNORE = """# Datos del usuario: nunca subirlos
profile/
profile.lock
.env
config.toml
logs/

# Python
__pycache__/
*.py[cod]
.venv/
venv/
*.egg-info/
build/
"""


def _toml_str(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)  # cadena básica de TOML válida


def _tools(module: ModuleType) -> list[tuple[str, bool, str]]:
    """(nombre, escribe, primera línea del docstring) de cada tool, en orden alfabético."""
    out = []
    for name, fn in sorted(public_functions(module).items()):
        doc = inspect.cleandoc(fn.__doc__ or "").splitlines()
        out.append((name, name in module.WRITE_TOOLS, doc[0] if doc else ""))
    return out


def render_pyproject(site: str, version: str) -> str:
    deps = ",\n".join(f"    {_toml_str(d)}" for d in DEPENDENCIES)
    return f"""# Servidor MCP de {site} exportado con MCP-MAKER {version}.
# Instalación: pip install -r requirements.txt (o pip install .), ver README.md.
[project]
name = "mcp-{site.replace('_', '-')}"
version = "{version}"
description = "Servidor MCP independiente de {site}, exportado con MCP-MAKER"
requires-python = ">=3.11"
dependencies = [
{deps},
]

[build-system]
requires = ["setuptools>=68"]
build-backend = "setuptools.build_meta"

[tool.setuptools]
py-modules = []
"""


def render_config_example(module: ModuleType) -> str:
    tools = _tools(module)
    writes = [n for n, w, _ in tools if w]
    lines = [
        f"# Configuración opcional del servidor de {module.SITE}. Para usarla, copia este archivo",
        "# como config.toml (en esta misma carpeta), edítalo y reinicia el cliente MCP.",
        "# Si config.toml no es válido, el servidor lo avisa en stderr y usa los valores por",
        "# defecto: lecturas sin preguntar y escrituras con confirmación.",
        "",
        "# Tools que no se registran (no ocupan contexto del agente):",
        "disabled_tools = []",
        "",
        "[defaults]",
        '# Permiso de las tools que modifican datos: "off" (no se registran), "ask" (piden',
        '# confirmación antes de ejecutarse) o "auto" (se ejecutan sin preguntar).',
        'writes = "ask"',
        "",
        "[permissions]",
        "# Permiso por tool (gana a writes). Tools disponibles:",
        *[f"#   {n} ({'escritura' if w else 'lectura'})" for n, w, _ in tools],
    ]
    if writes:
        lines.append(f'# {writes[0]} = "auto"')
    lines += ["", "[settings]"]
    settings = getattr(module, "SETTINGS", {})
    if settings:
        lines.append("# Ajustes de la web (valor por defecto entre comentarios):")
        for key, value in sorted(settings.items()):
            shown = (("true" if value else "false") if isinstance(value, bool)
                     else _toml_str(value) if isinstance(value, str) else repr(value))
            lines.append(f"# {key} = {shown}")
    else:
        lines.append("# Esta web no tiene ajustes.")
    return "\n".join(lines) + "\n"


def render_readme(module: ModuleType, version: str, date: str) -> str:
    site = module.SITE
    browser = getattr(module, "BROWSER", True) is not False
    needs_login = browser and module.LOGIN_URL is not None
    tools = _tools(module)
    pipe = "\\|"  # una barra vertical dentro de una celda de tabla Markdown
    rows = "\n".join(
        f"| `{n}` | {'escritura' if w else 'lectura'} | {doc.replace('|', pipe)} |"
        for n, w, doc in tools
    )
    install = [
        "py -3.12 -m venv .venv",
        ".venv\\Scripts\\activate",
        "pip install -r requirements.txt",
    ]
    if browser:
        install.append("playwright install chromium")
    if needs_login:
        login = f"""## Iniciar sesión

Las tools usan tu sesión de {site} en un perfil de Chromium propio de este servidor
(`profile/`, o la carpeta de `MCP_PROFILE_DIR`). Inicia sesión a mano una vez:

```powershell
.venv\\Scripts\\activate
python login.py
```

Se abre un navegador en {module.LOGIN_URL}: inicia sesión (tu contraseña solo la escribes tú)
y pulsa Enter en la consola. Repítelo si una tool devuelve `SESSION_EXPIRED`. Cierra antes
Claude Code o Claude Desktop: el perfil solo lo puede abrir un proceso a la vez.
"""
    elif browser:
        login = f"""## Sesión

{site} no necesita iniciar sesión: las tools usan un perfil de Chromium propio (`profile/`,
o la carpeta de `MCP_PROFILE_DIR`) sin cuenta.
"""
    else:
        login = f"""## Sesión

{site} usa su API oficial: no abre ningún navegador ni necesita iniciar sesión
(`python login.py` solo lo confirma). Si la API pide una clave, crea un archivo `.env` en esta
carpeta con una línea `NOMBRE_DE_LA_VARIABLE=tu-clave` (el nombre está en `site_module.py`).
`.env` es tuyo: no lo compartas ni lo subas a ningún repositorio.
"""
    return f"""# Servidor MCP de {site}

Servidor MCP independiente con las tools de {site} ({module.BASE_URL}), exportado con
MCP-MAKER {version} el {date}. Funciona sin MCP-MAKER: solo necesita Python 3.11 o superior y
las dependencias de `requirements.txt`.

> **Copia congelada.** Este servidor no se actualiza solo. Si la web cambia y una tool deja de
> funcionar, o quieres las mejoras de MCP-MAKER, vuelve a exportarlo desde MCP-MAKER con
> `python -m mcp_maker.export {site} --force` (conserva `profile/`, `.env` y `config.toml`).

## Instalación (Windows)

En una consola de PowerShell, dentro de esta carpeta:

```powershell
{chr(10).join(install)}
```

{login}
## Registrarlo en Claude Code

Sustituye `C:\\ruta` por la carpeta de este servidor:

```powershell
claude mcp add --scope user {site} -- C:\\ruta\\.venv\\Scripts\\python.exe C:\\ruta\\server.py
```

Las tools aparecen como `mcp__{site}__<tool>`.

## Registrarlo en Claude Desktop

En `%APPDATA%\\Claude\\claude_desktop_config.json`:

```json
{{
  "mcpServers": {{
    "{site}": {{
      "command": "C:\\\\ruta\\\\.venv\\\\Scripts\\\\python.exe",
      "args": ["C:\\\\ruta\\\\server.py"]
    }}
  }}
}}
```

Reinicia Claude Desktop después de guardarlo.

## Tools

| Tool | Tipo | Qué hace |
|---|---|---|
{rows}

Las de lectura se ejecutan sin preguntar. Las de escritura modifican datos en {site}: se marcan
como destructivas y, por defecto, piden tu confirmación antes de ejecutarse.

## Permisos y ajustes (opcional)

Copia `config.example.toml` como `config.toml` en esta carpeta y edítalo a mano con el Bloc de
notas: desactivar tools (`disabled_tools`), el permiso de las escrituras (`[defaults] writes`:
`off`, `ask` o `auto`), permisos por tool (`[permissions]`) y los ajustes de la web
(`[settings]`). Reinicia el cliente MCP para aplicarlo. Si el archivo tiene un error, el
servidor lo avisa en su log y usa los valores por defecto.

## Archivos

- `server.py`: el servidor MCP (stdio). Lo arranca el cliente MCP, no hace falta abrirlo.
- `site_module.py`: las tools de {site}. `mcp_runtime.py`: el núcleo de MCP-MAKER.
- `login.py`: inicio de sesión manual.
- `profile/`, `.env`, `config.toml`: tus datos. No los compartas: contienen tu sesión, tus
  claves o tus permisos (ya están en `.gitignore`).

Variables de entorno: `MCP_PROFILE_DIR` (otra carpeta para el perfil) y `MCP_CHROMIUM_PATH`
(un ejecutable de Chromium concreto).
"""


# --------------------------------------------------------------------------- exportar


def check_destination(out: Path, force: bool) -> None:
    """Sin --force, la carpeta no debe existir (o estar vacía); con --force, debe ser un export."""
    if out.exists() and not out.is_dir():
        raise ExportError(f"{out} existe y no es una carpeta")
    if not out.is_dir() or not any(out.iterdir()):
        return
    if not force:
        raise ExportError(f"{out} ya existe. Usa --force para regenerarlo (se conservan "
                          f"profile/, .env y config.toml)")
    if not (out / MARKER).is_file():
        raise ExportError(f"{out} no es un servidor exportado por MCP-MAKER (falta {MARKER}); "
                          f"no se sobrescribe. Elige otra carpeta con --out")


def write_export(module: ModuleType, module_file: Path, out: Path, force: bool = False) -> Path:
    """Escribe el servidor exportado de `module` (cuyo código está en `module_file`) en `out`."""
    source = Path(module_file).read_text(encoding="utf-8")
    check_module(module, source)
    out = Path(out)
    check_destination(out, force)
    version = mcp_maker_version()
    date = _dt.datetime.now().strftime("%Y-%m-%d %H:%M")
    site = module.SITE
    files = {
        MARKER: f"Exportado con MCP-MAKER {version} el {date} (web: {site}).\n",
        "mcp_runtime.py": RUNTIME_FILE.read_text(encoding="utf-8"),
        "site_module.py": rewrite_runtime_import(source),
        "server.py": (SERVER_TEMPLATE.replace("__SITE__", site)
                      .replace("__BASE_URL__", module.BASE_URL)
                      .replace("__VERSION__", version).replace("__DATE__", date)),
        "login.py": LOGIN_TEMPLATE.replace("__SITE__", site),
        "pyproject.toml": render_pyproject(site, version),
        "requirements.txt": "\n".join(DEPENDENCIES) + "\n",
        "README.md": render_readme(module, version, date),
        "config.example.toml": render_config_example(module),
        ".gitignore": GITIGNORE,
    }
    assert set(files) == set(GENERATED)
    out.mkdir(parents=True, exist_ok=True)
    for name, content in files.items():
        (out / name).write_text(content, encoding="utf-8", newline="\n")
    return out


def export(site: str, out: Path | None = None, force: bool = False) -> Path:
    """Exporta sites/<site>.py a `out` (por defecto, exports/<site>/). Lanza ExportError."""
    module, module_file = load_site(site)
    return write_export(module, module_file, out or EXPORTS_DIR / site, force)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m mcp_maker.export",
                                     description=__doc__.splitlines()[0])
    parser.add_argument("site", help="id de la web (sites/<site>.py)")
    parser.add_argument("--out", type=Path, help="carpeta de destino (por defecto, exports/<site>/)")
    parser.add_argument("--force", action="store_true",
                        help="regenera un export existente (conserva profile/, .env y config.toml)")
    args = parser.parse_args(argv)
    try:
        out = export(args.site, args.out, args.force)
    except ExportError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    print(f"Servidor de {args.site} exportado en {out.resolve()}")
    print("Siguientes pasos, en su README.md: crear su entorno virtual, instalar las "
          "dependencias, iniciar sesión si hace falta y registrarlo en Claude Code o Claude Desktop.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
