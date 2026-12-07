# Procedimiento: generar el módulo de una web

Instrucciones para Claude Code. Se usan desde los comandos `/new-site`, `/add-tool` y
`/fix-site`, o cuando el usuario pide "crea/actualiza las tools de `<web>`".

**Principio:** el usuario no programa ni graba. Claude Code investiga la web por sí mismo con el
explorador, **propone** qué tools crear, las construye y las verifica. El trabajo del usuario es
revisar la propuesta y pedir cambios o tools nuevas, siempre en el chat. Solo hay dos cosas que
hace él con sus manos: iniciar sesión y aprobar las escrituras.

## Herramientas

- **Explorador** (servidor MCP `mcp-maker-explorer`, en `.mcp.json`): `open_site`, `snapshot`,
  `screenshot`, `navigate`, `click`, `fill`, `press`, `select_option`, `go_back`, `set_task`,
  `list_requests`, `get_request`, `fetch_get`, `allow_mutations`, `close_site`. Guarda todo el
  tráfico saneado en `captures/<site>/explore-*.jsonl`.
- `python -m mcp_maker.call <site> <función> clave=valor ...`: ejecuta una función de lectura
  del módulo como lo haría el servidor MCP.
- `python -m mcp_maker.doctor <site>`: ejecuta los `SMOKE_TESTS`.
- `python -m mcp_maker.login <site> <url>`: login manual del usuario.
- Un perfil solo admite un proceso: **`close_site` antes de `call`, `doctor` o `login`**, y
  `open_site` de nuevo después si hace falta seguir explorando.

## Fase 1: reconocimiento

1. Elige el id de la web (`SITE`): minúsculas ASCII, p. ej. `letterboxd`. Si ya existe
   `sites/<site>.py`, léelo: se **actualiza**, no se reescribe.
2. Comprueba que la web es compatible: nada de banca, pagos ni dinero (regla 8). Si el
   explorador devuelve `warning` de captcha o antibot, **para**: no lo resuelvas ni lo eludas;
   informa al usuario de que la web no es compatible (regla 7).
3. `open_site(site, url)` y recorre la web como un usuario curioso: portada, buscador, fichas,
   listados, filtros, paginación, perfil y secciones de la cuenta. Usa `snapshot` (y
   `screenshot` si el diseño importa) y mira en `new_requests` qué API usa la propia web.
4. **Sesión:** si lo interesante exige cuenta y no hay sesión (aparece "Sign in", redirige al
   login, la API devuelve 401/403), `close_site` y pide al usuario que ejecute
   `python -m mcp_maker.login <site> <url_de_login>`. **Nunca** escribas credenciales tú.

## Fase 2: propuesta (punto de revisión del usuario)

Presenta un catálogo en una tabla, ordenado por utilidad para un agente:

| Tool | Tipo | Parámetros | Devuelve | Cómo (endpoint o página) |
|---|---|---|---|---|
| `search_films` | lectura | `query: str, limit: int = 10` | id, título, año, url | `GET /api/search?q=` (JSON) |
| `add_to_watchlist` | **escritura** | `film_id: str` | confirmación | `POST /film/<id>/watchlist` |

Criterios:
- Empieza por lecturas útiles y estables; un primer catálogo de 4 a 10 tools es suficiente.
- Las escrituras se proponen, pero se marcan claramente y solo se exploran si el usuario las
  aprueba.
- Junta tareas parecidas en una tool con parámetros en lugar de muchas tools casi iguales.
- Señala lo que no se puede hacer o es frágil (sin API, solo DOM, contenido dinámico).

**Espera la respuesta del usuario.** Puede aprobar, quitar, renombrar o pedir más tools. No
generes código hasta tener el visto bueno (con `/add-tool`, el visto bueno es la propia
petición).

## Fase 3: investigación de cada tool

Para cada tool aprobada:
1. `set_task("<nombre_de_la_tool>")`.
2. Hazla en el navegador **al menos dos veces con valores distintos** (dos búsquedas, dos
   fichas) para distinguir parámetros variables de fijos.
3. `list_requests(task=...)` y `get_request(id)`: encuentra la petición que trae los datos, su
   método, parámetros y el formato de la respuesta. Ignora analítica y publicidad.
4. Confirma con `fetch_get` variando parámetros (paginación, límite, idioma…).
5. Si no hay API JSON, la tool leerá el HTML: con `get_request` del documento identifica una
   estructura estable (atributos `data-*`, JSON incrustado, `<meta>`, roles) y evita clases CSS
   generadas.
6. Autenticación y CSRF: averigua de dónde sale el token (cookie, `<meta>`, campo oculto) para
   obtenerlo **en tiempo de ejecución**. Las cabeceras sensibles aparecen como `<redacted>`:
   eso indica que existen, no su valor.
7. **Escrituras:** el explorador bloquea POST/PUT/DELETE y lo indica en `blocked_mutations`.
   - Si una *lectura* usa POST (GraphQL, buscadores), pide permiso con `allow_mutations` y
     explica el motivo.
   - Para una *escritura* aprobada, avisa al usuario de lo que vas a hacer en su cuenta, usa
     `allow_mutations(True, motivo)`, hazla una vez, deshazla si se puede (añadir → quitar) y
     vuelve a `allow_mutations(False, ...)`.

## Fase 4: escritura del módulo

Escribe `sites/<site>.py` siguiendo [CONTRATO_SITES.md](CONTRATO_SITES.md) al pie de la letra
(referencia: `sites/_template.py`):
- Una función async por tool, con `ctx` primero, type hints y docstring en español que diga qué
  hace y qué devuelve (es lo que lee el agente).
- Respuestas filtradas: solo campos útiles, con nombres claros.
- `WRITE_TOOLS` con todas las escrituras, `MIN_INTERVAL_S` (≥ 1 s salvo motivo),
  `SMOKE_TESTS` con argumentos de ejemplo estables y **solo de lectura**.
- Errores con `RuntimeError("<funcion>: <motivo>")`; sesión caducada con
  `SESSION_EXPIRED:` (401/403 o redirección al login).
- **Prohibido** copiar cookies, tokens, IDs de sesión o datos personales de las capturas.

## Fase 5: verificación

1. `close_site`.
2. `python -m mcp_maker.call <site> <función> ...` para cada lectura, con varios valores,
   incluidos casos límite (búsqueda sin resultados, id inexistente).
3. `python -m mcp_maker.doctor <site>` hasta que todo salga `OK`. Si sale `SESION`, pide al
   usuario que inicie sesión.
4. Las escrituras no se ejecutan con `call`: indica al usuario cómo probarlas como tools MCP
   (Claude Code le pedirá confirmación).
5. Corrige y repite. Si algo no se puede resolver, explícalo en vez de inventar.

## Fase 6: informe al usuario

- Tabla final de tools (lectura/escritura) y qué devuelve cada una.
- Supuestos, limitaciones y lo que quedó fuera.
- Cómo usarlas: el servidor `mcp-maker` ya está en `.mcp.json`; en otra carpeta o en Claude
  Desktop, ver el README. Hay que reiniciar Claude Code para que cargue las tools nuevas.
- Sugerencias de tools adicionales que el usuario puede pedir con `/add-tool`.

## Reparación (`/fix-site`)

`python -m mcp_maker.doctor <site>` → para cada función `ROTA` o `VACIO`, vuelve a la fase 3
solo para esa tool (la web cambió), actualiza la función y verifica de nuevo. `SESION` no es un
fallo del módulo: pide al usuario que inicie sesión.

## Plan B: grabación manual

Si el explorador no puede reproducir una tarea (flujos raros, extensiones, 2FA en medio), pide
al usuario que la grabe con `python -m mcp_maker.recorder <site> <url>` y usa esas capturas en
la fase 3. El formato es el mismo.
