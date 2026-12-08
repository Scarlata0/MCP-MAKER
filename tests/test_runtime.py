import asyncio
import importlib
import re
import time
from pathlib import Path

import pytest
from mcp.server.fastmcp.exceptions import ToolError

from conftest import make_module
from mcp_maker.runtime import RateLimiter, create_server, validate_module

GOOD = '''
from __future__ import annotations
SITE = "fake"
BASE_URL = "https://fake.test"
LOGIN_URL = None
WRITE_TOOLS = {"add_item"}
MIN_INTERVAL_S = 0
SMOKE_TESTS = {"search": {"query": "x"}}

async def search(ctx, query: str, limit: int = 5) -> list[dict]:
    """Busca cosas. Devuelve una lista."""
    return [{"q": query, "limit": limit, "ctx": str(ctx)}]

async def add_item(ctx, item_id: str) -> dict:
    """Añade un elemento (modifica datos)."""
    return {"added": item_id}

async def expired(ctx) -> dict:
    """Siempre falla con sesión caducada."""
    raise RuntimeError("SESSION_EXPIRED: HTTP 401")

async def broken(ctx) -> dict:
    """Siempre falla."""
    raise RuntimeError("broken: HTTP 500")

async def _helper(ctx):
    return None

def sync_function(x: int) -> int:
    return x
'''


class FakePool:
    def __init__(self):
        self.calls = []
        self.closed = False

    async def get(self, module):
        self.calls.append(module.SITE)
        return f"ctx-{module.SITE}"

    async def close(self):
        self.closed = True


def server_for(source=GOOD, prefix=True, pool=None):
    module = make_module("fake", source)
    return create_server([module], profile_dir=lambda s: Path("/nonexistent") / s,
                         prefix_tools=prefix, pool=pool or FakePool())


async def test_tools_registered_with_prefix_and_without_ctx():
    tools = {t.name: t for t in await server_for().list_tools()}
    assert set(tools) == {"fake__search", "fake__add_item", "fake__expired", "fake__broken"}
    schema = tools["fake__search"].inputSchema
    assert set(schema["properties"]) == {"query", "limit"}
    assert schema["required"] == ["query"]
    assert "ctx" not in str(schema)
    assert tools["fake__search"].description == "Busca cosas. Devuelve una lista."


async def test_tools_without_prefix():
    names = {t.name for t in await server_for(prefix=False).list_tools()}
    assert names == {"search", "add_item", "expired", "broken"}


async def test_annotations_follow_write_tools():
    tools = {t.name: t for t in await server_for().list_tools()}
    read, write = tools["fake__search"].annotations, tools["fake__add_item"].annotations
    assert read.readOnlyHint is True and read.destructiveHint is False
    assert write.readOnlyHint is False and write.destructiveHint is True


async def test_call_injects_context():
    pool = FakePool()
    server = server_for(pool=pool)
    result = await server.call_tool("fake__search", {"query": "hola"})
    assert "ctx-fake" in str(result) and "hola" in str(result)
    assert pool.calls == ["fake"]


async def test_session_expired_message_has_login_hint():
    with pytest.raises(ToolError) as e:
        await server_for().call_tool("fake__expired", {})
    assert "SESSION_EXPIRED" in str(e.value)
    assert "python -m mcp_maker.login fake" in str(e.value)


async def test_errors_are_readable():
    with pytest.raises(ToolError) as e:
        await server_for().call_tool("fake__broken", {})
    assert "broken: HTTP 500" in str(e.value)


@pytest.mark.parametrize(
    "patch, expected",
    [
        (("SITE = \"fake\"", "SITE = \"Fake!\""), "SITE="),
        (("LOGIN_URL = None\n", ""), "falta la constante LOGIN_URL"),
        (("WRITE_TOOLS = {\"add_item\"}", "WRITE_TOOLS = {\"nope\"}"), "WRITE_TOOLS menciona 'nope'"),
        (("{\"search\": {\"query\": \"x\"}}", "{\"add_item\": {}}"), "modifica datos"),
        (("async def search(ctx, query: str", "async def search(query: str"), "primer parámetro"),
        (("query: str, limit", "query, limit"), "no tiene type hint"),
        (('"""Busca cosas. Devuelve una lista."""', "pass"), "falta el docstring"),
    ],
)
def test_validation_errors(patch, expected):
    module = make_module("bad", GOOD.replace(*patch))
    errors = validate_module(module)
    assert any(expected in e for e in errors), errors
    with pytest.raises(ValueError):
        create_server([module], profile_dir=lambda s: Path(s), pool=FakePool())


def test_long_tool_name_rejected():
    long_name = "a" * 70
    module = make_module("long", GOOD + f'\nasync def {long_name}(ctx) -> dict:\n    """x"""\n    return {{}}\n')
    assert any("no cumple" in e and long_name in e for e in validate_module(module))


def test_template_is_valid():
    template = importlib.import_module("sites._template")
    assert validate_module(template) == []


async def test_rate_limiter_spaces_calls():
    limiter = RateLimiter(0.2)
    start = time.monotonic()
    await asyncio.gather(*(limiter.wait() for _ in range(3)))
    assert time.monotonic() - start >= 0.39


async def test_rate_limit_applies_per_site():
    source = GOOD.replace("MIN_INTERVAL_S = 0", "MIN_INTERVAL_S = 0.2")
    server = server_for(source)
    start = time.monotonic()
    await server.call_tool("fake__search", {"query": "a"})
    await server.call_tool("fake__search", {"query": "b"})
    assert time.monotonic() - start >= 0.19


def test_runtime_is_self_contained():
    """El exportador copia runtime.py: no puede importar nada más de mcp_maker."""
    source = Path(importlib.import_module("mcp_maker.runtime").__file__).read_text(encoding="utf-8")
    imports = re.findall(r"^\s*(?:from|import)\s+(\S+)", source, re.MULTILINE)
    assert imports and not any(m.split(".")[0] in ("mcp_maker", "sites") for m in imports)


def test_load_sites_reports_missing_site():
    from mcp_maker.server import load_sites, site_names

    assert "_template" not in site_names()
    modules, problems = load_sites("no_existe")
    assert modules == [] and "no_existe" in problems


def test_error_message_strips_playwright_call_log():
    from mcp_maker.runtime import error_message

    e = RuntimeError("APIRequestContext.get: HTTP fail\nCall log:\n  - cookie: session=SECRET")
    assert error_message(e) == "APIRequestContext.get: HTTP fail"
    assert error_message(KeyError()) == "KeyError"


def test_launch_error_message_distinguishes_missing_chromium(tmp_path):
    from mcp_maker.runtime import launch_error_message

    missing = RuntimeError(
        "BrowserType.launch_persistent_context: Executable doesn't exist at C:\\x\\chrome.exe\n"
        "Call log:\n  - cookie: session=SECRET"
    )
    msg = launch_error_message(tmp_path / "web", missing)
    assert "playwright install chromium" in msg
    assert "SECRET" not in msg and "otro proceso" not in msg

    other = launch_error_message(tmp_path / "web", RuntimeError("Target closed"))
    assert "Target closed" in other and "playwright install" not in other


def test_profile_lock_is_exclusive(tmp_path):
    from mcp_maker.runtime import ProfileLock

    first, second = ProfileLock(tmp_path / "web"), ProfileLock(tmp_path / "web")
    first.acquire()
    assert first.path == tmp_path / "web.lock"
    with pytest.raises(RuntimeError, match="solo puede usarlo un proceso"):
        second.acquire()
    first.release()
    second.acquire()  # libre de nuevo
    second.release()
    ProfileLock(tmp_path / "otra").acquire()  # otro perfil no se bloquea
