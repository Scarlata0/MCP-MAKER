"""Grabador de tareas: abre la web con el perfil persistente y guarda el tráfico relevante.

Uso: python -m mcp_maker.recorder <site> <url>

En la consola escribes el nombre de una tarea (snake_case, p. ej. `search_film`) y luego la
realizas en el navegador; todo el tráfico xhr/fetch/document queda etiquetado con esa tarea.
Comandos: `<nombre>` cambia de tarea, `-` quita la etiqueta, Enter muestra el resumen,
`fin` (o cerrar el navegador) termina.

Salida: captures/<site>/<timestamp>.jsonl (formato en docs/CONTRATO_SITES.md). Nunca se guardan
las cabeceras Cookie, Set-Cookie ni Authorization, y se ocultan los valores de campos y
cabeceras con pinta de contraseña o token.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from mcp_maker import paths
from mcp_maker.console import read_line
from mcp_maker.runtime import launch_context

RESOURCE_TYPES = {"xhr", "fetch", "document"}
MAX_BODY = 20_000
UNLABELED = "unlabeled"
REDACTED = "<redacted>"
TASK_RE = re.compile(r"^[a-z][a-z0-9_]{0,50}$")

DROP_HEADERS = {"cookie", "authorization", "proxy-authorization", "set-cookie"}
SENSITIVE_RE = re.compile(
    r"pass(word|wd)?$|^pwd$|secret|token|csrf|xsrf|otp|api[-_]?key|session|auth|signature",
    re.IGNORECASE,
)
TEXT_TYPES = ("json", "html", "xml", "text/", "javascript")


# --------------------------------------------------------------------------- saneado


def sanitize_headers(headers: dict[str, str]) -> dict[str, str]:
    """Quita cookies y autorización; oculta el valor de cabeceras con pinta de token."""
    out: dict[str, str] = {}
    for k, v in headers.items():
        lk = k.lower()
        if lk in DROP_HEADERS or lk.startswith(":"):
            continue
        out[lk] = REDACTED if SENSITIVE_RE.search(lk) else v
    return out


def _redact_obj(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {
            k: (REDACTED if isinstance(k, str) and SENSITIVE_RE.search(k) else _redact_obj(v))
            for k, v in obj.items()
        }
    if isinstance(obj, list):
        return [_redact_obj(v) for v in obj]
    return obj


def _redact_pairs(pairs: list[tuple[str, str]]) -> list[tuple[str, str]]:
    return [(k, REDACTED if SENSITIVE_RE.search(k) else v) for k, v in pairs]


def redact_post_data(post_data: str | None, content_type: str = "") -> str | None:
    """Oculta valores sensibles (contraseñas, tokens, CSRF…) del cuerpo de la petición."""
    if post_data is None:
        return None
    ct = content_type.lower()
    stripped = post_data.lstrip()
    if "json" in ct or stripped[:1] in ("{", "["):
        try:
            return json.dumps(_redact_obj(json.loads(post_data)), ensure_ascii=False)
        except ValueError:
            pass
    if "x-www-form-urlencoded" in ct or (
        "=" in post_data and not ct.startswith("multipart") and "\n" not in post_data
    ):
        pairs = parse_qsl(post_data, keep_blank_values=True)
        if pairs:
            return urlencode(_redact_pairs(pairs))
    if SENSITIVE_RE.search(post_data):
        return f"{REDACTED} (cuerpo de {len(post_data)} caracteres con campos sensibles)"
    return post_data[:MAX_BODY]


def redact_url(url: str) -> str:
    """Oculta en la query los parámetros con pinta de token."""
    parts = urlsplit(url)
    if not parts.query:
        return url
    pairs = parse_qsl(parts.query, keep_blank_values=True)
    return urlunsplit(parts._replace(query=urlencode(_redact_pairs(pairs))))


def is_text(content_type: str) -> bool:
    ct = content_type.lower()
    return any(t in ct for t in TEXT_TYPES)


def build_record(
    *,
    task: str,
    method: str,
    url: str,
    req_headers: dict[str, str],
    post_data: str | None,
    status: int,
    content_type: str,
    body: str | None,
    resource_type: str,
    ts: float | None = None,
) -> dict[str, Any]:
    """Construye una línea de captura ya saneada (formato de docs/CONTRATO_SITES.md)."""
    return {
        "ts": round(ts if ts is not None else time.time(), 3),
        "task": task,
        "method": method,
        "url": redact_url(url),
        "req_headers": sanitize_headers(req_headers),
        "post_data": redact_post_data(post_data, req_headers.get("content-type", "")),
        "status": status,
        "content_type": content_type,
        "body": body[:MAX_BODY] if body is not None and is_text(content_type) else None,
        "resource_type": resource_type,
    }


# --------------------------------------------------------------------------- grabación


class Recorder:
    def __init__(self, out_file: Path):
        self.out_file = out_file
        self.task = UNLABELED
        self.counts: Counter[str] = Counter()
        self.records: list[dict[str, Any]] = []  # en memoria, para el explorador
        self._fh = out_file.open("a", encoding="utf-8")
        self._pending: set[asyncio.Task] = set()

    def on_response(self, response) -> None:
        if response.request.resource_type not in RESOURCE_TYPES:
            return
        task = self.task  # la tarea activa en el momento de la respuesta
        t = asyncio.ensure_future(self._save(response, task))
        self._pending.add(t)
        t.add_done_callback(self._pending.discard)

    async def _save(self, response, task: str) -> None:
        req = response.request
        try:
            headers = await req.all_headers()
        except Exception:
            headers = dict(req.headers)
        try:
            post_data = req.post_data
        except Exception:
            post_data = None
        content_type = response.headers.get("content-type", "")
        body = None
        if is_text(content_type):
            try:
                body = await response.text()
            except Exception:  # redirecciones, cuerpos ya descartados…
                body = None
        record = build_record(
            task=task,
            method=req.method,
            url=req.url,
            req_headers=headers,
            post_data=post_data,
            status=response.status,
            content_type=content_type,
            body=body,
            resource_type=req.resource_type,
        )
        self._fh.write(json.dumps(record, ensure_ascii=False) + "\n")
        self._fh.flush()
        self.records.append(record)
        self.counts[task] += 1

    async def drain(self) -> None:
        """Espera a que se guarden las respuestas pendientes."""
        while self._pending:
            await asyncio.gather(*list(self._pending), return_exceptions=True)

    async def finish(self) -> None:
        await self.drain()
        self._fh.close()

    def summary(self) -> str:
        if not self.counts:
            return "  (aún no hay peticiones guardadas)"
        return "\n".join(f"  {t}: {n} peticiones" for t, n in sorted(self.counts.items()))


async def record(site: str, url: str) -> Path:
    out_dir = paths.captures_dir(site)
    out_dir.mkdir(parents=True, exist_ok=True)
    out_file = out_dir / f"{time.strftime('%Y%m%d-%H%M%S')}.jsonl"
    rec = Recorder(out_file)

    from playwright.async_api import async_playwright

    async with async_playwright() as pw:
        context = await launch_context(pw, paths.profile_dir(site), headless=False)
        closed = asyncio.Event()
        context.on("close", lambda *_: closed.set())
        context.on("response", rec.on_response)
        page = context.pages[0] if context.pages else await context.new_page()
        await page.goto(url)

        print(f"Grabando {site} en {out_file}")
        print("Escribe el nombre de una tarea (p. ej. search_film) y hazla en el navegador.")
        print("Comandos: <tarea> | - (sin etiqueta) | Enter (resumen) | fin")
        while True:
            line_fut = read_line(f"[{rec.task}] tarea> ")
            closed_wait = asyncio.ensure_future(closed.wait())
            await asyncio.wait({line_fut, closed_wait}, return_when=asyncio.FIRST_COMPLETED)
            closed_wait.cancel()
            if closed.is_set() or not line_fut.done():
                print("\nNavegador cerrado.")
                break
            line = line_fut.result()
            if line is None or line.strip().lower() in ("fin", "exit", "quit"):
                break
            cmd = line.strip()
            if not cmd:
                print(rec.summary())
            elif cmd == "-":
                rec.task = UNLABELED
            elif TASK_RE.match(cmd):
                rec.task = cmd
                print(f"Tarea activa: {cmd}. Hazla ahora en el navegador.")
            else:
                print("Nombre no válido: usa snake_case ASCII en inglés (p. ej. add_to_watchlist).")
        await rec.finish()
        if not closed.is_set():
            try:
                await context.close()
            except Exception:
                pass

    print("Resumen:\n" + rec.summary())
    print(f"Capturas en {out_file}")
    print(f'Siguiente paso: pide a Claude Code "genera el módulo de {site}" (docs/GENERADOR.md).')
    return out_file


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m mcp_maker.recorder", description=__doc__.splitlines()[0])
    parser.add_argument("site", help="id de la web (p. ej. letterboxd)")
    parser.add_argument("url", help="URL inicial (p. ej. https://letterboxd.com)")
    args = parser.parse_args(argv)
    paths.load_env()  # MCP_STEALTH igual que en el login y el servidor
    try:
        paths.check_site(args.site)
    except ValueError as e:
        sys.exit(str(e))
    asyncio.run(record(args.site, args.url))


if __name__ == "__main__":
    main()
