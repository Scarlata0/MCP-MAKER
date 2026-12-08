"""Exportador (Fase 5): servidor MCP independiente de una web, sin MCP-MAKER instalado.

Los servidores exportados se arrancan en un subproceso aislado (`python -I`, sin el repo en
sys.path y con `mcp_maker` y `sites` bloqueados) y se usan con un cliente MCP por stdio.
Ninguna prueba hace peticiones de red: solo se listan tools y se llaman funciones falsas.
"""

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.types import ElicitResult

from mcp_maker import export
from mcp_maker.runtime import ToolPolicy, create_server
from sites import openlibrary

# Arranca server.py sin poder importar nada del repositorio (ni por el paquete instalado en
# modo editable): si el export dependiera de mcp_maker o sites, fallaría.
ISOLATED = (
    "import runpy, sys; sys.modules['mcp_maker'] = None; sys.modules['sites'] = None; "
    "sys.argv = [sys.argv[1]]; runpy.run_path(sys.argv[0], run_name='__main__')"
)

FAKE_SOURCE = '''"""Web falsa para probar el exportador."""
from __future__ import annotations

SITE = "fakeexp"
BASE_URL = "https://fake.test"
LOGIN_URL: str | None = None
BROWSER = False
WRITE_TOOLS = {"add_item"}
MIN_INTERVAL_S = 0
SMOKE_TESTS = {"search": {"query": "x"}}
SETTINGS = {"language": "en"}


async def search(ctx, query: str) -> dict:
    """Busca cosas. Devuelve la consulta y los ajustes."""
    return {"query": query, "language": ctx.settings["language"]}


async def add_item(ctx, item_id: str) -> dict:
    """Añade un elemento (modifica datos)."""
    return {"added": item_id}
'''


def load_file_module(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def export_fake(tmp_path: Path, source: str = FAKE_SOURCE, force: bool = False) -> Path:
    src = tmp_path / "fakeexp_src.py"
    src.write_text(source, encoding="utf-8")
    module = load_file_module(src, "fakeexp_src")
    return export.write_export(module, src, tmp_path / "out", force=force)


def server_params(out: Path, script: str = "server.py") -> StdioServerParameters:
    return StdioServerParameters(command=sys.executable, args=["-I", "-c", ISOLATED, script],
                                 cwd=str(out), env={})


async def run_client(out: Path, calls=(), elicitation=None):
    """Lista las tools del servidor exportado y hace las llamadas indicadas."""
    async with stdio_client(server_params(out)) as (read, write):
        async with ClientSession(read, write, elicitation_callback=elicitation) as session:
            await session.initialize()
            tools = {t.name: t for t in (await session.list_tools()).tools}
            results = [await session.call_tool(name, args) for name, args in calls]
    return tools, results


@pytest.fixture
def ol_export(tmp_path):
    return export.export("openlibrary", tmp_path / "openlibrary")


def test_export_contents(ol_export):
    files = {p.name for p in ol_export.iterdir()}
    assert files == set(export.GENERATED)
    # solo se copia código: nada de perfiles, capturas, .env, logs ni config.toml del repo
    assert not files & {"profile", "profiles", "captures", ".env", "logs", "config.toml"}
    runtime = Path(export.__file__).with_name("runtime.py").read_text(encoding="utf-8")
    assert (ol_export / "mcp_runtime.py").read_text(encoding="utf-8") == runtime
    assert (ol_export / "site_module.py").read_text(encoding="utf-8") == \
        Path(openlibrary.__file__).read_text(encoding="utf-8")
    server = (ol_export / "server.py").read_text(encoding="utf-8")
    assert f"MCP-MAKER {export.mcp_maker_version()}" in server
    assert export.forbidden_imports(server) == []
    assert export.forbidden_imports((ol_export / "login.py").read_text(encoding="utf-8")) == []
    deps = (ol_export / "pyproject.toml").read_text(encoding="utf-8")
    assert '"mcp[cli]>=1.10,<2"' in deps and '"playwright>=1.45"' in deps
    assert (ol_export / "requirements.txt").read_text().split() == list(export.DEPENDENCIES)
    readme = (ol_export / "README.md").read_text(encoding="utf-8")
    assert "claude mcp add --scope user openlibrary" in readme
    assert "| `search_books` | lectura |" in readme
    assert "playwright install chromium" not in readme  # BROWSER = False
    ignore = (ol_export / ".gitignore").read_text().split()
    assert {"profile/", ".env", "config.toml", "logs/"} <= set(ignore)


async def test_exported_server_matches_main_server(ol_export):
    main = create_server([openlibrary], profile_dir=lambda s: Path("unused"), prefix_tools=True,
                         policy=ToolPolicy())
    expected = {t.name.removeprefix("openlibrary__"): t for t in await main.list_tools()}
    assert all("__" not in name for name in expected)

    tools, _ = await run_client(ol_export)

    assert set(tools) == set(expected)
    for name, tool in tools.items():
        assert tool.inputSchema == expected[name].inputSchema, name
        assert tool.description == expected[name].description, name
        assert tool.annotations.readOnlyHint is True
        assert tool.annotations.destructiveHint is False


async def test_export_config_disables_tool_and_sets_permissions(tmp_path):
    out = export_fake(tmp_path)
    # por defecto: escrituras con confirmación; sin elicitation en el cliente, no se ejecuta
    tools, results = await run_client(out, [("add_item", {"item_id": "a"}),
                                            ("search", {"query": "q"})])
    assert set(tools) == {"search", "add_item"}
    assert tools["add_item"].annotations.destructiveHint is True
    assert results[0].isError and "config.toml" in results[0].content[0].text
    assert json.loads(results[1].content[0].text) == {"query": "q", "language": "en"}

    (out / "config.toml").write_text(
        'disabled_tools = ["search"]\n[permissions]\nadd_item = "auto"\n'
        '[settings]\nlanguage = "es"\n', encoding="utf-8")
    tools, results = await run_client(out, [("add_item", {"item_id": "b"})])
    assert set(tools) == {"add_item"}
    assert not results[0].isError
    assert json.loads(results[0].content[0].text) == {"added": "b"}


async def test_export_ask_runs_after_confirmation(tmp_path):
    out = export_fake(tmp_path)

    async def accept(context, params):
        return ElicitResult(action="accept", content={"confirm": True})

    _, results = await run_client(out, [("add_item", {"item_id": "c"})], elicitation=accept)
    assert not results[0].isError


async def test_invalid_export_config_falls_back_to_defaults(tmp_path):
    out = export_fake(tmp_path)
    (out / "config.toml").write_text('disabled_tools = ["no_such_tool"]\n', encoding="utf-8")
    tools, _ = await run_client(out)
    assert set(tools) == {"search", "add_item"}


def test_force_keeps_user_data(ol_export):
    with pytest.raises(export.ExportError, match="--force"):
        export.export("openlibrary", ol_export)
    (ol_export / "profile").mkdir()
    (ol_export / "profile" / "Cookies").write_text("sesión")
    (ol_export / ".env").write_text("KEY=valor")
    (ol_export / "config.toml").write_text('[defaults]\nwrites = "off"\n')
    (ol_export / "server.py").write_text("# viejo")

    export.export("openlibrary", ol_export, force=True)

    assert (ol_export / "profile" / "Cookies").read_text() == "sesión"
    assert (ol_export / ".env").read_text() == "KEY=valor"
    assert (ol_export / "config.toml").read_text() == '[defaults]\nwrites = "off"\n'
    assert "create_server" in (ol_export / "server.py").read_text(encoding="utf-8")


def test_force_refuses_folder_that_is_not_an_export(tmp_path):
    other = tmp_path / "proyecto"
    other.mkdir()
    (other / "README.md").write_text("mío")
    with pytest.raises(export.ExportError, match="no es un servidor exportado"):
        export.export("openlibrary", other, force=True)
    assert (other / "README.md").read_text() == "mío"


def test_invalid_module_is_rejected(tmp_path):
    bad = FAKE_SOURCE.replace('"""Busca cosas. Devuelve la consulta y los ajustes."""', "pass")
    with pytest.raises(export.ExportError, match="docstring"):
        export_fake(tmp_path, bad)
    assert not (tmp_path / "out").exists()


def test_module_importing_mcp_maker_is_rejected(tmp_path):
    bad = FAKE_SOURCE.replace("from __future__ import annotations",
                              "from __future__ import annotations\nfrom mcp_maker import paths")
    with pytest.raises(export.ExportError, match="mcp_maker"):
        export_fake(tmp_path, bad)


def test_unknown_site_is_rejected(tmp_path):
    with pytest.raises(export.ExportError, match="no_existe"):
        export.export("no_existe", tmp_path / "x")
    assert export.main(["no_existe", "--out", str(tmp_path / "x")]) == 1


def test_login_says_api_module_needs_no_session(ol_export):
    r = subprocess.run([sys.executable, "-I", "-c", ISOLATED, "login.py"], cwd=ol_export,
                       env={}, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    assert "no necesita iniciar sesión" in r.stdout
    assert not (ol_export / "profile").exists()


def test_cli_exports_to_out(tmp_path, capsys):
    assert export.main(["openlibrary", "--out", str(tmp_path / "ol")]) == 0
    assert (tmp_path / "ol" / "server.py").is_file()
    assert "exportado" in capsys.readouterr().out


def test_readme_of_browser_module_explains_login(tmp_path):
    source = (FAKE_SOURCE.replace("BROWSER = False\n", "")
              .replace('LOGIN_URL: str | None = None', 'LOGIN_URL = "https://fake.test/login"'))
    out = export_fake(tmp_path, source)
    readme = (out / "README.md").read_text(encoding="utf-8")
    assert "playwright install chromium" in readme
    assert "python login.py" in readme and "https://fake.test/login" in readme
    assert "| `add_item` | escritura |" in readme
    assert 'add_item = "auto"' in (out / "config.example.toml").read_text(encoding="utf-8")


def test_export_rejects_module_failing_lint(tmp_path):
    module_file = Path(openlibrary.__file__)
    source = module_file.read_text(encoding="utf-8") + "\nimport subprocess\n"
    bad = tmp_path / "bad.py"
    bad.write_text(source, encoding="utf-8")
    with pytest.raises(export.ExportError, match="análisis estático"):
        export.write_export(openlibrary, bad, tmp_path / "out")


def test_runtime_import_is_rewritten(tmp_path):
    """Un módulo que usa `from mcp_maker import runtime` (p. ej. letterboxd) se exporta con la
    copia del runtime."""
    from sites import letterboxd

    out = export.write_export(letterboxd, Path(letterboxd.__file__), tmp_path / "lb")
    code = (out / "site_module.py").read_text(encoding="utf-8")
    assert "import mcp_runtime as runtime" in code and "from mcp_maker" not in code
    assert export.forbidden_imports(code) == []
    assert export.rewrite_runtime_import("x = 1\n  # from mcp_maker import runtime\n").count("mcp_runtime") == 0
