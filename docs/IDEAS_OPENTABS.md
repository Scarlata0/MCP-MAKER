# Ideas de OpenTabs para MCP-MAKER (propuesta)

> Estado: **propuesta pendiente de revisión**. No hay código implementado. Si el usuario la
> aprueba (entera o por partes), se pasa a `docs/ROADMAP.md` y, si cambia decisiones de diseño,
> a `CLAUDE.md` y `docs/ARQUITECTURA.md` en el mismo commit.

Fuente: [opentabs-dev/opentabs](https://github.com/opentabs-dev/opentabs) (licencia MIT),
leído el 2026-12-08: `README.md`, `AGENTS.md`, la documentación de `docs/content/docs/`, el
servidor (`platform/mcp-server/src/`: `mcp-setup.ts`, `mcp-tool-dispatch.ts`, `state.ts`,
`reload.ts`, `audit-disk.ts`), plugins de ejemplo (`plugins/wikipedia`) y su skill de
generación (`.claude/skills/build-plugin/__SKILL__.md`).

**Idea de fondo:** depender lo menos posible de servicios externos y que la herramienta se adapte
al usuario: a sus webs, a sus sesiones y a las tools que de verdad usa.

## 1. Qué es OpenTabs (comprobado en el código)

| Aspecto | OpenTabs | MCP-MAKER hoy |
|---|---|---|
| Transporte | Streamable HTTP en `localhost:9515` con secreto Bearer; modo stdio opcional | stdio (HTTP con token previsto en la Fase 4) |
| Ejecución | Extensión MV3 en el **Chrome real** del usuario; cada plugin inyecta un adapter (IIFE) en la pestaña y llama a las APIs internas con `fetch` same-origin | Playwright con **perfiles aislados** por web (`profiles/<site>/`) y `context.request`; API oficial primero |
| Plugins | 122 carpetas en `plugins/`, ~2.000 tools en TypeScript, publicados en npm; descubrimiento npm + rutas locales | Un archivo `sites/<site>.py` por web, generado por Claude Code |
| Nombres | `<plugin>_<tool>` + parámetro `tabId` inyectado | `<site>__<función>` |
| Estado | Pestaña `closed` / `unavailable` / `ready` por plugin (`isReady()` del plugin) | `doctor`: `OK` / `SESION` / `VACIO` / `ROTA` / `INVALIDO` |
| Permisos | `off` / `ask` / `auto` por plugin y por tool en `~/.opentabs/config.json`; todo empieza en `off` | Solo anotaciones `readOnlyHint` / `destructiveHint` (las decide el cliente) |
| Revisión | `plugin_inspect` devuelve el código y un token; la IA lo revisa con una guía de seguridad y `plugin_mark_reviewed` lo activa; se reinicia al cambiar la versión | Regla 4 (solo funciones fijas y revisadas), sin mecanismo que la haga cumplir |
| Auditoría | `~/.opentabs/audit.log` (NDJSON, permisos 0600, rotación a 10 MB) con herramienta, éxito, duración y error; **sin argumentos** | Logs a stderr |
| Recarga | `POST /reload` + `notifications/tools/list_changed`, sin reiniciar el cliente | Reiniciar Claude Code tras cada `/new-site` |
| Configuración | `configSchema` por plugin (tipos `url`, `string`, …), valores en `settings` de `config.json`; los `url` permiten instancias propias | Solo `.env` para claves de API |
| Errores | `ToolError` con `code`, `category` (`auth`, `rate_limit`, `not_found`, `validation`, `timeout`, `internal`) y `retryable` | `RuntimeError` con texto; `SESSION_EXPIRED:` como prefijo |

Detalles relevantes que no salen en el README:

- **Las tools en `off` se siguen listando** (con el prefijo `[Disabled]` en la descripción) para
  que el agente pueda decir al usuario que las active. Es decir, **no ahorran tokens**.
- **`ask` no usa la elicitation de MCP:** abre un diálogo en el panel lateral de la extensión
  (`runAskFlow` → `sendConfirmationRequest`) y, si la extensión no está conectada, falla. La
  opción "permitir siempre" cambia la tool a `auto` en el archivo de configuración.
- `plugin_mark_reviewed` lo llama **el agente** ("con la confirmación del usuario en el chat").
  El control final queda en manos del modelo.
- `OPENTABS_DANGEROUSLY_SKIP_PERMISSIONS` convierte `ask` en `auto` (los `off` siguen apagados).
- **Telemetría anónima activada por defecto** y comprobación de actualizaciones en npm cada 30
  minutos. Las *browser tools* incluyen `browser_execute_script`, lectura de cookies y de
  almacenamiento sobre cualquier pestaña.
- Su skill de generación tiene una base de conocimiento muy útil: patrones de autenticación
  (cookies de sesión, CSRF en `<meta>`, cookie o variable global, Bearer en `localStorage`,
  SAPISIDHASH de Google, cabeceras de primera parte como `X-Allow-Asana-Client`), una regla de
  "cada tool funciona o se quita" y una **fase obligatoria de "escribir lo aprendido"** al
  terminar cada plugin.

## 2. Comprobaciones técnicas para nuestra pila

- **`mcp<2` (probado con 1.30.0):** `Context.elicit(message, schema)` y `elicit_url`;
  `ServerSession.send_tool_list_changed()`; `FastMCP.remove_tool()`. Es decir, la elicitation y
  la recarga en caliente son posibles sin migrar a `mcp` 2.x.
- **Claude Code:** según su documentación y su changelog, admite la elicitation (diálogo con
  campos de formulario) y, en sesión interactiva de terminal, vuelve a pedir la lista de tools al
  recibir `list_changed`, sin reconectar. Hay incidencias abiertas de que **Claude Desktop**
  rechaza la elicitation sin mostrarla o no la ofrece a servidores stdio locales. Conclusión:
  `ask` debe **fallar cerrado** (si el cliente no declara `elicitation`, no se ejecuta).
- **Coste en contexto:** el servidor actual con Open Library publica 14 tools en ~10.800
  caracteres (unos 2.700 tokens, ~190 por tool). Con 10 webs de 10 tools serían ~19.000 tokens
  en cada conversación. Claude Code ya difiere las tools MCP cuando son muchas (tool search),
  pero Claude Desktop y otros clientes no siempre lo hacen: apagar lo que no se usa sigue
  importando.
- **Chrome real por CDP:** desde Chrome 136 (2025), `--remote-debugging-port` se ignora si se
  usa el directorio de datos por defecto (medida de Google contra el robo de cookies). Conectar
  al perfil diario del usuario por CDP ya no es posible sin copiar su perfil a otra carpeta, y
  eso no aporta nada frente a nuestros perfiles aislados.

## 3. Evaluación de cada idea

Leyenda de prioridad: **P1** = antes o justo después de cerrar la 1.0; **P2** = después de la
1.0, antes o junto con la Fase 4; **P3** = cuando haga falta; **No** = descartada.

### 3.1 Archivo de configuración local y tools activas por usuario — **P1**

**Qué aporta.** El usuario decide qué webs y qué tools ve su agente. Las apagadas **no se
registran** (a diferencia de OpenTabs), así que no gastan contexto ni se pueden llamar por
error. Es la pieza en la que se apoyan las ideas 3.2, 3.5 y 3.9.

**Diseño propuesto.**

- Archivo `mcp-maker.toml` en la raíz (o en `MCP_MAKER_HOME`, igual que `profiles/`), en
  `.gitignore`, con un `mcp-maker.example.toml` comentado en el repo. Se lee con `tomllib`
  (biblioteca estándar desde Python 3.11): sin dependencias nuevas.
- Un único estado por tool, `off` / `ask` / `auto`, que une "activa" y "permiso" (idea 3.2):

  ```toml
  [sites.openlibrary]
  enabled = true                      # false: la web entera no se carga
  [sites.openlibrary.tools]
  get_author_works = "off"            # no se registra
  [sites.letterboxd.tools]
  add_to_watchlist = "auto"           # escritura sin confirmación (decisión del usuario)
  [sites.letterboxd.settings]         # idea 3.5
  username = "mi_usuario_publico"
  ```

- Valores por defecto (sin archivo, todo funciona como hoy): lecturas en `auto`, escrituras en
  `ask`. Una web nueva aparece activa, porque el usuario acaba de aprobar su catálogo con
  `/new-site`.
- CLI `python -m mcp_maker.tools`:
  `list` (webs, tools, estado, revisión), `enable|disable <site>[.<tool>]`,
  `set <site>.<tool> off|ask|auto`. Escribe el archivo de nuevo (se pierden los comentarios
  del usuario; se avisa en la cabecera) o se edita a mano.
- Atajo útil para el ahorro de tokens: `disable <site> --keep tool1,tool2` deja solo esas.

**Archivos.** Nuevo `mcp_maker/config.py` (lectura y escritura), nuevo `mcp_maker/tools.py`
(CLI); `server.py` filtra webs; `runtime.create_server(..., policy=...)` recibe un dict ya
resuelto `{tool: "off"|"ask"|"auto"}` para no saltarse la regla de autocontenido (runtime no
importa `config.py`; el export puede pasar su propio dict o leer un TOML pequeño con `tomllib`).

**Riesgos.** Que el agente se autoconceda permisos ejecutando el CLI o editando el archivo:
añadir a `.claude/settings.json` reglas `ask` para `Bash(python -m mcp_maker.tools set:*)`,
`Bash(python -m mcp_maker.tools enable:*)` y `Edit(./mcp-maker.toml)`. No es infalible, pero
obliga a que el usuario lo vea. El archivo no contiene secretos (las claves siguen en `.env`).

**Coste.** Bajo (~150 líneas + tests).

### 3.2 Permisos en el servidor (`off` / `ask` / `auto`) — **P1**

**Qué aporta.** Hoy la confirmación de las escrituras depende de que el cliente respete
`destructiveHint`. Claude Code lo hace, pero un cliente con "permitir siempre", otro agente o un
error de configuración ejecutarían escrituras sin preguntar. Con permisos en el servidor, la
regla 5 deja de depender del cliente.

**Diseño propuesto.**

- En `runtime._make_tool`, antes de ejecutar:
  - `off`: no se registra (idea 3.1). Si se apaga en caliente, error claro.
  - `ask`: `ctx.elicit("¿Ejecutar letterboxd__add_to_watchlist(film='dune-2021')?",
    schema=Confirmacion)` con un único campo booleano. Se muestran **la tool y sus argumentos**
    (truncados) para que el usuario sepa qué aprueba. Solo `accept` con `confirmar=True`
    ejecuta; `decline`, `cancel`, un error o un cliente sin la capacidad `elicitation` →
    `ToolError("...requiere confirmación y el cliente no la admite; actívala con: python -m
    mcp_maker.tools set <site>.<tool> auto")`. **Falla cerrado.**
  - `auto`: se ejecuta como hoy.
- Sin "permitir siempre" en el diálogo (OpenTabs lo tiene): pasar a `auto` es una decisión del
  usuario con el CLI, no algo que se pueda conseguir en mitad de una conversación.
- **Sin variable para saltarse los permisos** (OpenTabs tiene
  `OPENTABS_DANGEROUSLY_SKIP_PERMISSIONS`). Quien quiera, pone `auto` de forma explícita.
- Reinicio por hash (idea 3.9): si `sites/<site>.py` cambia, las escrituras en `auto` vuelven a
  `ask` hasta que el usuario revise el módulo.
- Doble confirmación: en Claude Code, el usuario verá el aviso de permisos del cliente **y** el
  del servidor. Se documenta que, si molesta, puede preautorizar la tool en Claude Code y dejar
  la confirmación al servidor (o al revés).

**Archivos.** `runtime.py` (comprobación y elicitation; solo `mcp`), `server.py`,
`docs/CONTRATO_SITES.md` (sin cambios en los módulos), tests con un cliente que acepta, rechaza
y no declara la capacidad.

**Riesgos.** Elicitation poco fiable en Claude Desktop → fallar cerrado lo resuelve a costa de
comodidad. El runtime sigue autocontenido (`Context` es de `mcp`).

**Coste.** Bajo-medio (~120 líneas + tests).

### 3.3 Registro de auditoría local — **P1**

**Qué aporta.** Saber qué hizo el agente con las sesiones del usuario, sobre todo las
escrituras, y detectar bucles o abusos del rate limit.

**Diseño propuesto.**

- `logs/audit.jsonl` (en `MCP_MAKER_HOME`, en `.gitignore`), una línea por llamada:
  `ts`, `tool`, `site`, `kind` (`read`/`write`), `permission` (`auto`/`ask-accepted`/
  `ask-declined`/`ask-unsupported`), `ok`, `ms`, `error_category` (idea 3.10) y
  `arg_names` (solo los **nombres** de los argumentos).
- Los valores de los argumentos no se guardan por defecto (pueden ser datos personales:
  búsquedas, mensajes). Opción `audit_args = "writes"` en el TOML para guardarlos solo en
  escrituras. Nunca el resultado, nunca cabeceras, siempre `error_message(e)`.
- Rotación al llegar a 5 MB (`audit.jsonl` → `audit.jsonl.1`), escritura que nunca bloquea ni
  rompe una tool. En POSIX, permisos 0600.
- `python -m mcp_maker.tools audit [--site s] [--writes] [--last N]` para leerlo.

**Archivos.** `runtime.py` (función `audit(entry)` inyectable, solo stdlib), `paths.py`,
`.gitignore`. El export lo hereda.

**Riesgos.** Reglas 1 y 9: el log es local e ignorado por git, sin valores de argumentos ni
cabeceras por defecto. Revisar `git status` sigue siendo obligatorio.

**Coste.** Bajo (~60 líneas + tests).

### 3.4 Recarga en caliente de `sites/` — **P2**

**Qué aporta.** Quita el paso "reinicia Claude Code" de la fase 6 de `GENERADOR.md`: tras
`/new-site`, `/add-tool` o `/fix-site`, las tools nuevas aparecen en la misma conversación. El
mismo mecanismo aplica los cambios del TOML.

**Diseño propuesto.**

- Tool de plataforma `mcp_maker__reload` (solo en el servidor principal, no en los exports):
  vuelve a importar `sites/` con `importlib.reload`, valida, compara con lo registrado, hace
  `remove_tool`/`add_tool`, cierra el contexto del navegador de las webs cambiadas y llama a
  `ctx.session.send_tool_list_changed()`. Devuelve qué cambió y qué módulos fallaron.
- Alternativa más cómoda, después: comprobar las fechas de modificación de `sites/*.py` y del
  TOML al principio de cada llamada (sin hilos ni dependencias como `watchdog`).
- Un módulo con errores no tumba los demás (igual que al arrancar).

**Archivos.** `server.py` (recarga y tool de plataforma), `runtime.py` (`BrowserPool.close_site`
y registro reutilizable), `GENERADOR.md` (fase 6), `CLAUDE.md`.

**Riesgos.** Regla 4: se recarga código de archivos del repo, igual que al arrancar; no es
código enviado por el agente. Pero un módulo nuevo se activaría sin reiniciar → por eso la
recarga respeta la revisión por hash (3.9). `importlib.reload` deja referencias antiguas si un
módulo importa a otro; nuestros módulos son independientes. Claude Desktop puede ignorar
`list_changed`: allí sigue haciendo falta reiniciar.

**Coste.** Medio (~150 líneas + tests).

### 3.5 Configuración por web (`SETTINGS`) — **P2**

**Qué aporta.** Las tools se adaptan al usuario sin tocar el código: idioma, región, usuario
público por defecto, tamaño de página, instancia propia (Mastodon, Nextcloud, Jira). Menos
parámetros por tool = menos tokens y menos errores del agente.

**Diseño propuesto.**

- Constante opcional en el módulo:

  ```python
  SETTINGS = {
      "lang": {"type": "str", "default": "es", "help": "Idioma de los resultados"},
      "username": {"type": "str", "default": "", "help": "Usuario público por defecto"},
  }
  ```

  Tipos `str`, `int`, `bool`, `url`. Valores en `[sites.<site>.settings]` del TOML.
- Las funciones lo leen con `ctx.settings["lang"]` (atributo nuevo de `ThrottledContext`).
  Patrón: `username: str = ""` y, si llega vacío, `ctx.settings["username"]`.
- `validate_module` comprueba el esquema; al cargar se validan tipos y se avisa de claves
  desconocidas. `python -m mcp_maker.tools configure <site>` pregunta los valores en consola.
- Un `url` podría sustituir a `BASE_URL` para instancias propias (como el `instanceUrl` de
  OpenTabs); el rate limit y el perfil siguen siendo por web.
- **Prohibido usar `SETTINGS` para secretos**: las claves siguen en `.env` (el generador lo
  comprueba y `validate_module` rechaza nombres que contengan `api_key`, `token`, `password` o `secret`).

**Archivos.** `runtime.py` (validación y `ctx.settings`), `config.py`, `CONTRATO_SITES.md`,
plantillas, `GENERADOR.md` (proponer ajustes en la fase 2).

**Riesgos.** Que se cuelen datos personales en el TOML: es local e ignorado por git. El export
necesita su propio archivo de ajustes (`settings.toml` junto al servidor).

**Coste.** Bajo-medio.

### 3.6 Usar el Chrome real del usuario — **No** (con una alternativa P3)

**Qué aportaría.** No tener que iniciar sesión otra vez en cada web y usar un navegador con la
huella del usuario.

**Por qué no.**

- **Superficie de sesiones.** Una extensión o un puerto CDP sobre el Chrome diario da acceso a
  **todas** sus sesiones (correo, banco, trabajo), no solo a las webs con módulo. Un fallo en un
  módulo, un módulo cambiado sin revisar o una inyección de instrucciones afectarían a todo. Es
  justo lo que la regla 8 (fuera de alcance banca y dinero) y el aislamiento por perfil evitan.
- **Regla 3.** No se leería `profiles/`, pero el espíritu de la regla (el modelo no se acerca a
  la base de cookies) se pierde: las *browser tools* de OpenTabs leen cookies y almacenamiento
  y ejecutan scripts.
- **Técnica.** Desde Chrome 136, CDP no funciona sobre el perfil por defecto; habría que usar
  otra carpeta de datos, que es lo que ya hacemos. Con extensión: un proyecto en TypeScript,
  un puente WebSocket con secreto, permisos de extensión amplios y mantenimiento ante cada
  cambio de Manifest V3; dos idiomas y dos procesos que coordinar.
- **Bloqueo de perfil.** `launch_context` garantiza un proceso por perfil; con el Chrome del
  usuario abierto no hay forma fiable de coordinar el acceso (en Windows Chromium abre el perfil
  dos veces y corrompe las cookies, ya documentado en `CLAUDE.md`).
- Contradice "local y sin terceros" solo en parte (todo sería local), pero añade una pieza
  enorme para un beneficio que el login manual una vez por web ya cubre.

**Alternativa (P3).** Permitir que un módulo o el usuario elijan el **ejecutable de Chrome
instalado** (`channel="chrome"` de Playwright, p. ej. `MCP_CHROMIUM_CHANNEL=chrome`) **con el
perfil aislado de siempre**. Evita descargar Chromium en Windows y se comporta como un navegador
normal. Aviso explícito: no es una forma de saltarse un reto antibot; si la web lo muestra, la
regla 7 se aplica igual.

### 3.7 Estado de sesión por web visible como tool — **P2**

**Qué aporta.** El agente sabe antes de llamar qué webs están listas, cuáles necesitan login y
cuáles están rotas (como los estados `closed`/`unavailable`/`ready` de OpenTabs), en lugar de
descubrirlo con un `SESSION_EXPIRED` a mitad de tarea.

**Diseño propuesto.**

- Tool de plataforma `mcp_maker__status` (lectura, solo en el servidor principal). Por web:
  `enabled`, tools activas/apagadas, permisos de escritura, `reviewed` (3.9) y
  `session`: `no_login` (API o web pública), `ok`, `expired`, `antibot`, `broken` o `unknown`.
- Fuentes, de la más barata a la más cara:
  1. Lo observado en este proceso: la última llamada de cada web (`SESSION_EXPIRED`, error,
     éxito).
  2. El último resultado del doctor, que pasaría a guardar `logs/doctor.json` (sin datos).
  3. Con `check=true`, una comprobación en vivo con una función opcional del módulo
     `SESSION_CHECK = "get_profile"` (una lectura barata) o el primer `SMOKE_TESTS`. Respeta el
     rate limit y el bloqueo de perfil.
- También `python -m mcp_maker.tools status` en consola.

**Archivos.** `server.py`, `doctor.py`, `runtime.py` (registro del último resultado por web),
`CONTRATO_SITES.md` (`SESSION_CHECK` opcional).

**Riesgos.** Ninguno nuevo frente a las reglas: no devuelve cookies ni datos de la cuenta, solo
estados. Abrir el perfil en vivo puede chocar con el explorador o `login` abiertos: devolver
`unknown (perfil en uso)` en vez de esperar.

**Coste.** Bajo-medio.

### 3.8 Plugins de OpenTabs como referencia de endpoints — **P1** (solo documentación)

**Qué aporta.** Para las webs que ya cubre OpenTabs, el generador ahorra exploración:
endpoints internos, cómo obtienen el CSRF, qué cabecera de primera parte hace falta, cómo
paginan. Su tabla de patrones de autenticación vale para cualquier web.

**Diseño propuesto.**

- Nueva fase 0b en `GENERADOR.md`: si existe `plugins/<web>/` en el repositorio de OpenTabs,
  leer su `src/<web>-api.ts` y las tools relevantes **por URL** (sin instalar nada de npm, sin
  dependencia) y usarlos como **pistas**: cada endpoint se confirma con el explorador o con
  `fetch_get` antes de escribirlo.
- Citar la fuente en el docstring del módulo (`# Referencia: opentabs-dev/opentabs,
  plugins/<web> (MIT)`). Los endpoints son hechos; si alguna vez se traduce código literal, se
  incluye el aviso de copyright MIT.
- No usar los plugins de webs fuera de alcance (regla 8): `robinhood`, `coinbase`, `fidelity`,
  `stripe`, `ynab`, `carta`… ni copiar sus flujos de compra (`doordash`, `instacart`,
  `dominos`…), que su skill pide implementar hasta el pago.
- Ojo con las diferencias: sus adapters corren dentro de la página y leen tokens de
  `localStorage` o de variables globales. Nosotros hacemos `ctx.request` desde fuera; si una web
  exige un Bearer de `localStorage`, el módulo tendría que leerlo en tiempo de ejecución con una
  página (`page.evaluate` de una expresión fija), como ya hacemos con el CSRF. Nunca copiarlo de
  las capturas (regla 2).

**Archivos.** `docs/GENERADOR.md`, `.claude/commands/new-site.md`.

**Riesgos.** Endpoints antiguos o que violan los términos de la web: se verifican siempre y la
fase 0 (API oficial primero) va antes. Requiere red hacia GitHub al generar, no al usar las
tools.

**Coste.** Muy bajo.

### 3.9 Revisión del módulo antes de activarlo — **P1**

**Qué aporta.** Hace cumplir la regla 4. El repositorio es público: un `git pull` puede traer
módulos nuevos o cambiados por otras personas, y el servidor los cargaría sin que el usuario los
haya visto.

**Diseño propuesto.**

- En el TOML, `reviewed = "sha256:<hash>"` por web. Si el hash del archivo coincide, el módulo
  está revisado; si no (nuevo o cambiado):
  - modo por defecto: sus escrituras pasan a `ask` aunque el usuario las tuviera en `auto`, y
    `status` lo marca como no revisado;
  - modo estricto opcional (`require_review = true`): el módulo entero no se carga hasta
    revisarlo.
- `python -m mcp_maker.tools review <site>`: muestra un resumen (tools, cuáles escriben, a qué
  dominios llama, resultado del análisis estático de 3.11 y el `git diff` desde la última
  revisión si lo hay), pide confirmación **en consola** y guarda el hash.
- A diferencia de OpenTabs, **el agente no puede marcar un módulo como revisado** (no hay tool
  `mark_reviewed`): la confirmación es del usuario, en su consola. Se protege con la regla `ask`
  de `.claude/settings.json` (3.1).
- Al final de `/new-site` y `/fix-site`, el generador pide al usuario que ejecute `review`.
- Adaptar su guía de revisión (`REVIEW_GUIDANCE`) a Python, en `GENERADOR.md`: nada de
  `eval`/`exec`/`subprocess`/`os.system`, peticiones solo a los dominios de la web, cookies solo
  para el CSRF, ninguna escritura fuera de `WRITE_TOOLS`, ninguna persistencia ni tarea en
  segundo plano.

**Archivos.** `config.py`, `tools.py`, `server.py`, `GENERADOR.md`, comandos.

**Riesgos.** Pesadez: cada `/fix-site` exige revisar. Es el precio de la regla 4; el resumen
debe ser corto.

**Coste.** Bajo-medio.

### 3.10 (Nueva) Errores con categoría — **P2**

**Qué aporta.** El agente distingue "inicia sesión" de "espera y reintenta" de "no existe" sin
interpretar texto. Une el `SESSION_EXPIRED:` actual con el estado `ANTIBOT` pendiente del
roadmap.

**Diseño propuesto.** Prefijos de mensaje (compatibles con el contrato actual):
`SESSION_EXPIRED:`, `ANTIBOT:`, `RATE_LIMITED:`, `NOT_FOUND:`, `INVALID_INPUT:`. El runtime los
reconoce, añade una pista ("no reintentes", "reintenta en N s") y los guarda en la auditoría;
el doctor los usa para sus estados. Un auxiliar común para detectar el reto de Cloudflare
(`_cf_chl_opt`) cerraría la tarea pendiente "Estado `ANTIBOT` uniforme".

**Coste.** Bajo.

### 3.11 (Nueva) Análisis estático de los módulos — **P1**

**Qué aporta.** Comprobación automática y barata de lo que más importa en la revisión (3.9),
antes de que llegue al usuario.

**Diseño propuesto.** `mcp_maker/lint.py` con `ast` (stdlib), ejecutado por el servidor al
cargar, por el doctor y por `tools review`:

- Error: `eval`, `exec`, `compile`, `__import__`, `subprocess`, `os.system`, `pickle`.
- Error: una función fuera de `WRITE_TOOLS` que llama a `ctx.request.post/put/patch/delete`.
  Excepción declarada para lecturas por POST (GraphQL, buscadores): constante opcional
  `READ_POST_TOOLS` con el motivo en un comentario.
- Aviso: URLs literales a dominios distintos del de `BASE_URL`; acceso a `ctx.cookies()` fuera
  de un auxiliar `_csrf*`; cadenas con pinta de token (regla 2).

**Archivos.** Nuevo `mcp_maker/lint.py` (fuera de `runtime.py`; el export no lo necesita),
`server.py`, `doctor.py`, tests.

**Coste.** Bajo-medio.

### 3.12 (Nueva) Base de conocimiento que crece con cada web — **P1**

**Qué aporta.** Es la forma más directa de que la herramienta "se adapte" a las webs del
usuario: cada `/new-site` deja escrito lo aprendido y el siguiente lo aprovecha. Es la fase 9
de la skill de OpenTabs.

**Diseño propuesto.**

- `docs/PATRONES.md`: patrones de autenticación y CSRF (empezando por la tabla de OpenTabs,
  citada), detección de antibot, paginación, errores raros (403 que significa sesión, errores
  dentro de un 200) y trampas generales. Solo patrones **generales**, nunca datos de una cuenta.
- Fase final obligatoria en `GENERADOR.md`: "¿qué aprendí que no esté en `PATRONES.md`?";
  responder al usuario aunque sea "nada nuevo". Lo que sea un fallo de nuestra herramienta va al
  roadmap, no a `PATRONES.md`.
- Adoptar también su "puerta dura": una tool que no pasa la verificación no se entrega sin
  decírselo al usuario, y las escrituras se verifican de ida y vuelta (escribir → leer → deshacer).

**Coste.** Muy bajo.

### 3.13 (Nueva) Varias cuentas o instancias — **P3**

OpenTabs inyecta `tabId`/`instance` para elegir pestaña o instancia. Para nosotros encaja con la
idea "Varias cuentas por web" del roadmap: `profiles/<site>@<cuenta>/`, un parámetro opcional
`account` que el runtime añade al esquema (como su `tabId`) solo si el usuario tiene más de una
cuenta configurada en el TOML. Con `SETTINGS` de tipo `url`, también instancias propias.
Coste medio; esperar a que haga falta.

## 4. Lo que no se copia de OpenTabs

| Elemento | Motivo |
|---|---|
| Telemetría activada por defecto y comprobación de actualizaciones en npm | "Local, sin servicios de terceros": MCP-MAKER no envía nada a ningún sitio |
| Registro de plugins en npm e instalación de plugins de terceros | Cada módulo lo genera y revisa el usuario en su PC; nada de código remoto |
| *Browser tools* genéricas con `execute_script`, cookies y almacenamiento | Reglas 3 y 4; nuestro explorador es solo para generar y no ejecuta JS arbitrario |
| `plugin_mark_reviewed` llamado por el agente | La revisión la confirma el usuario en su consola (3.9) |
| Variable para saltarse los permisos | Quien quiera `auto` lo pone tool a tool |
| Listar las tools apagadas con `[Disabled]` | Gastan contexto; `mcp_maker__status` informa de lo apagado bajo demanda |
| "Agota la API: 20-40 tools por plugin" | Choca con el ahorro de contexto; seguimos con catálogos de 4-10 tools y `/add-tool` cuando hagan falta |
| Flujos de compra hasta el pago | Regla 8 |
| Extensión de Chrome y Chrome real | Ver 3.6 |

## 5. Recomendación ordenada

| Orden | Idea | Prioridad | Coste | Por qué en este orden |
|---|---|---|---|---|
| 1 | 3.12 Base de conocimiento + puerta dura | P1 | Muy bajo | Solo documentación; mejora ya la próxima `/new-site` |
| 2 | 3.8 OpenTabs como referencia de endpoints | P1 | Muy bajo | Solo documentación, junto con la anterior |
| 3 | 3.1 `mcp-maker.toml` + CLI `tools` | P1 | Bajo | Base de 3.2, 3.5 y 3.9; ahorro de tokens inmediato |
| 4 | 3.2 Permisos `off`/`ask`/`auto` con elicitation | P1 | Bajo-medio | Las escrituras dejan de depender del cliente; necesario antes de la Fase 4 (clientes por red) |
| 5 | 3.3 Auditoría local | P1 | Bajo | Barato y se apoya en el mismo punto del runtime que 3.2 |
| 6 | 3.11 Análisis estático | P1 | Bajo-medio | Automatiza la mitad de la revisión |
| 7 | 3.9 Revisión por hash | P1 | Bajo-medio | Cierra la regla 4 frente a `git pull` |
| 8 | 3.10 Errores con categoría + `ANTIBOT` | P2 | Bajo | Resuelve una tarea pendiente del roadmap |
| 9 | 3.7 `mcp_maker__status` | P2 | Bajo-medio | Usa 3.1, 3.9 y 3.10 |
| 10 | 3.4 Recarga en caliente | P2 | Medio | Comodidad; necesita 3.9 para no activar módulos sin revisar |
| 11 | 3.5 `SETTINGS` por web | P2 | Bajo-medio | Cuando haya una segunda web que lo necesite |
| 12 | 3.6 alternativa: `channel="chrome"` | P3 | Muy bajo | Solo si la descarga de Chromium da problemas en Windows |
| 13 | 3.13 Varias cuentas | P3 | Medio | Cuando haga falta |
| — | 3.6 Chrome real del usuario | No | Alto | Riesgo de sesiones y de reglas 3 y 8 |

**Propuesta de encaje en el roadmap** (si se aprueba): 1-2 ahora, sin esperar (solo
documentación). 3-7 como una "Fase 3.5: adaptación al usuario y permisos", después de cerrar la
1.0 con Open Library y **antes de la Fase 4**, porque un servidor accesible por red necesita
permisos y auditoría en el propio servidor. 8-11 durante o después de la Fase 4. Los cambios de
diseño (TOML, permisos en el servidor, revisión por hash, `lint.py`, tools de plataforma
`mcp_maker__*`) se reflejarían en `CLAUDE.md`, `docs/ARQUITECTURA.md`,
`docs/CONTRATO_SITES.md` y `docs/ROADMAP.md` en el mismo commit que los implemente.

## 6. Preguntas para el usuario

1. ¿Las escrituras deben empezar en `ask` (confirmación del servidor además de la de Claude
   Code) o en `auto` y que el usuario las endurezca?
2. ¿Revisión en modo normal (las escrituras cambiadas vuelven a `ask`) o estricto (el módulo no
   se carga hasta revisarlo)?
3. ¿TOML editable a mano (con comentarios que el CLI puede perder) o JSON gestionado solo por el
   CLI?
4. ¿Se guardan en la auditoría los argumentos de las escrituras (`audit_args = "writes"`) o
   nunca?
