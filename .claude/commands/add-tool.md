---
description: Añade tools nuevas a una web que ya tiene módulo en sites/
argument-hint: <site> <qué quieres que haga>
---

Añade al módulo existente lo siguiente: $ARGUMENTS

Sigue `docs/GENERADOR.md`, fases 3 a 6, solo para lo pedido:

1. Lee `sites/<site>.py` para no duplicar ni romper lo que ya hay.
   Si el módulo usa una API (`BROWSER = False`), busca primero lo pedido en la API; solo si no
   está, investígalo con el explorador (y entonces el módulo pasa a `BROWSER = True`).
2. Si la petición es ambigua o da para varias tools, propón brevemente cuáles y con qué
   parámetros antes de investigar. Si está clara, la petición ya es el visto bueno.
3. Investiga con el explorador, actualiza el módulo (incluidos `WRITE_TOOLS` y `SMOKE_TESTS`) y
   verifica con `mcp_maker.call` y `mcp_maker.doctor`.
4. Informa de lo añadido. Recuerda que hay que reiniciar Claude Code para ver las tools nuevas.
