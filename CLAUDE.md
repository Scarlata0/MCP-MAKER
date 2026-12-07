# MCP-MAKER

Herramienta **local** que convierte webs en APIs para agentes vía MCP, sin servicios de terceros.
Es una alternativa casera a Bowmark AI: el usuario graba tareas en un navegador, Claude Code genera
un módulo Python por web y un único servidor MCP local expone esas funciones como tools.
Las sesiones (cookies) viven solo en el PC del usuario.

## Estado actual

Fase 1 casi completa: grabador, login, runtime y servidor implementados y con tests (incluida
una prueba de extremo a extremo con Chromium). Falta el primer módulo real de `sites/`, que
requiere que el usuario grabe tareas en su PC, y probarlo registrado en Claude Code.
La Fase 2 está completa (incluido `doctor.py`).
Detalle en [docs/ROADMAP.md](docs/ROADMAP.md).

## Cómo funciona (resumen)

1. **Grabador** (`mcp_maker/recorder.py`): abre Chromium con un perfil persistente
   (`profiles/<site>/`), el usuario etiqueta cada tarea y la realiza. Se guarda el tráfico
   relevante en `captures/<site>/*.jsonl`.
2. **Generador** (Claude Code, siguiendo [docs/GENERADOR.md](docs/GENERADOR.md)): lee las
   capturas y escribe `sites/<site>.py` según [docs/CONTRATO_SITES.md](docs/CONTRATO_SITES.md).
3. **Runtime** (`mcp_maker/runtime.py` + `mcp_maker/server.py`): un solo servidor MCP (stdio) que carga todos los
   `sites/*.py` y expone cada función pública como tool `<site>__<function>`, ejecutándola con
   el perfil local de esa web.
4. **Doctor** (`mcp_maker/doctor.py`): ejecuta los `SMOKE_TESTS` de cada web para detectar
   funciones rotas por cambios en la web.
5. **Exportador** (`mcp_maker/export.py`, Fase 4): convierte `sites/<site>.py` en un servidor MCP
   independiente en `exports/<site>/`, copiando el núcleo `mcp_maker/runtime.py`. Por eso
   `runtime.py` debe ser autocontenido (no importa nada más de `mcp_maker`).

Detalle y decisiones de diseño: [docs/ARQUITECTURA.md](docs/ARQUITECTURA.md).

## Estructura

```
mcp-maker/
├── CLAUDE.md               ← este archivo
├── README.md
├── pyproject.toml
├── .claude/settings.json   ← bloquea la lectura de profiles/ y .env
├── docs/
│   ├── ARQUITECTURA.md
│   ├── CONTRATO_SITES.md   ← formato de módulos de web y de capturas
│   ├── GENERADOR.md        ← procedimiento para crear un módulo desde capturas
│   └── ROADMAP.md
├── mcp_maker/
│   ├── paths.py            ← rutas (profiles/, captures/) y validación del id de web
│   ├── console.py          ← lectura de consola async (grabador y login)
│   ├── recorder.py         ← grabador de tareas → captures/<site>/*.jsonl
│   ├── login.py            ← login manual en profiles/<site>/
│   ├── runtime.py          ← núcleo autocontenido: validación, tools, navegador, rate limit
│   ├── server.py           ← carga sites/ y arranca el servidor MCP (stdio)
│   └── doctor.py           ← ejecuta los SMOKE_TESTS (export.py: Fase 4, por implementar)
├── sites/                  ← un módulo por web; _template.py es la referencia
├── tests/
├── captures/               ← (ignorado por git) tráfico grabado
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
python -m mcp_maker.recorder <site> <url>   # grabar tareas (navegador visible)
python -m mcp_maker.login <site> [url]      # iniciar sesión a mano en el perfil de la web
python -m mcp_maker.server                  # servidor MCP (stdio)
python -m mcp_maker.doctor [site]           # smoke tests (salida 0 ok, 2 solo sesión caducada, 1 rota)
pytest                                      # los tests e2e se omiten si no hay Chromium
```

Previsto: `python -m mcp_maker.export <site>` (Fase 4).

Variables de entorno: `MCP_CHROMIUM_PATH` (ejecutable de Chromium concreto; en el contenedor
de Claude Code en la nube: `/opt/pw-browsers/chromium`) y `MCP_MAKER_HOME` (otra carpeta raíz
para `profiles/` y `captures/`).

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
6. Rate limiting por web obligatorio (`MIN_INTERVAL_S`).
7. **No eludir captchas, antibot ni controles de acceso.** Si una web los muestra, se documenta
   como no compatible.
8. Fuera de alcance: banca, pagos y webs que manejen dinero.
9. Las capturas nunca guardan las cabeceras `Cookie`, `Set-Cookie` ni `Authorization`.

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
- Un perfil persistente de Chromium **solo lo puede abrir un proceso a la vez**: grabador,
  login y servidor no pueden usar el mismo `profiles/<site>` simultáneamente.
  Chromium solo lo impide en Linux (en Windows abre el perfil dos veces y puede corromper las
  cookies), así que `runtime.launch_context` lo garantiza con un bloqueo del sistema operativo
  en `profiles/<site>.lock`. Abrir perfiles siempre a través de `launch_context`.
- Usar `context.request` (comparte cookies con el contexto del navegador) en lugar de `httpx`.
- Los errores de Playwright incluyen un "Call log" con las cabeceras de la petición (posibles
  cookies): mostrar siempre `runtime.error_message(e)`, nunca `str(e)` en bruto.
- Algunas webs detectan el modo headless: cada módulo puede declarar `HEADLESS = False`.
- Al registrar funciones dinámicamente en FastMCP, el parámetro `ctx` no debe aparecer en el
  esquema de la tool.

## Mantenimiento de este contexto

Cuando algo cambie (comandos, estructura, decisiones), actualiza este archivo y
`docs/ROADMAP.md` en el mismo commit.
