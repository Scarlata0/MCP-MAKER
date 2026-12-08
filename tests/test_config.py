"""Política de tools: webs/tools activas, permisos off/ask/auto, ajustes, auditoría y config.toml."""

import importlib.util
import json
import sys
from pathlib import Path

import pytest
from mcp.server.fastmcp.exceptions import ToolError
from mcp.shared.memory import create_connected_server_and_client_session
from mcp.types import ElicitResult

from conftest import make_module
from mcp_maker import config, paths, tools
from mcp_maker.runtime import ToolPolicy, create_server, merge_settings, validate_module

SOURCE = '''
from __future__ import annotations
SITE = "fake"
BASE_URL = "https://fake.test"
LOGIN_URL = None
WRITE_TOOLS = {"add_item"}
MIN_INTERVAL_S = 0
SMOKE_TESTS = {"search": {"query": "x"}}
SETTINGS = {"language": "en", "limit": 5, "ratio": 1.5, "safe": True}
CALLS = []

async def search(ctx, query: str) -> dict:
    """Busca cosas. Devuelve los ajustes que ve."""
    return {"query": query, "settings": ctx.settings}

async def add_item(ctx, item_id: str) -> dict:
    """Añade un elemento (modifica datos)."""
    CALLS.append(item_id)
    return {"added": item_id}

async def expired(ctx) -> dict:
    """Siempre falla con sesión caducada."""
    raise RuntimeError("SESSION_EXPIRED: HTTP 401")
'''


class FakePool:
    async def get(self, module):
        return object()

    async def close(self):
        pass


class Policy(ToolPolicy):
    def __init__(self, perms=None, disabled=(), settings=None):
        self.perms = perms or {}
        self.disabled = set(disabled)
        self._settings = settings or {}
        self.events = []

    def enabled(self, site, function, writes):
        return function not in self.disabled

    def permission(self, site, function, writes):
        return self.perms.get(function, "auto")

    def settings(self, site):
        return self._settings

    def allow_hint(self, site, function):
        return f"ALLOW {site} {function}"

    def audit(self, event):
        self.events.append(event)


def server_for(policy, source=SOURCE):
    module = make_module("fake", source)
    server = create_server([module], profile_dir=lambda s: Path("/nonexistent") / s,
                           pool=FakePool(), policy=policy)
    return server, module


def file_module(tmp_path, source=SOURCE, name="fake"):
    """Módulo cargado desde un archivo (tiene huella, como los de sites/)."""
    file = tmp_path / f"{name}.py"
    file.write_text(source, encoding="utf-8")
    spec = importlib.util.spec_from_file_location(f"sites_file_test.{name}", file)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


# --------------------------------------------------------------------------- runtime


async def test_disabled_and_off_tools_are_not_registered():
    server, _ = server_for(Policy(perms={"add_item": "off"}, disabled={"expired"}))
    names = {t.name for t in await server.list_tools()}
    assert names == {"fake__search"}


async def test_hidden_context_param_not_in_schema():
    server, _ = server_for(Policy())
    tools_ = {t.name: t for t in await server.list_tools()}
    assert set(tools_["fake__search"].inputSchema["properties"]) == {"query"}
    assert "mcp_request_ctx" not in json.dumps(tools_["fake__add_item"].inputSchema)


def test_invalid_permission_rejected():
    with pytest.raises(ValueError, match="permiso 'maybe'"):
        server_for(Policy(perms={"search": "maybe"}))


async def test_ask_without_client_support_refuses_and_does_not_run():
    policy = Policy(perms={"add_item": "ask"})
    server, module = server_for(policy)
    with pytest.raises(ToolError) as e:
        await server.call_tool("fake__add_item", {"item_id": "a1"})
    assert "confirmación" in str(e.value) and "ALLOW fake add_item" in str(e.value)
    assert module.CALLS == []
    assert policy.events[-1]["outcome"] == "denied"


@pytest.mark.parametrize(
    "answer, runs",
    [
        (ElicitResult(action="accept", content={"confirm": True}), True),
        (ElicitResult(action="accept", content={"confirm": False}), False),
        (ElicitResult(action="decline"), False),
    ],
)
async def test_ask_uses_elicitation(answer, runs):
    policy = Policy(perms={"add_item": "ask"})
    server, module = server_for(policy)
    asked = []

    async def on_elicit(context, params):
        asked.append(params.message)
        return answer

    async with create_connected_server_and_client_session(server, elicitation_callback=on_elicit) as client:
        result = await client.call_tool("fake__add_item", {"item_id": "a1"})
    assert asked and "fake__add_item" in asked[0] and "a1" in asked[0]
    assert result.isError is (not runs)
    assert module.CALLS == (["a1"] if runs else [])
    assert policy.events[-1]["outcome"] == ("ok" if runs else "denied")


async def test_ask_with_client_without_elicitation_refuses():
    server, module = server_for(Policy(perms={"add_item": "ask"}))
    async with create_connected_server_and_client_session(server) as client:
        result = await client.call_tool("fake__add_item", {"item_id": "a1"})
    assert result.isError and "no admite confirmaciones" in result.content[0].text
    assert module.CALLS == []


async def test_auto_runs_without_asking():
    server, module = server_for(Policy())
    async with create_connected_server_and_client_session(server) as client:
        result = await client.call_tool("fake__add_item", {"item_id": "b2"})
    assert not result.isError and module.CALLS == ["b2"]


async def test_settings_reach_ctx():
    server, _ = server_for(Policy(settings={"language": "es", "ratio": 2}))
    result = await server.call_tool("fake__search", {"query": "q"})
    settings = json.loads(result[0].text)["settings"]
    assert settings == {"language": "es", "limit": 5, "ratio": 2.0, "safe": True}


@pytest.mark.parametrize(
    "overrides, error",
    [
        ({"nope": 1}, "ajuste desconocido 'nope'"),
        ({"limit": "5"}, "debe ser int"),
        ({"limit": True}, "debe ser int"),
        ({"safe": 1}, "debe ser bool"),
    ],
)
def test_merge_settings_validates(overrides, error):
    module = make_module("fake", SOURCE)
    with pytest.raises(ValueError, match=error):
        merge_settings(module, overrides)


def test_validate_module_settings_and_reserved_param():
    bad = SOURCE.replace('"safe": True}', '"safe": True, "Bad": [1]}')
    errors = validate_module(make_module("fake", bad))
    assert any("SETTINGS: la clave 'Bad'" in e for e in errors)
    reserved = SOURCE.replace("async def expired(ctx)", "async def expired(ctx, mcp_request_ctx: str = '')")
    assert any("reservado" in e for e in validate_module(make_module("fake", reserved)))


async def test_audit_events_have_outcome_and_arg_names_only():
    policy = Policy()
    server, _ = server_for(policy)
    await server.call_tool("fake__search", {"query": "secreto-personal"})
    with pytest.raises(ToolError):
        await server.call_tool("fake__expired", {})
    ok, expired = policy.events
    assert ok["tool"] == "fake__search" and ok["outcome"] == "ok" and ok["args"] == ["query"]
    assert ok["write"] is False and ok["permission"] == "auto"
    assert "secreto-personal" not in json.dumps(policy.events)
    assert expired["outcome"] == "session_expired"


# --------------------------------------------------------------------------- config.toml


def test_defaults_without_file(tmp_path):
    cfg = config.load(tmp_path / "config.toml")
    assert cfg.site_enabled("x")
    assert cfg.permission("x", "f", writes=False, current_fingerprint=None) == "auto"
    assert cfg.permission("x", "f", writes=True, current_fingerprint=None) == "ask"


def test_auto_write_requires_reviewed_fingerprint():
    cfg = config.parse({"sites": {"web": {"writes": "auto", "reviewed": "abc"}}})
    assert cfg.permission("web", "f", True, "abc") == "auto"
    assert cfg.permission("web", "f", True, "changed") == "ask"
    cfg = config.parse({"sites": {"web": {"permissions": {"f": "auto"}}}})
    assert cfg.permission("web", "f", True, "abc") == "ask"  # nunca aprobado
    assert cfg.permission("web", "f", False, None) == "auto"


@pytest.mark.parametrize(
    "data, error",
    [
        ({"defaults": {"writes": "yes"}}, "permiso 'yes'"),
        ({"other": {}}, "secciones desconocidas"),
        ({"sites": {"Bad-Name": {}}}, "id de web no válido"),
        ({"sites": {"web": {"enabled": "no"}}}, "enabled"),
        ({"sites": {"web": {"colour": 1}}}, "claves desconocidas"),
        ({"sites": {"web": {"permissions": {"f": "always"}}}}, "permiso 'always'"),
        ({"sites": {"web": {"settings": {"x": [1]}}}}, "settings"),
    ],
)
def test_parse_errors(data, error):
    with pytest.raises(config.ConfigError, match=error):
        config.parse(data)


def test_malformed_file_falls_back_to_safe_defaults(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "ROOT", tmp_path)
    (tmp_path / "config.toml").write_text("[defaults\nwrites=", encoding="utf-8")
    with pytest.raises(config.ConfigError):
        config.load()
    assert config.load_or_default().writes == "ask"


def test_dump_and_load_roundtrip(tmp_path):
    cfg = config.Config(writes="off")
    sc = cfg.edit("web")
    sc.enabled = False
    sc.disabled_tools = ["b", "a"]
    sc.reviewed = "abc123"
    sc.permissions = {"f": "auto"}
    sc.settings = {"language": "es \"x\"", "limit": 3, "ratio": 0.5, "safe": False}
    cfg.edit("empty")
    path = config.save(cfg, tmp_path / "config.toml")
    loaded = config.load(path)
    assert loaded.writes == "off" and "empty" not in loaded.sites
    assert loaded.sites["web"] == config.SiteConfig(
        enabled=False, disabled_tools=["a", "b"], writes=None, reviewed="abc123",
        permissions={"f": "auto"}, settings=sc.settings)


async def test_config_policy_applies_file_and_writes_audit(tmp_path):
    module = file_module(tmp_path)
    fp = config.fingerprint(module)
    cfg = config.parse({"sites": {"fake": {"disabled_tools": ["expired"], "writes": "auto",
                                           "reviewed": fp, "settings": {"language": "es"}}}})
    audit = tmp_path / "logs" / "audit.jsonl"
    policy = config.ConfigPolicy(cfg, [module], audit_file=audit)
    server = create_server([module], profile_dir=lambda s: tmp_path / s, pool=FakePool(), policy=policy)
    assert {t.name for t in await server.list_tools()} == {"fake__search", "fake__add_item"}
    await server.call_tool("fake__add_item", {"item_id": "z"})  # auto: módulo aprobado
    assert module.CALLS == ["z"]
    assert config.read_audit(path=audit)[-1]["outcome"] == "ok"

    (tmp_path / "fake.py").write_text(SOURCE + "\n# cambio\n", encoding="utf-8")
    policy = config.ConfigPolicy(cfg, [module], audit_file=audit)  # huella nueva
    assert policy.permission("fake", "add_item", True) == "ask"


# --------------------------------------------------------------------------- servidor y consola


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "ROOT", tmp_path)
    monkeypatch.setattr(paths, "LOGS_DIR", tmp_path / "logs")
    return tmp_path


async def test_build_server_respects_config(home):
    from mcp_maker.server import build_server

    all_tools = {t.name for t in await build_server(config.Config()).list_tools()}
    assert "openlibrary__search_books" in all_tools
    cfg = config.parse({"sites": {"openlibrary": {"disabled_tools": ["search_books"]}}})
    names = {t.name for t in await build_server(cfg).list_tools()}
    assert names == all_tools - {"openlibrary__search_books"}
    cfg = config.parse({"sites": {"openlibrary": {"enabled": False}}})
    assert not any(n.startswith("openlibrary__") for n in
                   {t.name for t in await build_server(cfg).list_tools()})
    cfg = config.parse({"sites": {"openlibrary": {"settings": {"nope": 1}}}})
    assert not any(n.startswith("openlibrary__") for n in
                   {t.name for t in await build_server(cfg).list_tools()})


def test_cli_enable_disable_and_list(home):
    out = tools.run(["disable", "openlibrary", "search_books"])
    assert "desactivada" in out
    assert config.load().site("openlibrary").disabled_tools == ["search_books"]
    listing = tools.run(["list", "openlibrary"])
    assert "openlibrary__search_books" in listing and "no se carga" in listing
    tools.run(["enable", "openlibrary", "search_books"])
    tools.run(["disable", "openlibrary"])
    assert not config.load().site_enabled("openlibrary")
    with pytest.raises(tools.UsageError, match="no tiene la tool"):
        tools.run(["disable", "openlibrary", "nope"])


def test_cli_auto_write_needs_interactive_console(home, tmp_path, monkeypatch):
    module = file_module(tmp_path)
    monkeypatch.setattr(tools, "_module", lambda site: module)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False, raising=False)
    with pytest.raises(tools.UsageError, match="consola interactiva"):
        tools.run(["permission", "fake", "add_item", "auto"])
    with pytest.raises(tools.UsageError, match="consola interactiva"):
        tools.run(["review", "fake"])
    tools.run(["permission", "fake", "add_item", "off"])  # restringir no exige consola
    assert config.load().site("fake").permissions == {"add_item": "off"}

    monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)
    monkeypatch.setattr("builtins.input", lambda prompt: "s")
    tools.run(["permission", "fake", "writes", "auto"])
    cfg = config.load()
    assert cfg.site("fake").writes == "auto" and cfg.site("fake").reviewed == config.fingerprint(module)


def test_cli_settings(home, tmp_path, monkeypatch):
    module = file_module(tmp_path)
    monkeypatch.setattr(tools, "_module", lambda site: module)
    out = tools.run(["settings", "fake", "language=es", "limit=7"])
    assert "language = 'es'" in out and "limit = 7" in out and "(por defecto)" in out
    assert config.load().site("fake").settings == {"language": "es", "limit": 7}
    with pytest.raises(tools.UsageError, match="debe ser bool"):
        tools.run(["settings", "fake", "safe=maybe"])


def test_cli_log(home):
    assert "Sin llamadas" in tools.run(["log"])
    audit = config.audit_path()
    audit.parent.mkdir(parents=True)
    audit.write_text(json.dumps({"ts": 0, "tool": "a__b", "outcome": "ok", "permission": "auto",
                                 "seconds": 0.5}) + "\nbasura\n", encoding="utf-8")
    assert "a__b" in tools.run(["log", "5"])


async def test_doctor_uses_settings_and_reports_bad_ones():
    from mcp_maker.doctor import INVALID, OK, check_module

    module = make_module("fake", SOURCE)
    pool = FakePool()
    ok = await check_module(module, pool.get, settings={"language": "es"})
    assert [r.status for r in ok] == [OK]
    bad = await check_module(module, pool.get, settings={"nope": 1})
    assert bad[0].status == INVALID and "nope" in bad[0].detail
