# Ideas de OpenTabs para MCP-MAKER

Análisis de [OpenTabs](https://github.com/opentabs-dev/opentabs) (MIT) del 2026-12-08, hecho a
partir de su README y su AGENTS.md. No se ha instalado ni se ha leído el código de sus plugins:
lo marcado como "según OpenTabs" es lo que el proyecto dice de sí mismo.

**La idea que nos interesa:** la magia está en no depender de piezas externas y en que la
herramienta se adapte a cada usuario: sus webs, sus sesiones, las tools que usa de verdad y lo
que permite hacer sin preguntar.

## Qué es OpenTabs

- Un servidor MCP local (HTTP en localhost) y una extensión de Chrome conectada por WebSocket.
  Cada plugin inyecta un *adapter* en la pestaña de su web, que llama a las APIs internas de la
  web con la sesión del navegador del usuario (mismo origen). No hace scraping del DOM.
- Más de 100 plugins y unos 2.000 tools en TypeScript, publicados en npm, con SDK, scaffolder
  (`opentabs plugin create`), recarga en caliente y configuración por plugin (`configSchema`).
- Permisos por plugin o por tool: `off` / `ask` (diálogo de confirmación) / `auto`. Todo empieza
  en `off` y los permisos se reinician cuando cambia la versión del plugin. Según OpenTabs, la IA
  revisa el código del plugin antes de activarlo, y hay un registro de auditoría.
- "Apunta tu IA a cualquier web: descubre las APIs y construye el plugin": es el mismo flujo que
  nuestro `/new-site`.

## Comparación

| | OpenTabs | MCP-MAKER |
|---|---|---|
| Sesión | El Chrome real del usuario | Un perfil aislado por web (`profiles/<site>`) |
| Plugins | Comunidad, desde npm | Generados para ti y revisados por ti (`sites/`) |
| API oficial primero | No (siempre la API interna) | Sí (`BROWSER = False`) |
| Verificación continua | No consta | `doctor` + `SMOKE_TESTS` |
| Webs de dinero | Incluye brókers y pagos | Fuera de alcance (regla 8) |
| Dependencias | Node 22, extensión, npm | Python, Playwright, `mcp` |

## Ideas evaluadas

Prioridad: **A** = hecha en este cambio; **B** = siguiente; **C** = a estudiar; **✗** = no.

### 1. Activar o desactivar webs y tools (A, hecha)
- **Qué aporta:** cada tool registrada ocupa contexto del agente aunque no se use. Con varias
  webs, quitar lo que no usas ahorra tokens y reduce las dudas del agente al elegir tool.
- **Cómo:** `config.toml` local (en `.gitignore`), editado con `python -m mcp_maker.tools
  enable|disable`. Lo desactivado **no se registra**. No se devuelve un error al llamarlo, como
  parece hacer el `off` de OpenTabs, porque eso seguiría gastando contexto.
- **Archivos:** `mcp_maker/config.py`, `mcp_maker/tools.py`, `ToolPolicy` en `runtime.py` y
  `server.py`.

### 2. Permisos `off` / `ask` / `auto` en el servidor (A, hecha)
- **Qué aporta:** hoy la confirmación de una escritura depende del cliente (`destructiveHint`):
  si el usuario preautoriza las tools en Claude Code, nada le frena. Con `ask`, el propio
  servidor pide confirmación con la *elicitation* de MCP, mostrando la tool y sus argumentos.
- **Por defecto:** lecturas `auto`, escrituras `ask`. OpenTabs empieza todo en `off`, pero aquí
  las tools ya las ha revisado el usuario al aprobar el catálogo, así que basta con confirmar las
  escrituras.
- **Seguridad:** si el cliente no admite elicitation, una tool `ask` se **rechaza** con el
  comando para permitirla. Nunca se ejecuta sin una persona.
- **Riesgo:** que el agente se conceda permisos. Para evitarlo, `permission ... auto` y
  `review` exigen una consola interactiva (el Bash de Claude Code no lo es), y
  `.claude/settings.json` le bloquea esos comandos y la edición de `config.toml` (regla 11).

### 3. Permisos que se reinician cuando cambia el código (A, hecha)
- **Qué aporta:** es el equivalente del "version-aware" de OpenTabs. Un `auto` de escritura
  queda ligado a la huella SHA-256 de `sites/<site>.py` que el usuario aprobó. Si `/fix-site` o
  `/add-tool` cambian el módulo, sus escrituras vuelven a `ask` hasta un nuevo
  `python -m mcp_maker.tools review <site>`.
- Encaja con la regla 4 (solo funciones fijas y revisadas): lo que se ejecuta sin preguntar es
  exactamente el código que el usuario aprobó.

### 4. Registro de auditoría (A, hecha)
- **Qué aporta:** saber qué ha hecho el agente en tu nombre. `logs/audit.jsonl` (ignorado por
  git) guarda la fecha, la tool, si es escritura, el permiso, el resultado (`ok`, `error`,
  `session_expired`, `denied`), la duración y los **nombres** de los argumentos, nunca sus
  valores (regla 1: pueden ser datos personales). Se consulta con `python -m mcp_maker.tools log`.

### 5. Ajustes por web (A, hecha)
- **Qué aporta:** adaptar una web al usuario sin cambiar el código: idioma, región, lista o
  cuenta por defecto. Es el `configSchema` de OpenTabs.
- **Cómo:** constante opcional `SETTINGS` en el módulo, con valores por defecto de tipo simple.
  El usuario la cambia con `tools settings <site> clave=valor` y las funciones la leen en
  `ctx.settings`. Se valida el tipo y que la clave exista. El generador propone `SETTINGS` cuando
  detecta preferencias personales.
- **Límite:** nunca secretos, que siguen yendo en `.env`.

### 6. Tool de estado (B)
- Una tool `mcp_maker__status` que diga qué webs hay cargadas, cuáles tienen la sesión caducada
  (último `SESSION_EXPIRED` visto) y qué comando de login usar. Así el agente sabe de antemano
  qué tiene disponible, como el estado de las pestañas de OpenTabs (`ready`/`unavailable`).
- Coste bajo. Hay que decidir si merece ocupar una tool más en el contexto (podría desactivarse
  con el mismo `config.toml`).

### 7. Recarga en caliente (B)
- OpenTabs recarga un plugin al compilarlo. Aquí, tras `/new-site` o un cambio en `config.toml`,
  hay que reiniciar Claude Code. FastMCP tiene `add_tool`/`remove_tool`; faltaría vigilar
  `sites/` y `config.toml` y enviar `notifications/tools/list_changed`.
- Riesgo: recargar un módulo de Python a medias. Coste medio.

### 8. Plugins de OpenTabs como pista de endpoints (B, documentada)
- Si existe un plugin para la web, indica qué endpoints internos usa. Se añade a `GENERADOR.md`
  como pista, siempre verificada con el explorador. Nunca se copia código ni se depende de npm.

### 9. Usar el Chrome real del usuario (C, a estudiar)
- **A favor:** sin `login` por web, y las webs con antibot suelen fiarse más del navegador
  habitual.
- **En contra:** las tools tendrían acceso a todas las sesiones del usuario (correo, banco…), no
  solo a la de esa web, lo que rompe el aislamiento por perfil. Chrome exige
  `--remote-debugging-port` y, desde Chrome 136, un `--user-data-dir` que no sea el de por
  defecto, así que en la práctica tampoco sería "el Chrome de siempre". Además, el bloqueo de
  `launch_context` no aplica.
- **Si se hace:** opcional, por web, solo con un perfil de Chrome dedicado y conectado por CDP
  (`connect_over_cdp`), y documentando que no elude antibot (regla 7).

### 10. Revisión automática del plugin por la IA (✗)
- En OpenTabs sustituye a la revisión humana de código de terceros. Aquí el código lo genera el
  agente para ti y lo revisas tú al aprobarlo (PR o `review`). Una "revisión por IA" no aporta
  una garantía real.

### 11. Ecosistema de plugins en npm / extensión de Chrome (✗)
- Va contra la filosofía local y sin terceros: añade una cadena de suministro con acceso a tus
  sesiones. El valor de MCP-MAKER es que cada usuario genera las suyas.

### 12. Tools genéricas de navegador (clic, escribir) en el servidor principal (✗)
- Ya existen en el explorador, que solo se usa al generar. Exponerlas en el servidor de tools
  convertiría el agente en un piloto del navegador con tus sesiones, contra el espíritu de la
  regla 4 (solo funciones fijas y revisadas).

## Aportaciones de la segunda propuesta (PR #13)

Otra sesión hizo el mismo análisis, mirando también el código de OpenTabs. Se cerró la PR #13
sin fusionarla, porque su contenido se integra aquí. Lo que añade:

- **Comprobado en el código de OpenTabs:**
  - Las tools en `off` **se siguen listando** con el prefijo `[Disabled]`, así que no ahorran
    tokens. Aquí no se registran.
  - `ask` no usa la elicitation de MCP, sino un diálogo de la extensión.
  - `plugin_mark_reviewed` lo llama el propio agente.
  - Tienen telemetría anónima activada por defecto y comprueban actualizaciones en npm cada 30
    minutos.
  - Sus tools de navegador incluyen `browser_execute_script` y la lectura de cookies sobre
    cualquier pestaña.
- **Coste en contexto medido:** las 14 tools de Open Library ocupan unos 10.800 caracteres
  (unos 2.700 tokens, ~190 por tool). Con 10 webs de 10 tools serían ~19.000 tokens en cada
  conversación.
- **Claude Code** admite la elicitation según su documentación. Hay incidencias abiertas de que
  Claude Desktop no la muestra a servidores stdio. Por eso `ask` falla cerrado.
- **Ideas nuevas, ya implementadas:**
  - **Errores con categoría** (`SESSION_EXPIRED:`, `ANTIBOT:`, `RATE_LIMITED:`, `NOT_FOUND:`,
    `INVALID_INPUT:`): el runtime añade una pista, la auditoría la guarda y el doctor tiene el
    estado `ANTIBOT`. `runtime.check_http` detecta los retos antibot (reaprovecha la detección
    de la rama `antibot-humano` (PR #12); después el usuario decidió fusionar también la rama
    entera, con la regla 7 precisada: solo verificación humana y modo sigiloso opcional).
  - **Análisis estático** (`mcp_maker/lint.py`): código prohibido y escrituras no declaradas
    son errores; otros dominios, cookies fuera de `_csrf*` y cadenas con pinta de secreto son
    avisos. Se aplica al cargar, en el doctor, en `call` y en `tools review`.
  - **Base de conocimiento** ([PATRONES.md](PATRONES.md)) con la fase 7 "lo aprendido" y la
    "puerta dura" de verificación en `GENERADOR.md`.
- **Pendiente (P3):** varias cuentas por web (`profiles/<site>@<cuenta>`, con un parámetro
  `account` que solo aparezca si hay más de una cuenta), ya en las ideas del ROADMAP.

## Recomendación

1. **Hecho en este cambio:** ideas 1 a 5. Es la base para que el servidor se adapte al usuario
   con un solo archivo local.
2. **Siguiente:** probar la confirmación (elicitation) en Claude Code con la primera web que
   tenga escrituras, y luego la tool de estado (6).
3. **Después:** recarga en caliente (7), que mejora mucho el ciclo `/new-site` → usar.
4. **A estudiar solo si el antibot bloquea webs importantes:** el modo de Chrome dedicado por CDP
   (9), junto con el "modo verificación a mano" del ROADMAP.
