"""Tests del explorador con Chromium real contra una web local (se omiten sin Chromium)."""

import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import pytest

from mcp_maker.call import _to_jsonable, parse_args_list
from mcp_maker.explorer import Explorer, build_server, compact, is_noise

PAGE = """<!doctype html><html><head><title>Pelis</title></head><body>
<h1>Pelis</h1>
<input aria-label="Título" id="q">
<button onclick="buscar()">Buscar</button>
<button onclick="fetch('/api/add', {method: 'POST', body: 'id=1'})">Añadir a mi lista</button>
<ul id="res"></ul>
<script>
async function buscar() {
  const r = await fetch('/api/search?q=' + encodeURIComponent(document.getElementById('q').value));
  const data = await r.json();
  document.getElementById('res').innerHTML =
    data.results.map(f => '<li><a href="/film/' + f.id + '">' + f.title + '</a></li>').join('');
}
</script></body></html>"""

POSTS = []


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        url = urlsplit(self.path)
        if url.path == "/":
            self._send(200, "text/html", PAGE)
        elif url.path == "/api/search":
            q = parse_qs(url.query).get("q", [""])[0]
            self._send(200, "application/json", json.dumps({"results": [{"id": 1, "title": f"{q} 1"}]}))
        elif url.path.startswith("/film/"):
            self._send(200, "text/html", "<html><head><title>Ficha</title></head><body><h1>Dune</h1></body></html>")
        elif url.path == "/captcha":
            self._send(200, "text/html", "<html><body><p>Verify you are human</p></body></html>")
        elif url.path == "/cf-challenge":
            # Reto de Cloudflare en otro idioma: se detecta por la marca del HTML, no por el texto
            self._send(403, "text/html", "<html><head><title>Hetkinen…</title></head><body><p>Odota</p>"
                       "<script>window._cf_chl_opt = {cType: 'managed'};</script></body></html>")
        elif url.path == "/cf-es":
            self._send(403, "text/html", "<html><head><title>Un momento…</title></head>"
                       "<body><h2>Verificación de seguridad en curso</h2></body></html>")
        else:
            self._send(404, "text/plain", "no")

    def do_POST(self):
        POSTS.append(self.path)
        self._send(200, "application/json", '{"ok": true}')

    def _send(self, status, ctype, body):
        data = body.encode()
        self.send_response(status)
        self.send_header("Content-Type", f"{ctype}; charset=utf-8")
        self.send_header("Set-Cookie", "session=SECRETO; Path=/")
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
async def explorer(tmp_path):
    from test_e2e_browser import _chromium_available

    if not await _chromium_available():
        pytest.skip("Chromium no disponible")
    ex = Explorer(profile_dir=lambda s: tmp_path / "profiles" / s, captures_dir=lambda s: tmp_path / "captures" / s)
    yield ex
    if ex.site is not None:
        await ex.close()


async def test_explore_read_task(explorer, base_url):
    opened = await explorer.open("local", base_url, headless=True)
    assert opened["title"] == "Pelis" and opened["captures_file"].endswith(".jsonl")

    snap = (await explorer.snapshot())["snapshot"]
    ref = re.search(r'textbox "Título" \[ref=(e\d+)\]', snap).group(1)

    explorer.set_task("search_film")
    await explorer.fill(ref, "dune")
    result = await explorer.click('role=button[name="Buscar"]')
    assert any("/api/search?q=dune" in r["url"] for r in result["new_requests"])

    listed = explorer.list_requests(task="search_film")["requests"]
    detail = explorer.get_request(listed[-1]["id"])
    assert "dune 1" in detail["body"] and "cookie" not in json.dumps(detail).lower()

    fetched = await explorer.fetch_get("/api/search", {"q": "alien"})
    assert fetched["status"] == 200 and "alien 1" in fetched["body"]

    explorer.set_task("get_film")
    snap = (await explorer.snapshot())["snapshot"]
    link = re.search(r'link "dune 1" \[ref=(e\d+)\]', snap).group(1)
    film = await explorer.click(link)
    assert film["title"] == "Ficha" and film["url"].endswith("/film/1")

    summary = await explorer.close()
    assert summary["requests_by_task"]["search_film"] >= 2
    text = open(summary["captures_file"], encoding="utf-8").read()
    assert "SECRETO" not in text and '"get_film"' in text


async def test_mutations_blocked_until_allowed(explorer, base_url):
    POSTS.clear()
    await explorer.open("local", base_url, headless=True)
    blocked = await explorer.click('role=button[name="Añadir a mi lista"]')
    assert blocked["blocked_mutations"][0]["method"] == "POST" and "note" in blocked
    assert POSTS == []

    explorer.allow_mutations(True, "test: el usuario aprobó añadir")
    allowed = await explorer.click('role=button[name="Añadir a mi lista"]')
    assert "blocked_mutations" not in allowed and POSTS == ["/api/add"]
    explorer.allow_mutations(False, "fin")


async def test_unknown_ref_fails_fast(explorer, base_url):
    await explorer.open("local", base_url, headless=True)
    with pytest.raises(ValueError, match="vuelve a llamar a snapshot"):
        await explorer.click("e999")


async def test_captcha_warning(explorer, base_url):
    await explorer.open("local", f"{base_url}/captcha", headless=True)
    assert "captcha" in (await explorer.snapshot())["warning"]


@pytest.mark.parametrize("path", ["/cf-challenge", "/cf-es"])
async def test_cloudflare_challenge_warning(explorer, base_url, path):
    result = await explorer.open("local", f"{base_url}{path}", headless=True)
    assert "antibot" in result["warning"]


async def test_normal_page_has_no_warning(explorer, base_url):
    result = await explorer.open("local", f"{base_url}/film/1", headless=True)
    assert "warning" not in result


async def test_requires_open_site():
    with pytest.raises(RuntimeError, match="open_site"):
        await Explorer().snapshot()


async def test_server_tools_and_annotations():
    tools = {t.name: t for t in await build_server(Explorer()).list_tools()}
    assert {"open_site", "close_site", "snapshot", "click", "fill", "list_requests", "get_request",
            "fetch_get", "allow_mutations", "set_task"} <= set(tools)
    assert tools["allow_mutations"].annotations.destructiveHint is True
    assert tools["snapshot"].annotations.readOnlyHint is True
    assert not any("eval" in name or "script" in name for name in tools)


def test_helpers():
    assert is_noise("https://www.google-analytics.com/g/collect") and not is_noise("https://letterboxd.com/s")
    rec = {"url": "https://x.test/a", "task": "t", "method": "GET", "status": 200,
           "resource_type": "fetch", "content_type": "application/json; charset=utf-8", "body": "{}"}
    assert compact(rec, 3) == {"id": 3, "task": "t", "method": "GET", "status": 200, "type": "fetch",
                               "content_type": "application/json", "url": "https://x.test/a", "body_chars": 2}
    assert parse_args_list(["query=dune", "limit=3", "flag=true", "ids=[1,2]"]) == {
        "query": "dune", "limit": 3, "flag": True, "ids": [1, 2]}
    with pytest.raises(ValueError):
        parse_args_list(["sinigual"])
    assert _to_jsonable(([], {"result": [1]})) == [1]
