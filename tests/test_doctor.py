import asyncio
import io

from conftest import make_module
from mcp_maker import doctor
from mcp_maker.doctor import BROKEN, EMPTY, OK, SESSION, Result, check_module, exit_code

SOURCE = '''
import asyncio
SITE = "doc"
BASE_URL = "https://doc.test"
LOGIN_URL = None
WRITE_TOOLS = {"write_thing"}
MIN_INTERVAL_S = 0
SMOKE_TESTS = {
    "good": {"query": "x"},
    "empty": {},
    "expired": {},
    "broken": {},
    "slow": {},
}

async def good(ctx, query: str) -> list[dict]:
    """Bien."""
    return [{"q": query, "ctx": ctx}]

async def empty(ctx) -> list[dict]:
    """Vacía."""
    return []

async def expired(ctx) -> dict:
    """Sesión caducada."""
    raise RuntimeError("SESSION_EXPIRED: HTTP 401")

async def broken(ctx) -> dict:
    """Rota."""
    raise KeyError("results")

async def slow(ctx) -> dict:
    """Lenta."""
    await asyncio.sleep(5)
    return {"a": 1}

async def untested(ctx) -> dict:
    """Sin smoke test."""
    return {}

async def write_thing(ctx) -> dict:
    """Escribe (nunca se ejecuta en el doctor)."""
    raise AssertionError("el doctor no debe ejecutar funciones de escritura")
'''


async def _ctx(module):
    return "ctx"


async def test_check_module_classifies_results():
    module = make_module("doc", SOURCE)
    results = {r.function: r for r in await check_module(module, _ctx, timeout_s=0.2)}
    assert results["good"].status == OK and "1 elementos" in results["good"].detail
    assert results["empty"].status == EMPTY
    assert results["expired"].status == SESSION
    assert results["broken"].status == BROKEN and "results" in results["broken"].detail
    assert results["slow"].status == BROKEN and "sin respuesta" in results["slow"].detail
    assert "write_thing" not in results and "untested" not in results
    assert doctor.untested_functions(module) == ["untested"]


async def test_context_failure_reported_once():
    async def failing(module):
        raise RuntimeError("perfil en uso")

    results = await check_module(make_module("doc", SOURCE), failing)
    assert len(results) == 1 and results[0].status == BROKEN and "perfil en uso" in results[0].detail


def test_exit_codes():
    assert exit_code([Result("a", "f", OK)]) == 0
    assert exit_code([]) == 0
    assert exit_code([Result("a", "f", OK), Result("a", "g", SESSION)]) == 2
    assert exit_code([Result("a", "f", SESSION), Result("a", "g", EMPTY)]) == 1


def test_report_mentions_login_and_repair():
    out = io.StringIO()
    doctor.print_report(
        [Result("doc", "f", SESSION, "SESSION_EXPIRED: x"), Result("doc", "g", BROKEN, "boom")],
        {"doc": ["h"]},
        out=out,
    )
    text = out.getvalue()
    assert "python -m mcp_maker.login doc" in text
    assert "regraba" in text and "sin SMOKE_TESTS para h" in text


def test_run_without_sites(capsys, monkeypatch):
    # no depende de las webs reales que haya en sites/
    import mcp_maker.server

    monkeypatch.setattr(mcp_maker.server, "load_sites", lambda site=None: ([], {}))
    assert asyncio.run(doctor.run(None)) == 0
    assert "No hay webs" in capsys.readouterr().out
