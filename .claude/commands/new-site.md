---
description: Investiga una web con el explorador, propone tools y genera su módulo MCP
argument-hint: <url> [notas: qué te interesa de la web]
---

Crea las tools MCP para esta web: $ARGUMENTS

Sigue `docs/GENERADOR.md` de principio a fin:

0. **API primero:** comprueba si la web tiene una API oficial, pública y gratuita. Si la tiene,
   todo se hace con la API (`BROWSER = False`, plantilla `sites/_template_api.py`); si necesita
   clave, explícame cómo conseguirla y que la añada yo a `.env` (nunca en el chat).
1. Sin API (o para lo que la API no cubra): reconocimiento con el explorador
   (`mcp-maker-explorer`). Si hace falta sesión, pide al usuario que ejecute
   `python -m mcp_maker.login <site> <url>`.
2. Propón el catálogo de tools en una tabla y **espera mi revisión** antes de escribir código.
3. Investiga cada tool aprobada, escribe `sites/<site>.py` y verifícalo con `mcp_maker.call` y
   `mcp_maker.doctor`.
4. Termina con el informe: tools creadas, cuáles modifican datos, limitaciones y sugerencias.

Respeta las reglas de `CLAUDE.md`: nada de secretos en el código, nada de captchas ni webs de
dinero, y las escrituras solo con mi aprobación.
