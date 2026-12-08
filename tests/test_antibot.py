"""Antibot: modo sigiloso opcional, detección de retos y espera a que el usuario los resuelva."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from mcp.server.fastmcp.exceptions import ToolError

from conftest import make_module
from mcp_maker.doctor import ANTIBOT, OK, SESSION, Result, check_module, exit_code
from mcp_maker.runtime import (
    CHALLENGE_REQUIRED,
    BrowserPool,
    create_server,
    is_challenge_response,
    real_user_agent,
    stealth_enabled,
    stealth_launch_kwargs,
)

# ------------------------------------------------------------------ unidad


def test_stealth_launch_kwargs_adds_flags_once():
    kw = stealth_launch_kwargs({"args": ["--foo"], "service_workers": "block"})
    assert kw["args"] == ["--foo", "--disable-blink-features=AutomationControlled"]
    assert kw["ignore_default_args"] == ["--enable-automation"]
    assert kw["service_workers"] == "block"
    assert stealth_launch_kwargs(kw) == kw
    assert stealth_launch_kwargs({"ignore_default_args": True})["ignore_default_args"] is True


def test_stealth_env(monkeypatch):
    monkeypatch.delenv("MCP_STEALTH", raising=False)
    assert not stealth_enabled()  # opcional: desactivado por defecto
    monkeypatch.setenv("MCP_STEALTH", "1")
    assert stealth_enabled()
    monkeypatch.setenv("MCP_STEALTH", "0")
    assert not stealth_enabled()


def test_real_user_agent():
    ua = "Mozilla/5.0 (X11) AppleWebKit/537.36 (KHTML, like Gecko) HeadlessChrome/158.0.0.0 Safari/537.36"
    assert "HeadlessChrome" not in real_user_agent(ua) and "Chrome/158" in real_user_agent(ua)


@pytest.mark.parametrize(
    "status,headers,body,expected",
    [
        (403, {"cf-mitigated": "challenge"}, "", True),
        (403, {}, "<script>window._cf_chl_opt = {}</script>", True),
        (503, {}, "<title>Just a moment...</title>", True),
        (200, {}, "<p>captcha en el texto de una ficha</p>", False),
        (403, {}, '{"error": "forbidden"}', False),
    ],
)
def test_is_challenge_response(status, headers, body, expected):
    assert is_challenge_response(status, headers, body) is expected


def test_doctor_antibot_exit_code():
    assert exit_code([Result("a", "f", OK), Result("a", "g", ANTIBOT)]) == 2
    assert exit_code([Result("a", "f", SESSION), Result("a", "g", ANTIBOT)]) == 2


CHALLENGE_SOURCE = '''
SITE = "cf"
BASE_URL = "https://cf.test"
LOGIN_URL = None
WRITE_TOOLS = set()
MIN_INTERVAL_S = 0
SMOKE_TESTS = {"blocked": {}}

async def blocked(ctx) -> dict:
    """Siempre recibe el reto."""
    raise RuntimeError("CHALLENGE_REQUIRED: la web pide verificación humana")
'''


class _Pool:
    async def get(self, module):
        return "ctx"

    async def close(self):
        pass


async def test_doctor_classifies_challenge():
    module = make_module("cf", CHALLENGE_SOURCE)
    results = await check_module(module, _Pool().get)
    assert [r.status for r in results] == [ANTIBOT]


async def test_tool_error_explains_how_to_solve():
    module = make_module("cf", CHALLENGE_SOURCE)
    server = create_server([module], profile_dir=lambda s: None, pool=_Pool())
    with pytest.raises(ToolError) as exc:
        await server.call_tool("cf__blocked", {})
    msg = str(exc.value)
    assert "CHALLENGE_REQUIRED" in msg and "a mano" in msg and "python -m mcp_maker.login cf" in msg


# ------------------------------------------------------------------ con Chromium

class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/headers":
            data = {"ua": self.headers.get("User-Agent", ""), "cookie": bool(self.headers.get("Cookie"))}
            self._send(200, "application/json", json.dumps(data))
        elif self.path == "/wall":
            if "pass=1" in (self.headers.get("Cookie") or ""):
                self._send(200, "text/html", "<title>Dentro</title><p>ok</p>")
            else:
                self._send(403, "text/html", "<title>Just a moment...</title>"
                           "<script>window._cf_chl_opt = {};</script>")
        else:
            self._send(200, "text/html", "<title>Inicio</title><p>hola</p>",
                       cookie="pass=0" if self.path == "/" else None)

    def _send(self, status, ctype, body, cookie=None):
        data = body.encode()
        self.send_response(status)
        self.send_header("Content-Type", f"{ctype}; charset=utf-8")
        if cookie:
            self.send_header("Set-Cookie", f"{cookie}; Path=/")
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


@pytest.fixture(scope="module")
def base_url():
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()


@pytest.fixture
async def pool(tmp_path):
    from test_e2e_browser import _chromium_available

    if not await _chromium_available():
        pytest.skip("Chromium no disponible")
    p = BrowserPool(lambda site: tmp_path / site)
    yield p
    await p.close()


SITE_SOURCE = '''
SITE = "local"
BASE_URL = "{base}"
LOGIN_URL = None
WRITE_TOOLS = set()
MIN_INTERVAL_S = 0
SMOKE_TESTS = {{}}

async def noop(ctx) -> dict:
    """Nada."""
    return {{}}
'''


async def test_headless_looks_like_regular_chrome(pool, base_url, monkeypatch):
    monkeypatch.setenv("MCP_STEALTH", "1")
    ctx = await pool.get(make_module("local", SITE_SOURCE.format(base=base_url)))
    page = ctx.pages[0]
    await page.goto(base_url)
    webdriver, ua = await page.evaluate("[navigator.webdriver, navigator.userAgent]")
    assert webdriver is False and "HeadlessChrome" not in ua
    sent = await (await ctx.request.get(f"{base_url}/headers")).json()
    assert "HeadlessChrome" not in sent["ua"] and sent["ua"] == ua


async def test_browser_fetch_and_pass_challenge(pool, base_url):
    from mcp_maker.runtime import browser_fetch, challenge_present, pass_challenge

    ctx = await pool.get(make_module("local", SITE_SOURCE.format(base=base_url)))
    r = await browser_fetch(ctx, f"{base_url}/headers", base_url)
    assert r["status"] == 200 and json.loads(r["body"])["cookie"] is True
    with pytest.raises(RuntimeError, match=CHALLENGE_REQUIRED):
        await browser_fetch(ctx, f"{base_url}/wall", base_url)

    page = ctx.pages[0]
    await page.goto(f"{base_url}/wall")
    assert await challenge_present(page)
    with pytest.raises(RuntimeError, match=CHALLENGE_REQUIRED):  # headless: no espera
        await pass_challenge(page)
    await ctx.add_cookies([{"name": "pass", "value": "1", "url": base_url}])
    await page.goto(f"{base_url}/wall")
    await pass_challenge(page)  # ya no hay reto


async def test_wait_for_human_detects_solution(pool, base_url):
    import asyncio

    from mcp_maker.runtime import wait_for_human

    ctx = await pool.get(make_module("local", SITE_SOURCE.format(base=base_url)))
    page = ctx.pages[0]
    await page.goto(f"{base_url}/wall")

    async def human():  # simula al usuario resolviendo el reto
        await asyncio.sleep(0.5)
        await ctx.add_cookies([{"name": "pass", "value": "1", "url": base_url}])
        await page.goto(f"{base_url}/wall")

    task = asyncio.create_task(human())
    assert await wait_for_human(page, timeout_s=10, poll_s=0.2)
    await task
    assert await page.title() == "Dentro"


async def test_explorer_fetch_via_browser(tmp_path, base_url):
    from test_e2e_browser import _chromium_available

    from mcp_maker.explorer import Explorer

    if not await _chromium_available():
        pytest.skip("Chromium no disponible")
    ex = Explorer(profile_dir=lambda s: tmp_path / "p" / s, captures_dir=lambda s: tmp_path / "c" / s)
    try:
        await ex.open("local", base_url, headless=True)
        r = await ex.fetch_get("/headers")
        assert r["via"] == "browser" and r["status"] == 200
        blocked = await ex.fetch_get("/wall", via_browser=False)
        assert blocked["via"] == "request" and "warning" in blocked
        nav = await ex.navigate("/wall")
        assert "wait_for_human" in nav["warning"]  # headless: no espera, avisa
        with pytest.raises(RuntimeError, match="oculto"):
            await ex.wait_for_human(1)
    finally:
        await ex.close()
