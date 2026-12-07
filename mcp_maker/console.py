"""Lectura de consola compatible con asyncio para el grabador y el login.

Se usa un hilo *daemon* en lugar de `asyncio.to_thread`: así, si el usuario cierra el navegador
mientras se espera una línea, el proceso puede terminar sin quedarse colgado en `input()`.
"""

from __future__ import annotations

import asyncio
import sys
import threading


def read_line(prompt: str = "") -> asyncio.Future[str | None]:
    """Devuelve un futuro con la siguiente línea de stdin (None si stdin se cierra)."""
    loop = asyncio.get_running_loop()
    fut: asyncio.Future[str | None] = loop.create_future()

    def worker() -> None:
        try:
            line: str | None = input(prompt)
        except (EOFError, KeyboardInterrupt):
            line = None
        except Exception:  # stdin no disponible
            line = None
        if not loop.is_closed():
            loop.call_soon_threadsafe(lambda: fut.done() or fut.set_result(line))

    threading.Thread(target=worker, daemon=True).start()
    return fut


async def wait_for_close_or_line(context, prompt: str = "") -> str | None:
    """Espera a una línea de consola o a que se cierre el navegador (devuelve None)."""
    closed = asyncio.Event()
    context.on("close", lambda *_: closed.set())
    line = read_line(prompt)
    closed_task = asyncio.ensure_future(closed.wait())
    await asyncio.wait({line, closed_task}, return_when=asyncio.FIRST_COMPLETED)
    closed_task.cancel()
    return line.result() if line.done() else None
