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
| `MIN_INTERVAL_S` | `float` | sí | Pausa mínima entre peticiones a esta web (≥ 0.5 recomendado) |
| `HEADLESS` | `bool` | no (def. `True`) | `False` si la web bloquea el modo headless |
| `BROWSER` | `bool` | no (def. `True`) | `False` para módulos que solo usan una API: sin Chromium ni perfil; exige `LOGIN_URL = None` |
| `SMOKE_TESTS` | `dict[str, dict]` | sí | Función de lectura → kwargs de ejemplo para `doctor` |

## Funciones públicas (= tools)

- `async def nombre(ctx: BrowserContext, ...) -> dict | list[dict] | str`. Con `BROWSER = False`,
  `ctx` solo tiene `ctx.request` (cliente HTTP de Playwright); el resto del código es igual.
- `ctx` es siempre el primer parámetro; el runtime lo inyecta y no aparece en el esquema.
- Nombre en `snake_case` ASCII inglés; `SITE + "__" + nombre` ≤ 64 caracteres.
- Todos los demás parámetros con type hints y, si procede, valor por defecto.
- Docstring en español, en una o dos frases: qué hace y qué devuelve. Si modifica datos, decirlo.
- Peticiones con `ctx.request.get/post(...)`. Para webs sin JSON, `page = await ctx.new_page()` y
  selectores de Playwright, cerrando la página al terminar.
- Devolver **solo los campos útiles**, con nombres claros. Nunca el cuerpo en bruto.
- Errores: `raise RuntimeError("<funcion>: <motivo>")`, con el código HTTP si aplica. Si la
  respuesta indica sesión caducada (redirección a login, 401/403), el mensaje debe empezar por
  `SESSION_EXPIRED:`.
- **Antibot (rama `antibot-humano`):** si `ctx.request` recibe el reto (Cloudflare 403 "Just a
  moment..."), usa `await runtime.browser_fetch(ctx, url, BASE_URL)`, que hace el GET desde la
  propia página con la huella del navegador. Tras `page.goto(...)`, llama a
  `await runtime.pass_challenge(page)`: con `HEADLESS = False` espera a que el usuario resuelva el
  reto; si no, lanza `CHALLENGE_REQUIRED:` y el runtime le indica que lo resuelva con
  `python -m mcp_maker.login <site> <url>`. Para respuestas de `ctx.request`, comprueba
  `runtime.is_challenge_response(status, headers, body)` y lanza
  `RuntimeError("CHALLENGE_REQUIRED: ...")`. Importa con `from mcp_maker import runtime`.
- Las funciones auxiliares empiezan por `_` (no se exponen).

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
