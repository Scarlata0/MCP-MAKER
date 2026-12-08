"""Fase 4: servidor por Streamable HTTP con token obligatorio."""

import asyncio
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client  # noqa: F401 (nombre estable en mcp 1.x)
from mcp.types import ElicitResult

from conftest import make_module
from mcp_maker import server as main_server
from mcp_maker.runtime import ToolPolicy, create_server

ROOT = Path(__file__).resolve().parents[1]
TOKEN = "t" * 40

SOURCE = '''
SITE = "fake"
BASE_URL = "https://fake.test"
LOGIN_URL = None
WRITE_TOOLS = {"add_item"}
MIN_INTERVAL_S = 0
SMOKE_TESTS = {}
CALLS = []

async def search(ctx, query: str) -> dict:
    """Busca."""
    return {"query": query}

async def add_item(ctx, item_id: str) -> dict:
    """Añade (modifica datos)."""
    CALLS.append(item_id)
    return {"added": item_id}
'''


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class FakePool:
    async def get(self, module):
        return object()

    async def close(self):
        pass


class AskWrites(ToolPolicy):
    def permission(self, site, function, writes):
        return "ask" if writes else "auto"


@pytest.mark.parametrize("token, ok", [(None, False), ("corto", False), (" " + "x" * 40, False), (TOKEN, True)])
def test_check_token(token, ok):
    if ok:
        assert main_server.check_token(token) == token
    else:
        with pytest.raises(ValueError, match="MCP_MAKER_TOKEN"):
            main_server.check_token(token)


def test_main_refuses_http_without_token(monkeypatch, tmp_path):
    monkeypatch.delenv("MCP_MAKER_TOKEN", raising=False)
    monkeypatch.setattr(main_server.paths, "load_env", lambda: False)
    with pytest.raises(SystemExit) as e:
        main_server.main(["--http", "--port", str(free_port())])
    assert e.value.code == 2


def test_host_without_http_is_an_error():
    with pytest.raises(SystemExit):
        main_server.main(["--host", "0.0.0.0"])


def test_new_token(capsys):
    main_server.main(["--new-token"])
    token = capsys.readouterr().out.strip()
    assert len(token) >= main_server.MIN_TOKEN_LEN and main_server.check_token(token)


async def serve(app, port):
    import uvicorn

    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    task = asyncio.create_task(srv.serve())
    for _ in range(100):
        if srv.started:
            break
        await asyncio.sleep(0.05)
    return srv, task


async def test_http_auth_and_elicitation_in_process():
    module = make_module("fake", SOURCE)
    mcp = create_server([module], profile_dir=lambda s: Path(s), pool=FakePool(), policy=AskWrites())
    port = free_port()
    srv, task = await serve(main_server.http_app(mcp, TOKEN), port)
    url = f"http://127.0.0.1:{port}/mcp"
    try:
        async with httpx.AsyncClient() as client:
            for headers in ({}, {"Authorization": "Bearer " + "x" * 40}, {"Authorization": TOKEN}):
                r = await client.post(url, json={}, headers=headers)
                assert r.status_code == 401 and "Bearer" in r.headers["www-authenticate"]

        async def accept(context, params):
            return ElicitResult(action="accept", content={"confirm": True})

        async with streamablehttp_client(url, headers={"Authorization": f"Bearer {TOKEN}"}) as (r, w, _):
            async with ClientSession(r, w, elicitation_callback=accept) as session:
                await session.initialize()
                names = {t.name for t in (await session.list_tools()).tools}
                assert names == {"fake__search", "fake__add_item"}
                result = await session.call_tool("fake__add_item", {"item_id": "a1"})
                assert not result.isError and module.CALLS == ["a1"]
    finally:
        srv.should_exit = True
        await task


async def test_real_server_over_http_lists_same_tools_as_stdio(tmp_path):
    """Arranca `python -m mcp_maker.server --http` como lo haría el usuario en la VM."""
    port = free_port()
    env = {**os.environ, "MCP_MAKER_TOKEN": TOKEN, "MCP_MAKER_HOME": str(tmp_path)}
    proc = subprocess.Popen([sys.executable, "-m", "mcp_maker.server", "--http", "--port", str(port)],
                            cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                    break
            except OSError:
                assert proc.poll() is None, proc.stderr.read().decode()
                await asyncio.sleep(0.1)
        url = f"http://127.0.0.1:{port}/mcp"
        async with httpx.AsyncClient() as client:
            assert (await client.post(url, json={})).status_code == 401
        async with streamablehttp_client(url, headers={"Authorization": f"Bearer {TOKEN}"}) as (r, w, _):
            async with ClientSession(r, w) as session:
                await session.initialize()
                http_tools = {t.name: t.inputSchema for t in (await session.list_tools()).tools}
        stdio_tools = {t.name: t.inputSchema for t in await main_server.build_server().list_tools()}
        assert http_tools == stdio_tools and "openlibrary__search_books" in http_tools
    finally:
        proc.terminate()
        proc.wait(timeout=10)


async def test_bridge_forwards_tools_and_confirmations():
    from mcp.shared.memory import create_connected_server_and_client_session

    from mcp_maker.bridge import Bridge

    module = make_module("fake", SOURCE)
    mcp = create_server([module], profile_dir=lambda s: Path(s), pool=FakePool(), policy=AskWrites())
    port = free_port()
    srv, task = await serve(main_server.http_app(mcp, TOKEN), port)
    url = f"http://127.0.0.1:{port}/mcp"
    asked = []

    async def accept(context, params):
        asked.append(params.message)
        return ElicitResult(action="accept", content={"confirm": True})

    try:
        bridge = Bridge()
        async with streamablehttp_client(url, headers={"Authorization": f"Bearer {TOKEN}"}) as (r, w, _):
            async with ClientSession(r, w, elicitation_callback=bridge.elicit) as remote:
                await remote.initialize()
                bridge.remote = remote
                # cliente local que admite confirmaciones
                async with create_connected_server_and_client_session(
                        bridge.server, elicitation_callback=accept) as local:
                    names = {t.name for t in (await local.list_tools()).tools}
                    assert names == {"fake__search", "fake__add_item"}
                    ok = await local.call_tool("fake__add_item", {"item_id": "b1"})
                    assert not ok.isError and module.CALLS == ["b1"] and "fake__add_item" in asked[0]
                # cliente local sin confirmaciones: la escritura se rechaza
                async with create_connected_server_and_client_session(bridge.server) as local:
                    denied = await local.call_tool("fake__add_item", {"item_id": "b2"})
                    assert denied.isError and module.CALLS == ["b1"]
                    read = await local.call_tool("fake__search", {"query": "q"})
                    assert not read.isError
    finally:
        srv.should_exit = True
        await task


def test_bridge_refuses_without_token(monkeypatch):
    from mcp_maker import bridge, paths

    monkeypatch.delenv("MCP_MAKER_TOKEN", raising=False)
    monkeypatch.setattr(paths, "load_env", lambda: False)
    with pytest.raises(SystemExit) as e:
        bridge.main(["http://127.0.0.1:1/mcp"])
    assert e.value.code == 2
