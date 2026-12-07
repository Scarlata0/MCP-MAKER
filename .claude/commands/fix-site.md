---
description: Detecta y repara las tools de una web que han dejado de funcionar
argument-hint: <site>
---

Repara las tools de: $ARGUMENTS

1. Ejecuta `python -m mcp_maker.doctor <site>`.
2. `SESION`: no es un fallo del módulo; pide al usuario que ejecute
   `python -m mcp_maker.login <site>` y vuelve a pasar el doctor.
3. `ROTA` o `VACIO`: la web ha cambiado. Para cada función afectada, vuelve a investigarla con el
   explorador (fase 3 de `docs/GENERADOR.md`), corrige la función y verifica con
   `mcp_maker.call` y `mcp_maker.doctor`.
4. `INVALIDO`: corrige el módulo para que cumpla `docs/CONTRATO_SITES.md`.
5. Informa de qué estaba roto, qué cambió en la web y qué has corregido.
