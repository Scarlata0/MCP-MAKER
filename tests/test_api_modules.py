"""Módulos de API (BROWSER = False): sin Chromium ni perfil. No necesitan navegador instalado."""

import importlib
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import pytest

from conftest import make_module
from mcp_maker import paths
from mcp_maker.runtime import ApiContext, BrowserPool, create_server, validate_module


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        url = urlsplit(self.path)
        if url.path == "/search.json":
            if self.headers.get("X-Api-Key") != "clave-de-test":
                return self._json(401, {"error": "bad key"})
            q = parse_qs(url.query).get("q", [""])[0]
            return self._json(200, {"docs": [{"key": "/works/1", "title": f"{q} 1", "junk": 1}]})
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
def api_url():
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()


SOURCE = '''
import os
SITE = "books"
BASE_URL = "{base}"
LOGIN_URL = None
BROWSER = False
WRITE_TOOLS = set()
MIN_INTERVAL_S = 0
SMOKE_TESTS = {{"search_books": {{"query": "dune"}}}}

async def search_books(ctx, query: str) -> list[dict]:
    """Busca libros. Devuelve id y título."""
    r = await ctx.request.get(f"{{BASE_URL}}/search.json", params={{"q": query}},
                              headers={{"X-Api-Key": os.environ.get("BOOKS_API_KEY", "")}})
    if r.status in (401, 403):
        raise RuntimeError(f"search_books: la API rechazó la clave (HTTP {{r.status}})")
    data = await r.json()
    return [{{"id": d["key"], "title": d["title"]}} for d in data["docs"]]
'''


async def test_api_module_runs_without_browser(api_url, tmp_path, monkeypatch):
    monkeypatch.setenv("BOOKS_API_KEY", "clave-de-test")
    module = make_module("books", SOURCE.format(base=api_url))
    pool = BrowserPool(lambda site: tmp_path / site)
    server = create_server([module], profile_dir=lambda site: tmp_path / site, pool=pool)
    try:
        result = str(await server.call_tool("books__search_books", {"query": "dune"}))
        assert "dune 1" in result and "junk" not in result
        assert isinstance(await pool.get(module), ApiContext)
    finally:
        await pool.close()
    assert not (tmp_path / "books").exists() and not (tmp_path / "books.lock").exists()


async def test_api_key_missing_gives_clear_error(api_url, tmp_path, monkeypatch):
    from mcp.server.fastmcp.exceptions import ToolError

    monkeypatch.delenv("BOOKS_API_KEY", raising=False)
    module = make_module("books", SOURCE.format(base=api_url))
    pool = BrowserPool(lambda site: tmp_path / site)
    server = create_server([module], profile_dir=lambda site: tmp_path / site, pool=pool)
    try:
        with pytest.raises(ToolError, match="rechazó la clave"):
            await server.call_tool("books__search_books", {"query": "dune"})
    finally:
        await pool.close()


def test_api_module_cannot_declare_login(api_url):
    module = make_module("books", SOURCE.format(base=api_url).replace("LOGIN_URL = None", 'LOGIN_URL = "https://x.test/login"'))
    assert any("BROWSER = False" in e for e in validate_module(module))


def test_api_template_is_valid():
    assert validate_module(importlib.import_module("sites._template_api")) == []


def test_load_env(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text("MCPM_TEST_KEY=desde-env\nMCPM_TEST_EXISTING=no-pisar\n", encoding="utf-8")
    monkeypatch.delenv("MCPM_TEST_KEY", raising=False)
    monkeypatch.setenv("MCPM_TEST_EXISTING", "original")
    assert paths.load_env(env) is True
    assert os.environ["MCPM_TEST_KEY"] == "desde-env"
    assert os.environ["MCPM_TEST_EXISTING"] == "original"
    monkeypatch.delenv("MCPM_TEST_KEY")
    assert paths.load_env(tmp_path / "no-existe.env") is False


MULTI = '''
import time
SITE = "multi"
BASE_URL = "{base}"
LOGIN_URL = None
BROWSER = False
WRITE_TOOLS = set()
MIN_INTERVAL_S = 0.25
SMOKE_TESTS = {{"three_requests": {{}}}}

async def three_requests(ctx) -> list[float]:
    """Hace tres peticiones seguidas y devuelve cuándo salió cada una."""
    times = []
    for _ in range(3):
        times.append(time.monotonic())
        await ctx.request.get(f"{{BASE_URL}}/search.json", params={{"q": "x"}})
    return times
'''


async def test_min_interval_applies_between_requests_of_one_call(api_url, tmp_path):
    module = make_module("multi", MULTI.format(base=api_url))
    pool = BrowserPool(lambda site: tmp_path / site)
    server = create_server([module], profile_dir=lambda site: tmp_path / site, pool=pool)
    try:
        import time

        start = time.monotonic()
        await server.call_tool("multi__three_requests", {})
        first_call = time.monotonic() - start
        # 3 peticiones: la primera sin espera, las otras dos separadas 0.25 s
        assert 0.45 <= first_call < 1.5
        start = time.monotonic()
        await server.call_tool("multi__three_requests", {})
        # la segunda llamada también espera el intervalo al empezar
        assert time.monotonic() - start >= 0.7
    finally:
        await pool.close()


async def test_doctor_also_throttles_requests(api_url, tmp_path):
    import time

    from mcp_maker.doctor import OK, check_module

    module = make_module("multi", MULTI.format(base=api_url))
    pool = BrowserPool(lambda site: tmp_path / site)
    try:
        start = time.monotonic()
        results = await check_module(module, pool.get)
        assert results[0].status == OK and time.monotonic() - start >= 0.45
    finally:
        await pool.close()


def test_throttled_context_delegates():
    from mcp_maker.runtime import RateLimiter, ThrottledContext

    class Fake:
        request = None
        def new_page(self):
            return "page"

    ctx = ThrottledContext(Fake(), RateLimiter(0))
    assert ctx.new_page() == "page" and ctx.request is None
