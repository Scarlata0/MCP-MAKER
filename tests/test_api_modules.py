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
