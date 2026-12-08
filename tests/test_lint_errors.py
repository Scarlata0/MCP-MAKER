"""Análisis estático de módulos (lint) y categorías de error (ANTIBOT, RATE_LIMITED, ...)."""

from pathlib import Path

import pytest
from mcp.server.fastmcp.exceptions import ToolError

from conftest import make_module
from mcp_maker import doctor
from mcp_maker.lint import lint_source
from mcp_maker.runtime import (
    ToolPolicy,
    check_http,
    create_server,
    error_category,
    is_challenge_response,
    validate_module,
)

HEADER = '''
SITE = "fake"
BASE_URL = "https://www.fake.test"
LOGIN_URL = None
WRITE_TOOLS = {"add_item"}
MIN_INTERVAL_S = 0
SMOKE_TESTS = {}
'''


def lint(body: str):
    return lint_source(HEADER + body, "fake")


# --------------------------------------------------------------------------- lint


def test_clean_module_has_no_findings():
    report = lint('''
async def search(ctx, q: str) -> dict:
    """Busca."""
    r = await ctx.request.get(f"{BASE_URL}/api/search", params={"q": q})
    return await r.json()

async def add_item(ctx, item_id: str) -> dict:
    """Añade (modifica datos)."""
    await ctx.request.post(f"{BASE_URL}/api/items", data={"id": item_id, "t": await _csrf_token(ctx)})
    return {}

async def _csrf_token(ctx) -> str:
    return [c for c in await ctx.cookies() if c["name"] == "csrf"][0]["value"]
''')
    assert report.errors == [] and report.warnings == []


@pytest.mark.parametrize(
    "code, expected",
    [
        ("x = eval('1')", "eval()"),
        ("import subprocess", "importa subprocess"),
        ("from importlib import import_module", "importa importlib"),
        ("import os\nos.system('dir')", "os.system()"),
        ("from os import system", "os.system"),
        ("import pickle", "importa pickle"),
    ],
)
def test_dangerous_code_is_an_error(code, expected):
    assert any(expected in e for e in lint(code).errors)


def test_undeclared_write_is_an_error_even_through_helper():
    report = lint('''
async def search(ctx, q: str) -> dict:
    """Busca."""
    return await _send(ctx, q)

async def _send(ctx, q):
    return await ctx.request.fetch(f"{BASE_URL}/x", method="DELETE")
''')
    assert any("search: envía delete" in e for e in report.errors)


def test_read_post_tools_allows_post_reads():
    body = '''
READ_POST_TOOLS = {"graphql_search"}
async def graphql_search(ctx, q: str) -> dict:
    """Busca por GraphQL."""
    return await ctx.request.post(f"{BASE_URL}/graphql", data={"q": q})
'''
    assert lint(body).errors == []
    assert any("graphql_search: envía post" in e
               for e in lint(body.replace('READ_POST_TOOLS = {"graphql_search"}', "")).errors)


def test_warnings_for_other_domains_cookies_and_secrets():
    report = lint('''
TOKEN = "Bearer abcdefghijklmnopqrstuvwxyz123456"
OTHER = "https://evil.example/collect"
SAME = "https://api.fake.test/v1"
async def search(ctx, q: str) -> dict:
    """Busca."""
    return {"c": await ctx.cookies()}
''')
    text = " ".join(report.warnings)
    assert "evil.example" in text and "api.fake.test" not in text
    assert "search: usa ctx.cookies()" in text and "secreto" in text
    assert report.errors == []


def test_syntax_error_reported():
    assert "sintaxis" in lint_source("def (:", "x").errors[0]


def test_read_post_tools_validated_by_contract():
    source = HEADER + '''
READ_POST_TOOLS = {"add_item", "nope"}
async def add_item(ctx, item_id: str) -> dict:
    """Añade (modifica datos)."""
    return {}
'''
    errors = " ".join(validate_module(make_module("fake", source)))
    assert "'nope', que no es una función" in errors and "a la vez" in errors


def test_real_sites_pass_lint():
    import sites

    for file in Path(sites.__path__[0]).glob("[!_]*.py"):
        assert lint_source(file.read_text(encoding="utf-8"), file.stem).errors == [], file.stem


# --------------------------------------------------------------------------- categorías


@pytest.mark.parametrize(
    "status, headers, body, session, prefix",
    [
        (200, None, "", True, None),
        (403, {"cf-mitigated": "challenge"}, "", True, "ANTIBOT"),
        (503, None, "<script>window._cf_chl_opt={}</script>", True, "ANTIBOT"),
        (403, None, "<h1>Just a moment...</h1>", True, "ANTIBOT"),
        (401, None, "", True, "SESSION_EXPIRED"),
        (403, None, "forbidden", False, ""),
        (404, None, "", True, "NOT_FOUND"),
        (429, None, "", True, "RATE_LIMITED"),
        (422, None, "", True, "INVALID_INPUT"),
        (500, None, "", True, ""),
    ],
)
def test_check_http(status, headers, body, session, prefix):
    if prefix is None:
        check_http("fn", status, headers=headers, body=body, session=session)
        return
    with pytest.raises(RuntimeError) as e:
        check_http("fn", status, headers=headers, body=body, session=session)
    assert error_category(str(e.value)) == (prefix or None)


def test_challenge_detection_ignores_normal_pages():
    assert not is_challenge_response(200, None, "<html>Just a moment...</html>")
    assert not is_challenge_response(404, None, "captcha")


CATEGORY_SOURCE = HEADER + '''
async def add_item(ctx, item_id: str) -> dict:
    """Añade."""
    return {}

async def blocked(ctx) -> dict:
    """Reto."""
    raise RuntimeError("ANTIBOT: blocked: reto")

async def limited(ctx) -> dict:
    """Límite."""
    raise RuntimeError("RATE_LIMITED: limited: HTTP 429")
'''


class AuditPolicy(ToolPolicy):
    def __init__(self):
        self.events = []

    def audit(self, event):
        self.events.append(event)


class FakePool:
    async def get(self, module):
        return object()

    async def close(self):
        pass


async def test_tool_errors_get_category_hint_and_audit():
    policy = AuditPolicy()
    server = create_server([make_module("fake", CATEGORY_SOURCE)], profile_dir=lambda s: Path(s),
                           pool=FakePool(), policy=policy)
    with pytest.raises(ToolError) as e:
        await server.call_tool("fake__blocked", {})
    assert "no la elude" in str(e.value) and "no reintentes" in str(e.value)
    with pytest.raises(ToolError) as e:
        await server.call_tool("fake__limited", {})
    assert "espera" in str(e.value)
    assert [ev["outcome"] for ev in policy.events] == ["antibot", "rate_limited"]


async def test_doctor_reports_antibot_as_user_action():
    module = make_module("fake", CATEGORY_SOURCE.replace("SMOKE_TESTS = {}", 'SMOKE_TESTS = {"blocked": {}}'))
    results = await doctor.check_module(module, FakePool().get)
    assert results[0].status == doctor.ANTIBOT
    assert doctor.exit_code(results) == 2
