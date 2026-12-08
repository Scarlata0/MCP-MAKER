# Contrato de los módulos de web

Cada web es un archivo `sites/<site>.py`. Los archivos que empiezan por `_` no se cargan.
Referencias ejecutables: [`sites/_template.py`](../sites/_template.py) (web con navegador) y
[`sites/_template_api.py`](../sites/_template_api.py) (web con API pública, sin navegador).

## Constantes del módulo

| Nombre | Tipo | Obligatoria | Descripción |
|---|---|---|---|
| `SITE` | `str` | sí | Id ASCII en minúsculas (`letterboxd`). Prefijo de las tools y nombre de `profiles/<SITE>` |
| `BASE_URL` | `str` | sí | URL raíz de la web |
| `LOGIN_URL` | `str \| None` | sí | Página donde el usuario inicia sesión a mano; `None` si no hace falta sesión |
| `WRITE_TOOLS` | `set[str]` | sí | Funciones que modifican datos (puede ser vacío) |
| `MIN_INTERVAL_S` | `float` | sí | Pausa mínima entre peticiones a esta web (≥ 0.5 recomendado). El runtime la aplica entre llamadas a tools **y entre cada `ctx.request.*`** dentro de una llamada; la navegación con páginas no pasa por el limitador |
| `HEADLESS` | `bool` | no (def. `True`) | `False` si la web bloquea el modo headless |
| `BROWSER` | `bool` | no (def. `True`) | `False` para módulos que solo usan una API: sin Chromium ni perfil; exige `LOGIN_URL = None` |
| `SMOKE_TESTS` | `dict[str, dict]` | sí | Función de lectura → kwargs de ejemplo para `doctor` |
| `READ_POST_TOOLS` | `set[str]` | no | Lecturas que la web hace por POST (GraphQL, buscadores). Sin estar aquí ni en `WRITE_TOOLS`, `lint` rechaza una función que envía POST/PUT/PATCH/DELETE |
| `SETTINGS` | `dict[str, str \| int \| float \| bool]` | no | Preferencias del usuario con su valor por defecto (`{"language": "en"}`). El usuario las cambia con `python -m mcp_maker.tools settings <site> clave=valor` (en `config.toml`) y las funciones las leen en `ctx.settings["language"]`. Claves en `snake_case`; nunca secretos (las claves de API van en `.env`) |

## Funciones públicas (= tools)

- `async def nombre(ctx: BrowserContext, ...) -> dict | list[dict] | str`. Con `BROWSER = False`,
  `ctx` solo tiene `ctx.request` (cliente HTTP de Playwright); el resto del código es igual.
- `ctx` es siempre el primer parámetro; el runtime lo inyecta y no aparece en el esquema.
  `ctx.settings` tiene los ajustes efectivos de la web (`SETTINGS` + `config.toml`).
- El nombre de parámetro `mcp_request_ctx` está reservado (el runtime lo usa para pedir
  confirmaciones al usuario).
- Nombre en `snake_case` ASCII inglés; `SITE + "__" + nombre` ≤ 64 caracteres.
- Todos los demás parámetros con type hints y, si procede, valor por defecto.
- Docstring en español, en una o dos frases: qué hace y qué devuelve. Si modifica datos, decirlo.
- Peticiones con `ctx.request.get/post(...)`. Para webs sin JSON, `page = await ctx.new_page()` y
  selectores de Playwright, cerrando la página al terminar.
- Devolver **solo los campos útiles**, con nombres claros. Nunca el cuerpo en bruto.
- Las escrituras (`WRITE_TOOLS`) piden confirmación al usuario por defecto (permiso `ask`, ver
  [ARQUITECTURA.md](ARQUITECTURA.md#política-de-tools-configtoml)): el docstring y los nombres
  de los parámetros deben bastar para que el usuario entienda qué va a aprobar.
- Errores con categoría: el mensaje puede empezar por `SESSION_EXPIRED:`, `ANTIBOT:`,
  `RATE_LIMITED:`, `NOT_FOUND:` o `INVALID_INPUT:`. El runtime añade una pista para el agente
  (iniciar sesión, no reintentar, esperar…), la auditoría la registra y el doctor distingue
  `SESION` y `ANTIBOT` de `ROTA`. Lo más cómodo es `runtime.check_http(fn, r.status,
  headers=r.headers, body=texto, session=...)`, que detecta además los retos antibot (solo los
  detecta: regla 7). Con `BROWSER = False`, `session=False` (un 401/403 es una clave rechazada).
- Errores: `raise RuntimeError("<funcion>: <motivo>")`, con el código HTTP si aplica. Si la
  respuesta indica sesión caducada (redirección a login, 401/403), el mensaje debe empezar por
  `SESSION_EXPIRED:`.
- **Antibot (regla 7: solo verificación humana):** si `ctx.request` recibe el reto (Cloudflare 403 "Just a
  moment..."), usa `await runtime.browser_fetch(ctx, url, BASE_URL)`, que hace el GET desde la
  propia página con la huella del navegador. Tras `page.goto(...)`, llama a
  `await runtime.pass_challenge(page)`: con `HEADLESS = False` espera a que el usuario resuelva el
  reto; si no, lanza `ANTIBOT:` (`CHALLENGE_REQUIRED:` cuenta igual) y el runtime le indica
  que lo resuelva a mano con `python -m mcp_maker.login <site>`. Para respuestas de
  `ctx.request`, usa `runtime.check_http(...)`, que lanza `ANTIBOT:` si detecta el reto. Importa
  con `from mcp_maker import runtime`.
- Las funciones auxiliares empiezan por `_` (no se exponen).
- Solo se importan la biblioteca estándar, `playwright`, `mcp` y, en su propia línea,
  `from mcp_maker import runtime` (el exportador la cambia por su copia, `import mcp_runtime as
  runtime`). Nada más de `mcp_maker` ni otros módulos de `sites/`: el exportador
  (`python -m mcp_maker.export`) copia el módulo solo y rechaza los que no son autocontenidos.

## Análisis estático (`python -m mcp_maker.lint`)

El servidor, `call`, el doctor y `tools review` analizan el módulo sin ejecutarlo. Es un
**error** (el módulo no se carga): `eval`, `exec`, `compile`, `__import__`, `importlib`,
`subprocess`, `os.system`/`popen`, `pickle`, `marshal`, `ctypes`, y una función que envía
POST/PUT/PATCH/DELETE (también a través de un auxiliar) sin estar en `WRITE_TOOLS` ni en
`READ_POST_TOOLS`. Son **avisos**: URLs literales de otros dominios, `ctx.cookies()` fuera de
un auxiliar `_csrf*` y cadenas con pinta de token.

## Autenticación y CSRF

- **Claves de API:** el usuario las escribe en `.env` (en `.gitignore`; ver `.env.example`) y el
  módulo las lee con `os.environ.get("<WEB>_API_KEY")` **en cada llamada**, con un error claro
  si faltan. El servidor, `call` y el doctor cargan `.env` al arrancar. Nunca en el código.

- Nunca hardcodear tokens, cookies ni IDs de sesión copiados de las capturas.
- Si la web exige token CSRF, obtenerlo en tiempo de ejecución con un auxiliar (`_csrf_token`):
  de una cookie (`await ctx.cookies(BASE_URL)`) o de una página (`<meta>` o campo oculto).

## Formato de captura

`captures/<site>/<timestamp>.jsonl`, una línea JSON por respuesta:

| Campo | Descripción |
|---|---|
| `ts` | Marca de tiempo (epoch, segundos) |
| `task` | Etiqueta de la tarea activa cuando ocurrió (`unlabeled` si ninguna) |
| `method` | Método HTTP |
| `url` | URL completa con query |
| `req_headers` | Cabeceras de la petición **sin** `cookie` ni `authorization` |
| `post_data` | Cuerpo de la petición (o `null`) |
| `status` | Código HTTP de la respuesta |
| `content_type` | `content-type` de la respuesta |
| `body` | Cuerpo de la respuesta truncado a 20 000 caracteres si es JSON/HTML, si no `null` |
| `resource_type` | `xhr`, `fetch` o `document` |
