# Procedimiento: generar el módulo de una web

Instrucciones para Claude Code. Se usan desde los comandos `/new-site`, `/add-tool` y
`/fix-site`, o cuando el usuario pide "crea/actualiza las tools de `<web>`".

**Principio:** el usuario no programa ni graba. Claude Code investiga la web por sí mismo,
**propone** qué tools crear, las construye y las verifica.

**API primero:** si la web tiene una API oficial, pública y gratuita, todo se hace con la API
(como el conector de Last.fm): es más rápida, más estable y no le afectan los cambios de diseño
ni los controles antibot. El explorador (navegador) es para las webs sin API o para lo que la API
no cubra. El trabajo del usuario es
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

## Fase 0: ¿tiene API pública y gratuita?

Antes de abrir el navegador:
1. Busca la documentación oficial de su API: búsqueda web ("<web> API documentation"), enlaces
   "API", "Developers" o "Desarrolladores" del pie de página, rutas como `/developers` o
   `/api`. Las APIs internas no documentadas que usa la propia web **no cuentan**: esas se
   descubren con el explorador.
2. Cuenta como API válida si es **oficial**, **gratuita** para uso personal (un plan gratis con
   límites razonables vale), sus **términos permiten** este uso y cubre lo que interesa de la
   web. Lee sus límites de peticiones para fijar `MIN_INTERVAL_S`.
3. **Claves:** si la API exige clave gratuita, explica al usuario cómo conseguirla (enlace y
   pasos) y pídele que la añada él a `.env` como `NOMBRE_API_KEY=...` (ver `.env.example`).
   **Nunca** le pidas que la pegue en el chat ni intentes leer `.env`. Si exige OAuth por
   usuario (p. ej. para escrituras en su cuenta), esa parte queda fuera de momento: ofrécela por
   el navegador o déjala fuera, y dilo.
4. Si existe un conector MCP conocido para esa web, menciónalo en una línea como información,
   pero sigue con el módulo propio.
5. Informa al usuario de lo encontrado en dos o tres líneas:
   - **Hay API:** el catálogo (fase 2) se basa en sus endpoints y el módulo usa
     `BROWSER = False` y `LOGIN_URL = None` (referencia: `sites/_template_api.py`). Investiga
     con la documentación y peticiones de prueba: para APIs sin clave, con peticiones directas;
     para las que tienen clave, escribe la función y pruébala con `mcp_maker.call`, que carga
     `.env` sin que tú veas la clave. Salta la fase 1 y el explorador salvo para lo que la API
     no cubra.
   - **Cubre solo una parte:** lo que haya en la API, por la API; el resto, con el explorador.
     El módulo necesita entonces `BROWSER = True` (las llamadas a la API funcionan igual con
     `ctx.request`).
   - **No hay API:** continúa con la fase 1.

## Fase 1: reconocimiento (webs sin API)

1. Elige el id de la web (`SITE`): minúsculas ASCII, p. ej. `letterboxd`. Si ya existe
   `sites/<site>.py`, léelo: se **actualiza**, no se reescribe. Lee también
   [PATRONES.md](PATRONES.md): lo aprendido con otras webs (autenticación, CSRF, errores
   engañosos, antibot).
2. Comprueba que la web es compatible: nada de banca, pagos ni dinero (regla 8). Si el
   explorador devuelve `warning` de captcha o antibot (regla 7): con el navegador
   visible, pide al usuario que lo resuelva en la ventana y llama a `wait_for_human`; con
   `headless=True`, `close_site` y vuelve a abrir con `headless=False`. Para probar endpoints que
   den el reto, usa `fetch_get` con `via_browser=True` desde una pestaña de la misma web. En el
   módulo, usa `runtime.browser_fetch` y `runtime.pass_challenge` (docs/CONTRATO_SITES.md). Nunca
   resuelvas tú el captcha.
3. `open_site(site, url)` y recorre la web como un usuario curioso: portada, buscador, fichas,
   listados, filtros, paginación, perfil y secciones de la cuenta. Usa `snapshot` (y
   `screenshot` si el diseño importa) y mira en `new_requests` qué API usa la propia web.
4. **Sesión:** si lo interesante exige cuenta y no hay sesión (aparece "Sign in", redirige al
   login, la API devuelve 401/403), `close_site` y pide al usuario que ejecute
   `python -m mcp_maker.login <site> <url_de_login>`. **Nunca** escribas credenciales tú.

## Fase 2: propuesta (punto de revisión del usuario)

Presenta un catálogo en una tabla, ordenado por utilidad para un agente:

| Tool | Tipo | Parámetros | Devuelve | Cómo (API oficial, endpoint interno o página) |
|---|---|---|---|---|
| `search_films` | lectura | `query: str, limit: int = 10` | id, título, año, url | API oficial `GET /search.json?q=` |
| `add_to_watchlist` | **escritura** | `film_id: str` | confirmación | `POST /film/<id>/watchlist` |

Criterios:
- Empieza por lecturas útiles y estables; un primer catálogo de 4 a 10 tools es suficiente.
- Las escrituras se proponen, pero se marcan claramente y solo se exploran si el usuario las
  aprueba.
- Junta tareas parecidas en una tool con parámetros en lugar de muchas tools casi iguales.
- Señala lo que no se puede hacer o es frágil (sin API, solo DOM, contenido dinámico).
- Si hay preferencias que cambian de un usuario a otro (idioma, región, cuenta o lista por
  defecto), propónlas como `SETTINGS` del módulo en vez de parámetros repetidos en cada tool.

**Espera la respuesta del usuario.** Puede aprobar, quitar, renombrar o pedir más tools. No
generes código hasta tener el visto bueno (con `/add-tool`, el visto bueno es la propia
petición).

## Fase 3: investigación de cada tool

Con API oficial: comprueba en la documentación y con peticiones de prueba los parámetros, la
paginación, los errores y los campos útiles de cada endpoint; los pasos de abajo con el
explorador solo hacen falta para lo que la API no cubre.

Para cada tool aprobada (sin API):
1. `set_task("<nombre_de_la_tool>")`.
2. Hazla en el navegador **al menos dos veces con valores distintos** (dos búsquedas, dos
   fichas) para distinguir parámetros variables de fijos.
3. `list_requests(task=...)` y `get_request(id)`: encuentra la petición que trae los datos, su
   método, parámetros y el formato de la respuesta. Ignora analítica y publicidad.
4. Confirma con `fetch_get` variando parámetros (paginación, límite, idioma…).
   Como pista de qué endpoints buscar puedes mirar si OpenTabs (licencia MIT) tiene un plugin
   de esa web (`plugins/<web>` en github.com/opentabs-dev/opentabs), pero verifícalo siempre
   con el explorador: el módulo se basa en lo que tú compruebas.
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
- Si una tool recibe un id de la web (work_id, user_id...), su docstring dice de qué tool sale
  ("obtén el id con `search_x`; no lo escribas de memoria"): el agente tiende a inventarlos.
- Respuestas filtradas: solo campos útiles, con nombres claros. Si un campo admite matices que
  el agente puede confundir (gratis frente a dominio público, préstamo frente a lectura libre),
  devuelve también una etiqueta legible.
- Búsquedas de texto: exige todas las palabras salvo que la API ya lo haga, y comprueba que las
  combinaciones de filtros no dejan la respuesta vacía sin motivo.
- `WRITE_TOOLS` con todas las escrituras, `MIN_INTERVAL_S` (≥ 1 s salvo motivo),
  `SMOKE_TESTS` con argumentos de ejemplo estables y **solo de lectura**.
- Errores con `RuntimeError("<funcion>: <motivo>")`; sesión caducada con
  `SESSION_EXPIRED:` (401/403 o redirección al login).
- **Prohibido** copiar cookies, tokens, IDs de sesión o datos personales de las capturas.

## Fase 5: verificación

1. `close_site`.
2. `python -m mcp_maker.lint <site>`: sin errores (código prohibido, escrituras no declaradas).
   Revisa los avisos (otros dominios, cookies, cadenas con pinta de secreto).
3. `python -m mcp_maker.call <site> <función> ...` para cada lectura, con varios valores,
   incluidos casos límite (búsqueda sin resultados, id inexistente).
4. `python -m mcp_maker.doctor <site>` hasta que todo salga `OK`. Si sale `SESION`, pide al
   usuario que inicie sesión; si sale `ANTIBOT`, para (regla 7).
5. Las escrituras no se ejecutan con `call`: indica al usuario cómo probarlas como tools MCP.
   Por defecto el servidor le pide confirmación en cada escritura (permiso `ask`). Si quiere
   que alguna se ejecute sin preguntar, que lo haga él en su consola:
   `python -m mcp_maker.tools permission <site> <tool> auto`. Tú nunca cambias permisos ni
   editas `config.toml`.
6. Corrige y repite. **Puerta dura:** una tool que no pasa la verificación no se entrega como si
   funcionara: o se arregla, o se quita del módulo, o se le dice al usuario con claridad que
   está rota y por qué. Si algo no se puede resolver, explícalo en vez de inventar.

## Fase 6: informe al usuario

- Tabla final de tools (lectura/escritura) y qué devuelve cada una.
- Supuestos, limitaciones y lo que quedó fuera.
- Cómo usarlas: el servidor `mcp-maker` ya está en `.mcp.json`; en otra carpeta o en Claude
  Desktop, ver el README. Hay que reiniciar Claude Code para que cargue las tools nuevas.
- Sugerencias de tools adicionales que el usuario puede pedir con `/add-tool`.
- Cómo adaptar la web a su gusto: `python -m mcp_maker.tools list <site>` (estado y permisos),
  `disable <site> <tool>` para las que no vaya a usar y `settings <site>` si el módulo tiene
  `SETTINGS`.

## Fase 7: lo aprendido

Antes de terminar, pregúntate qué has aprendido de esta web que no esté en
[PATRONES.md](PATRONES.md) (un patrón de autenticación, un error engañoso, una forma de
paginar, una ruta con antibot) y añádelo allí en el mismo commit que el módulo. Díselo al
usuario aunque sea "nada nuevo". Solo patrones generales: nunca datos de su cuenta. Si lo que
has encontrado es un fallo o una carencia de MCP-MAKER, va a `docs/ROADMAP.md`.

## Reparación (`/fix-site`)

`python -m mcp_maker.doctor <site>` → para cada función `ROTA` o `VACIO`, vuelve a la fase 3
solo para esa tool (la web cambió), actualiza la función y verifica de nuevo. `SESION` no es un
fallo del módulo: pide al usuario que inicie sesión.

## Plan B: grabación manual

Si el explorador no puede reproducir una tarea (flujos raros, extensiones, 2FA en medio), pide
al usuario que la grabe con `python -m mcp_maker.recorder <site> <url>` y usa esas capturas en
la fase 3. El formato es el mismo.
