"""Puente stdio → HTTP: expone por stdio las tools de un servidor MCP-MAKER remoto (la VM).

Uso: python -m mcp_maker.bridge http://<ip-vm>:8765/mcp

Para clientes que solo saben lanzar servidores locales por stdio (Claude Desktop). El token se
lee de `MCP_MAKER_TOKEN` (o del `.env` del proyecto), nunca de la línea de comandos, para que no
quede en la configuración del cliente ni en la lista de procesos.

Reenvía la lista de tools y cada llamada. Si el servidor remoto pide una confirmación
(elicitation, tools `ask`), el puente se la pasa al cliente local; si el cliente local no admite
confirmaciones, la rechaza (nunca se aprueba sola). Solo depende de `mcp`: no ejecuta nada de
las webs ni abre navegadores.
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
from typing import Any

import mcp.types as types
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamablehttp_client
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server
from mcp.shared.context import RequestContext

log = logging.getLogger("mcp_maker")

TOKEN_ENV = "MCP_MAKER_TOKEN"


class Bridge:
    """Servidor stdio que delega en una ClientSession ya conectada al servidor remoto."""

    def __init__(self, name: str = "mcp-maker"):
        self.remote: ClientSession | None = None
        self.server: Server = Server(name)
        self._downstream: Any = None  # sesión del cliente local en la llamada en curso

        @self.server.list_tools()
        async def list_tools() -> list[types.Tool]:
            return (await self._remote().list_tools()).tools

        @self.server.call_tool(validate_input=False)  # valida el servidor remoto
        async def call_tool(name: str, arguments: dict[str, Any]) -> types.CallToolResult:
            self._downstream = self.server.request_context.session
            try:
                return await self._remote().call_tool(name, arguments)
            finally:
                self._downstream = None

    def _remote(self) -> ClientSession:
        if self.remote is None:
            raise RuntimeError("el puente no está conectado al servidor remoto")
        return self.remote

    async def elicit(self, context: RequestContext, params: types.ElicitRequestParams):
        """Reenvía al cliente local una confirmación pedida por el servidor remoto."""
        downstream = self._downstream
        caps = getattr(getattr(downstream, "client_params", None), "capabilities", None)
        if downstream is None or getattr(caps, "elicitation", None) is None:
            log.warning("el servidor remoto pidió una confirmación, pero el cliente local no la admite")
            return types.ElicitResult(action="decline")
        schema = getattr(params, "requestedSchema", None)
        if schema is None:
            return types.ElicitResult(action="decline")  # solo formularios (confirmaciones)
        return await downstream.elicit_form(params.message, schema)


async def run_bridge(url: str, token: str) -> None:
    bridge = Bridge()
    headers = {"Authorization": f"Bearer {token}"}
    async with streamablehttp_client(url, headers=headers) as (r, w, _):
        async with ClientSession(r, w, elicitation_callback=bridge.elicit) as remote:
            await remote.initialize()
            bridge.remote = remote
            log.info("puente conectado a %s", url)
            async with stdio_server() as (read, write):
                await bridge.server.run(read, write, bridge.server.create_initialization_options())


def main(argv: list[str] | None = None) -> None:
    import anyio

    from mcp_maker import paths
    from mcp_maker.runtime import configure_logging

    parser = argparse.ArgumentParser(prog="python -m mcp_maker.bridge", description=__doc__.splitlines()[0])
    parser.add_argument("url", help="URL del servidor remoto, p. ej. http://192.168.56.10:8765/mcp")
    ns = parser.parse_args(argv)
    configure_logging()
    paths.load_env()
    token = os.environ.get(TOKEN_ENV)
    if not token:
        log.error("falta %s (en el .env del proyecto o en el entorno del cliente)", TOKEN_ENV)
        sys.exit(2)
    if not ns.url.startswith(("http://", "https://")):
        parser.error("la URL debe empezar por http:// o https://")
    anyio.run(run_bridge, ns.url, token)


if __name__ == "__main__":
    main()
