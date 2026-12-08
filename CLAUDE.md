# MCP-MAKER

Herramienta **local** que convierte webs en APIs para agentes vía MCP, sin servicios de terceros.
Es una alternativa casera a Bowmark AI: **Claude Code investiga la web por sí mismo**, propone
qué tools crear, genera un módulo Python por web y un único
servidor MCP local expone esas funciones como tools. **API primero:** si la web tiene API
oficial, pública y gratuita, el módulo usa la API; si no, Claude Code la investiga con un
navegador (el explorador). El usuario solo revisa la propuesta, pide
cambios o tools nuevas, inicia sesión y aprueba las escrituras. Las sesiones (cookies) viven
solo en el PC del usuario.

## Estado actual

Núcleo, robustez y generación autónoma (explorador, `call`, comandos `/new-site`, `/add-tool`,
`/fix-site`) implementados y con tests. Primera web real generada con `/new-site`:
`sites/openlibrary.py` (API oficial, 14 lecturas, doctor OK), usada desde Claude Code en el PC
del usuario: **1.0 cerrada** (2026-12-08). Adaptación al usuario (ideas de OpenTabs,
[docs/IDEAS_OPENTABS.md](docs/IDEAS_OPENTABS.md)): `config.toml` con webs y tools activas,
permisos `off`/`ask`/`auto`, ajustes por web y auditoría; errores con categoría (`ANTIBOT`…),
análisis estático de módulos (`lint`) y base de conocimiento (`docs/PATRONES.md`). Fase 4
implementada: servidor por HTTP con token para una VM local ([docs/VM.md](docs/VM.md)) y puente
stdio → HTTP para Claude Desktop; falta probarla en el PC del usuario. Fase 5 hecha:
`mcp_maker.export` genera servidores MCP independientes de una web (falta solo el `.mcpb`
opcional). Segunda web: `sites/letterboxd.py` (navegador, 11 tools: 8 lecturas + 3 escrituras),
detrás de Cloudflare: usa el modo sigiloso opcional (`MCP_STEALTH=1`) y retos resueltos a mano
por el usuario (regla 7).
Detalle en [docs/ROADMAP.md](docs/ROADMAP.md).

## Cómo funciona (resumen)

0. **API primero**: si la web tiene API oficial, pública y gratuita, el módulo se construye sobre
   ella con `BROWSER = False` (sin Chromium ni perfil; plantilla `sites/_template_api.py`). Las
   claves de API las escribe el usuario en `.env`. Solo para webs sin API (o lo que la API no
   cubra) se usa el explorador.
1. **Explorador** (`mcp_maker/explorer.py`, servidor MCP `mcp-maker-explorer` en `.mcp.json`):
   Claude Code abre la web con el perfil persistente (`profiles/<site>/`), navega, hace clic,
   lee la página y estudia las peticiones de red. El tráfico se guarda saneado en
   `captures/<site>/explore-*.jsonl`. Las escrituras están bloqueadas hasta `allow_mutations`.
2. **Generador** (Claude Code, siguiendo [docs/GENERADOR.md](docs/GENERADOR.md) o los comandos
   `/new-site`, `/add-tool`, `/fix-site`): reconoce la web, **propone un catálogo de tools al
   usuario**, investiga las aprobadas y escribe `sites/<site>.py` según
   [docs/CONTRATO_SITES.md](docs/CONTRATO_SITES.md).
3. **Runtime** (`mcp_maker/runtime.py` + `mcp_maker/server.py`): un solo servidor MCP (stdio) que
   carga todos los `sites/*.py` y expone cada función pública como tool `<site>__<function>`,
   ejecutándola con el perfil local de esa web.
4. **Verificación**: `mcp_maker/call.py` ejecuta una función de lectura y `mcp_maker/doctor.py`
   los `SMOKE_TESTS` de cada web para detectar funciones rotas por cambios en la web.
5. **Política del usuario** (`mcp_maker/config.py` + `python -m mcp_maker.tools`): `config.toml`
   (ignorado por git) decide qué webs y tools se cargan, qué permiso tiene cada una (`auto`,
   `ask` con confirmación por *elicitation*, `off`), los ajustes de cada web (`ctx.settings`) y
   anota cada llamada en `logs/audit.jsonl`. Por defecto, las escrituras piden confirmación.
6. **Login** (`mcp_maker/login.py`): el usuario inicia sesión a mano en el perfil; el modelo
   nunca maneja credenciales. **Grabador** (`mcp_maker/recorder.py`): grabación manual, plan B.
7. **Exportador** (`mcp_maker/export.py`, Fase 5): convierte `sites/<site>.py` en un servidor MCP
   independiente en `exports/<site>/` (`mcp_runtime.py` + `site_module.py` + `server.py`,
   `login.py`, README, dependencias), con tools sin prefijo, perfil en `profile/` o
   `MCP_PROFILE_DIR` y un `config.toml` propio opcional. Copia el núcleo `mcp_maker/runtime.py`
   tal cual: por eso `runtime.py` debe ser autocontenido (no importa nada más de `mcp_maker`),
   y un módulo de `sites/` solo puede importar `from mcp_maker import runtime` (el exportador la
   cambia por su copia) y nada más de `mcp_maker` ni de `sites` (lo rechaza).

Detalle y decisiones de diseño: [docs/ARQUITECTURA.md](docs/ARQUITECTURA.md).

## Estructura

```
mcp-maker/
├── CLAUDE.md               ← este archivo
├── README.md
├── pyproject.toml
├── .mcp.json               ← servidores MCP del proyecto: explorador y servidor principal
├── .claude/
│   ├── settings.json       ← bloquea la lectura de profiles/ y .env
│   └── commands/           ← /new-site, /add-tool, /fix-site
├── docs/
│   ├── ARQUITECTURA.md
│   ├── CONTRATO_SITES.md   ← formato de módulos de web y de capturas
│   ├── GENERADOR.md        ← procedimiento: explorar → proponer → generar → verificar
│   ├── IDEAS_OPENTABS.md   ← qué se adapta de OpenTabs y qué no
│   ├── PATRONES.md         ← lo aprendido de cada web (autenticación, errores, antibot)
│   ├── VM.md               ← Fase 4: servidor en una VM local, token y clientes
│   └── ROADMAP.md
├── mcp_maker/
│   ├── paths.py            ← rutas (profiles/, captures/) y validación del id de web
│   ├── console.py          ← lectura de consola async (grabador y login)
│   ├── explorer.py         ← servidor MCP de exploración para Claude Code
│   ├── recorder.py         ← grabación manual (plan B) y saneado de capturas
│   ├── login.py            ← login manual en profiles/<site>/
│   ├── runtime.py          ← núcleo autocontenido: validación, tools, navegador, rate limit
│   ├── server.py           ← carga sites/ y arranca el servidor MCP (stdio o HTTP con token)
│   ├── bridge.py           ← puente stdio → HTTP (Claude Desktop contra la VM)
│   ├── config.py           ← config.toml: webs/tools activas, permisos, ajustes, auditoría
│   ├── tools.py            ← CLI para editar config.toml (list, enable, permission, ...)
│   ├── lint.py             ← análisis estático de sites/ (código prohibido, escrituras ocultas)
│   ├── call.py             ← ejecuta una función de lectura para verificarla
│   ├── doctor.py           ← ejecuta los SMOKE_TESTS
│   └── export.py           ← exporta una web como servidor MCP independiente (exports/<site>/)
├── sites/                  ← un módulo por web; _template.py (navegador) y _template_api.py (API)
├── .env.example            ← modelo de .env para claves de API (.env nunca se sube ni se lee)
├── config.example.toml     ← modelo de config.toml (config.toml: local, ignorado por git)
├── tests/
├── captures/               ← (ignorado por git) tráfico grabado
├── logs/                   ← (ignorado por git) audit.jsonl con las llamadas a tools
├── profiles/               ← (ignorado por git) perfiles de Chromium con las sesiones
└── exports/                ← (ignorado por git) servidores MCP independientes generados
```

## Stack

- Python ≥ 3.11, Playwright (Chromium, API async), SDK oficial de MCP (`FastMCP`), pytest.
- `mcp` fijado a `<2`: en `mcp` 2.x `FastMCP` pasó a llamarse `MCPServer` y cambió la API.
  Migrar es una tarea aparte (afecta a `runtime.py` y a los exports).
- El usuario trabaja principalmente en **Windows**: las rutas y comandos de la documentación
  de usuario deben funcionar allí.

## Comandos

```bash
pip install -e ".[dev]" && playwright install chromium
python -m mcp_maker.login <site> [url]      # el usuario inicia sesión o resuelve el reto antibot a mano
python -m mcp_maker.explorer                # servidor MCP de exploración (lo arranca Claude Code)
python -m mcp_maker.server                  # servidor MCP principal (stdio)
python -m mcp_maker.server --http [--host H] [--port 8765]  # HTTP en /mcp; exige MCP_MAKER_TOKEN
python -m mcp_maker.server --new-token      # genera un token para MCP_MAKER_TOKEN (.env)
python -m mcp_maker.bridge <url>            # puente stdio → HTTP (token de MCP_MAKER_TOKEN)
python -m mcp_maker.call <site> <fn> k=v    # ejecuta una función de lectura del módulo
python -m mcp_maker.recorder <site> <url>   # grabación manual (plan B)
python -m mcp_maker.doctor [site]           # smoke tests (salida 0 ok, 2 solo sesión/antibot, 1 rota)
python -m mcp_maker.lint [site]             # análisis estático de los módulos (salida 1 si hay errores)
python -m mcp_maker.tools list|enable|disable|permission|review|settings|log   # config.toml
python -m mcp_maker.export <site> [--out DIR] [--force]   # servidor MCP independiente de una web
pytest                                      # los tests e2e se omiten si no hay Chromium
```

Comandos de Claude Code: `/new-site <url> [notas]`, `/add-tool <site> <qué>`, `/fix-site <site>`.
Claude Code debe arrancarse desde la consola con el entorno virtual activado, para que el
`python` de `.mcp.json` sea el del proyecto.

`config.toml` lo edita el usuario con `python -m mcp_maker.tools`. Conceder `auto` a una
escritura y aprobar un módulo (`review`) exigen consola interactiva; además
`.claude/settings.json` bloquea al agente esos comandos y la edición de `config.toml`.

Claves de API: en `.env` (copiado de `.env.example`), que cargan el servidor, `call` y el
doctor. Claude Code nunca lee `.env` ni pide claves en el chat.

Variables de entorno: `MCP_MAKER_TOKEN` (token del modo HTTP y del puente, en `.env`; nunca en
el chat ni en git), `MCP_CHROMIUM_PATH` (ejecutable de Chromium concreto; en el contenedor
de Claude Code en la nube: `/opt/pw-browsers/chromium`), `MCP_MAKER_HOME` (otra carpeta raíz
para `profiles/` y `captures/`), `MCP_STEALTH` (`1` activa el modo sigiloso; desactivado por
defecto; debe ser igual para `login` y para el servidor) y `MCP_BROWSER_CHANNEL` (`chrome` o
`msedge`: usa el navegador instalado).

## Reglas (no negociables)

1. **El repositorio es público.** Nunca commitear `profiles/`, `captures/`, `.env`, archivos
   `.har`, cookies, tokens ni datos personales. Revisa `git status` antes de cada commit.
2. Los módulos de `sites/` **no contienen secretos**: ni tokens, ni cookies, ni IDs de sesión
   copiados de las capturas. La autenticación sale siempre del perfil del navegador en ejecución.
3. **No leer `profiles/`** (contiene la base de cookies del navegador). Está bloqueado en
   `.claude/settings.json`; tampoco sortearlo con Bash.
4. **Solo funciones fijas y revisadas.** El runtime nunca ejecuta código que el agente escriba
   en tiempo de ejecución (nada de `eval`/`exec` ni de "scripts" enviados por el agente).
5. Toda función que modifica datos en la web va en `WRITE_TOOLS` y se expone con
   `destructiveHint=True`; las de lectura, con `readOnlyHint=True`.
6. Rate limiting por web obligatorio (`MIN_INTERVAL_S`). El runtime lo aplica a cada
   `ctx.request.*`, también dentro de una misma llamada; quien navegue con páginas debe espaciar
   las acciones a mano.
7. **Antibot: solo verificación humana.** Los captchas y retos antibot los resuelve **el usuario
   a mano** (ventana visible o `mcp_maker.login`); el modelo nunca los resuelve ni usa servicios
   de resolución, y el código no los resuelve de forma automática. Está permitido el modo
   sigiloso opcional (`MCP_STEALTH=1`: sin marcas de automatización y con el user-agent de
   Chrome normal) y pedir desde la propia página (`runtime.browser_fetch`), siempre a ritmo
   humano (regla 6) y para uso personal. Sigue prohibido saltarse logins, muros de pago y
   otros controles de acceso. Si una web exige más que eso, se documenta como no compatible.
8. Fuera de alcance: banca, pagos y webs que manejen dinero.
9. Las capturas nunca guardan las cabeceras `Cookie`, `Set-Cookie` ni `Authorization`.
10. **Al explorar:** nunca escribir credenciales (el usuario usa `mcp_maker.login`) ni llamar a
    `allow_mutations` sin el permiso explícito del usuario para esa acción. Proponer el
    catálogo de tools y esperar su revisión antes de generar código.
11. **Los permisos son del usuario.** Claude Code nunca edita `config.toml` ni se concede
    permisos (`mcp_maker.tools permission ... auto`, `review`); como mucho le dice al usuario qué
    comando escribir. El runtime nunca ejecuta una tool `ask` sin la confirmación de una persona.

## Convenciones

- Nombres de funciones y tools: `snake_case` ASCII en inglés. Los nombres de tool MCP deben
  cumplir `^[a-zA-Z0-9_-]{1,64}$` (sin ñ ni tildes). Nombre expuesto: `<site>__<function>` en el
  servidor principal; solo `<function>` en los servidores exportados.
- Docstrings, comentarios y documentación: en español. El docstring es lo que lee el agente
  para decidir cuándo usar la tool: di qué hace y qué devuelve.
- Devolver respuestas **filtradas** (solo los campos útiles), nunca el JSON o HTML en bruto.
- Type hints en todos los parámetros: FastMCP genera el esquema de la tool a partir de ellos.

## Trampas técnicas conocidas

- **stdio:** el servidor MCP nunca escribe en stdout (rompe JSON-RPC). Todo log va a stderr.
- **HTTP:** FastMCP activa la protección DNS rebinding solo si se crea con host local, y solo
  admite `Host` locales; con `--host <ip>` `server.http_app` la desactiva (el token la
  sustituye). El token se comprueba en un middleware ASGI propio (`BearerTokenMiddleware`).
- Un perfil persistente de Chromium **solo lo puede abrir un proceso a la vez**: explorador,
  grabador, login, `call`, doctor y servidor no pueden usar el mismo `profiles/<site>`
  simultáneamente (`close_site` del explorador antes de `call`, `doctor` o `login`).
  Chromium solo lo impide en Linux (en Windows abre el perfil dos veces y puede corromper las
  cookies), así que `runtime.launch_context` lo garantiza con un bloqueo del sistema operativo
  en `profiles/<site>.lock`. Abrir perfiles siempre a través de `launch_context`.
- Usar `context.request` (comparte cookies con el contexto del navegador) en lugar de `httpx`.
- Errores HTTP en los módulos: `runtime.check_http` (categorías y detección de antibot). Las
  marcas de reto (`CHALLENGE_*_HINTS`) viven en `runtime.py` y las comparte el explorador.
- Los errores de Playwright incluyen un "Call log" con las cabeceras de la petición (posibles
  cookies): mostrar siempre `runtime.error_message(e)`, nunca `str(e)` en bruto.
- Algunas webs detectan el modo headless: cada módulo puede declarar `HEADLESS = False`.
- **Cloudflare:** `ctx.request` suele recibir 403 "Just a moment..." aunque el navegador cargue
  la página; el reto puede aparecer en unas rutas sí y en otras no, y endurecerse tras muchas
  pruebas. En esta rama: `fetch_get` (por defecto `via_browser=True`) y `runtime.browser_fetch`
  hacen el GET desde la página; si aun así sale el reto, lo resuelve el usuario. La cookie
  `cf_clearance` va ligada al user-agent: por eso el modo sigiloso usa el mismo user-agent con
  ventana y sin ella.
- Al registrar funciones dinámicamente en FastMCP, el parámetro `ctx` no debe aparecer en el
  esquema de la tool. Para pedir confirmaciones, el envoltorio añade un parámetro oculto
  `mcp_request_ctx` anotado con `Context` (FastMCP lo inyecta y lo quita del esquema; no puede
  empezar por `_`, FastMCP lo rechaza).
- Elicitation: el runtime comprueba `session.client_params.capabilities.elicitation`; sin ella,
  una tool `ask` se rechaza (nunca se ejecuta sin confirmar).
- Explorador: las referencias `eN` salen de `locator.aria_snapshot(mode="ai")` y se usan con el
  selector `aria-ref=eN`; cambian al navegar. Para esperar tras una acción no sirve
  `wait_for_load_state("networkidle")` (se alcanza una vez por página): se cuentan las
  peticiones en curso.

## Mantenimiento de este contexto

Cuando algo cambie (comandos, estructura, decisiones), actualiza este archivo y
`docs/ROADMAP.md` en el mismo commit.
