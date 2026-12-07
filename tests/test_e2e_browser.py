"""Prueba de extremo a extremo con Chromium real contra un servidor HTTP local.

Se omite si Playwright no puede lanzar Chromium (p. ej. falta `playwright install chromium`).
En entornos con Chromium en otra ruta, usa MCP_CHROMIUM_PATH.
"""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import pytest
from mcp.server.fastmcp.exceptions import ToolError

from conftest import make_module
from mcp_maker.runtime import BrowserPool, create_server


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        url = urlsplit(self.path)
        if url.path == "/api/search":
            q = parse_qs(url.query).get("q", [""])[0]
            self._json(200, {"results": [{"id": 1, "title": f"{q} 1", "junk": "x"}]})
        elif url.path == "/api/me":
            if "session=ok" in (self.headers.get("Cookie") or ""):
                self._json(200, {"user": "ana"})
            else:
                self._json(401, {"error": "login"})
        elif url.path == "/login":
            self.send_response(200)
            self.send_header("Set-Cookie", "session=ok; Path=/")
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(b"<p>ok</p>")
        else:
            self._json(404, {})

    def _json(self, status, data):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@pytest.fixture(scope="module")
def base_url():
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()


SOURCE = '''
SITE = "local"
BASE_URL = "{base}"
LOGIN_URL = "{base}/login"
WRITE_TOOLS = set()
MIN_INTERVAL_S = 0
SMOKE_TESTS = {{"search": {{"query": "dune"}}}}

async def search(ctx, query: str) -> list[dict]:
    """Busca. Devuelve id y título."""
    r = await ctx.request.get(f"{{BASE_URL}}/api/search", params={{"q": query}})
    data = await r.json()
    return [{{"id": it["id"], "title": it["title"]}} for it in data["results"]]

async def me(ctx) -> dict:
    """Usuario con sesión iniciada."""
    r = await ctx.request.get(f"{{BASE_URL}}/api/me")
    if r.status in (401, 403):
        raise RuntimeError(f"SESSION_EXPIRED: me devolvió HTTP {{r.status}}")
    return await r.json()
'''


async def _chromium_available():
    from playwright.async_api import async_playwright
    import os
    try:
        async with async_playwright() as pw:
            kwargs = {"executable_path": os.environ["MCP_CHROMIUM_PATH"]} if os.environ.get("MCP_CHROMIUM_PATH") else {}
            browser = await pw.chromium.launch(**kwargs)
            await browser.close()
        return True
    except Exception:
        return False


async def test_end_to_end(base_url, tmp_path):
    if not await _chromium_available():
        pytest.skip("Chromium no disponible")
    module = make_module("local", SOURCE.format(base=base_url))
    pool = BrowserPool(lambda site: tmp_path / site)
    server = create_server([module], profile_dir=lambda site: tmp_path / site, pool=pool)
    try:
        result = await server.call_tool("local__search", {"query": "dune"})
        assert "dune 1" in str(result) and "junk" not in str(result)

        with pytest.raises(ToolError, match="SESSION_EXPIRED"):
            await server.call_tool("local__me", {})

        # "Iniciar sesión" en el mismo perfil: la cookie se comparte con context.request.
        ctx = await pool.get(module)
        page = await ctx.new_page()
        await page.goto(f"{base_url}/login")
        await page.close()
        assert "ana" in str(await server.call_tool("local__me", {}))

        # Un segundo proceso no puede abrir el mismo perfil: mensaje claro.
        other = BrowserPool(lambda site: tmp_path / site)
        with pytest.raises(RuntimeError, match="solo puede usarlo un proceso"):
            await other.get(module)
        await other.close()
    finally:
        await pool.close()
    assert (tmp_path / "local").is_dir()

    # Al cerrar el contexto se libera el bloqueo del perfil.
    from mcp_maker.runtime import ProfileLock

    lock = ProfileLock(tmp_path / "local")
    lock.acquire()
    lock.release()


async def test_recorder_captures_labeled_traffic(base_url, tmp_path):
    if not await _chromium_available():
        pytest.skip("Chromium no disponible")
    import os
    from playwright.async_api import async_playwright
    from mcp_maker.recorder import Recorder

    out = tmp_path / "cap.jsonl"
    rec = Recorder(out)
    async with async_playwright() as pw:
        kwargs = {"executable_path": os.environ["MCP_CHROMIUM_PATH"]} if os.environ.get("MCP_CHROMIUM_PATH") else {}
        ctx = await pw.chromium.launch_persistent_context(str(tmp_path / "prof"), headless=True, **kwargs)
        ctx.on("response", rec.on_response)
        page = await ctx.new_page()
        rec.task = "login"
        await page.goto(f"{base_url}/login")
        rec.task = "search_film"
        await page.evaluate("q => fetch('/api/search?q=' + q + '&token=SECRET').then(r => r.json())", "dune")
        await page.wait_for_timeout(300)
        await rec.finish()
        await ctx.close()

    lines = [json.loads(line) for line in out.read_text(encoding="utf-8").splitlines()]
    by_task = {line["task"]: line for line in lines}
    assert set(by_task) >= {"login", "search_film"}
    search = by_task["search_film"]
    assert search["resource_type"] == "fetch" and "dune 1" in search["body"]
    assert "SECRET" not in search["url"]
    text = out.read_text(encoding="utf-8").lower()
    assert "session=ok" not in text and '"cookie"' not in text


async def test_doctor_with_real_browser(base_url, tmp_path):
    if not await _chromium_available():
        pytest.skip("Chromium no disponible")
    from mcp_maker.doctor import OK, check_module

    module = make_module("local", SOURCE.format(base=base_url))
    pool = BrowserPool(lambda site: tmp_path / site)
    try:
        results = await check_module(module, pool.get)
    finally:
        await pool.close()
    assert [(r.function, r.status) for r in results] == [("search", OK)]
