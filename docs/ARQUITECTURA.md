# Arquitectura

## Objetivo

Dar a los agentes (Claude Code, Claude Desktop, cualquier cliente MCP) herramientas tipadas para
usar webs concretas **como si fueran APIs**, ejecutándose en el PC del usuario y con sus propias
sesiones, sin intermediarios.

## Flujo

```
 usuario: "/new-site <url>"            usuario: revisa y aprueba el catálogo
        │                                        │
┌───────▼────────┐  navega, clic, red   ┌────────▼───────┐  código verificado ┌────────────────┐
│ 2. Generador   │ ◄──────────────────► │ 1. Explorador  │                    │ sites/<site>.py│
│ Claude Code    │  captures/*.jsonl    │ MCP+Playwright │                    │ + SMOKE_TESTS  │
│ (GENERADOR.md) │ ─────────────────────────────────────────────────────────► │                │
└────────────────┘                                                            └───────┬────────┘
                                                                                      │ carga
┌─────────────────────────────────────────────────────────────────────────────────────▼──────┐
│ 3. Runtime: un servidor MCP (stdio) → tools <site>__<function>                             │
│    cada llamada se ejecuta con context.request del perfil profiles/<site>                  │
└────────────────────────────────────────────────────────────────────────────────────────────┘
          ▲
          │ 4. Verificación: call (una función) y doctor (SMOKE_TESTS) → /fix-site si algo falla
```

## Componentes

### 0. API primero
- Si la web tiene una API oficial, pública y gratuita, el módulo se hace con ella y declara
  `BROWSER = False`: el runtime le da un `ApiContext` (solo `ctx.request`, un cliente HTTP de
  Playwright) sin abrir Chromium ni bloquear perfiles. Así funciona también el conector de
  Last.fm, aunque en remoto.
- Claves de API en `.env` (en `.gitignore`), que cargan el servidor, `call` y el doctor.
- Si la API cubre solo una parte, el módulo usa `BROWSER = True` y llama a la API con el mismo
  `ctx.request` del navegador.

### 1. Explorador (`mcp_maker/explorer.py`)
- Servidor MCP (stdio) que Claude Code usa mientras genera; está en `.mcp.json`.
- Abre `profiles/<site>` con `launch_context` (bloqueo de perfil, `service_workers="block"`).
- Tools: `open_site`, `snapshot` (árbol de accesibilidad con referencias `eN`, de
  `aria_snapshot(mode="ai")`), `screenshot`, `navigate`, `go_back`, `click`, `fill`, `press`,
  `select_option`, `set_task`, `list_requests`, `get_request`, `fetch_get` (solo GET),
  `allow_mutations` y `close_site`. Ninguna ejecuta JavaScript arbitrario.
- Cada acción espera a que la red quede inactiva y devuelve las peticiones nuevas, sin
  analítica ni publicidad.
- Bloquea con `context.route` todo lo que no sea GET/HEAD/OPTIONS hasta `allow_mutations`, que
  Claude Code solo usa con permiso del usuario. Avisa si detecta captchas o páginas antibot.
- Guarda el tráfico con el mismo saneado y formato que el grabador
  (`captures/<site>/explore-*.jsonl`).

### 2. Generador (Claude Code)
- No es código del proyecto: es el procedimiento de [GENERADOR.md](GENERADOR.md), lanzado con
  `/new-site`, `/add-tool` o `/fix-site` (`.claude/commands/`).
- Reconocimiento con el explorador → **catálogo de tools propuesto al usuario** → investigación
  de las aprobadas → `sites/<site>.py` → verificación con `call` y `doctor` → informe.

### Grabador (`mcp_maker/recorder.py`), plan B
- Grabación manual para tareas que el explorador no puede reproducir: el usuario etiqueta
  cada tarea en la consola y la hace en el navegador.
- Guarda `xhr`, `fetch` y `document` con el cuerpo truncado. Formato: ver
  [CONTRATO_SITES.md](CONTRATO_SITES.md#formato-de-captura). Elimina `Cookie`, `Set-Cookie` y
  `Authorization`, y oculta valores con pinta de contraseña o token.

### 3. Runtime (`mcp_maker/runtime.py` + `mcp_maker/server.py`)
- `server.py` descubre los módulos con `pkgutil.iter_modules(sites.__path__)`, salvo los que
  empiezan por `_`; omite (con aviso en stderr) los que no importan o no cumplen el contrato, y
  llama a `runtime.create_server(modules, profile_dir=..., prefix_tools=True)`.
- `runtime.py` es autocontenido (solo stdlib, `mcp` y `playwright`) y hace el resto:
  - Registra cada función async pública como tool `<SITE>__<nombre>`, sin el parámetro `ctx`, con
    su docstring como descripción y anotaciones `readOnlyHint`/`destructiveHint` según `WRITE_TOOLS`.
  - Abre de forma perezosa un `BrowserContext` persistente por web y lo reutiliza.
  - Aplica `MIN_INTERVAL_S` entre llamadas a la misma web y entre cada petición de
    `ctx.request` dentro de una llamada (`ThrottledContext`; la primera petición de cada
    llamada no espera porque la llamada ya esperó). El doctor usa el mismo limitador.
  - Valida cada módulo contra el contrato y convierte las excepciones en errores de tool
    legibles (a `SESSION_EXPIRED` le añade el comando de login). Nunca escribe en stdout.
  - Aplica una `ToolPolicy` (ver abajo). La de por defecto lo expone todo sin preguntar; el
    servidor principal usa `ConfigPolicy` (`mcp_maker/config.py`), que lee `config.toml`.

### Transporte HTTP y puente (Fase 4)
- `python -m mcp_maker.server --http` sirve el mismo servidor por Streamable HTTP en `/mcp`
  (uvicorn). Un middleware ASGI exige `Authorization: Bearer <MCP_MAKER_TOKEN>` en cada petición;
  sin token válido el servidor no arranca. Por defecto escucha en `127.0.0.1`; `--host` lo
  expone en la red privada de una VM ([VM.md](VM.md)).
- `python -m mcp_maker.bridge <url>` es un servidor stdio que reenvía `list_tools`, `call_tool`
  y las confirmaciones (elicitation) a un servidor remoto, para clientes que solo lanzan
  servidores locales (Claude Desktop).

### Política de tools (`config.toml`)
Idea tomada de OpenTabs (ver [IDEAS_OPENTABS.md](IDEAS_OPENTABS.md)): que el servidor se adapte a
cada usuario sin tocar el código de las webs. `config.toml` (en `.gitignore`, sin secretos) lo
edita `python -m mcp_maker.tools` y decide:
- **Qué se carga:** webs y tools desactivadas no se registran, así que no ocupan contexto del
  agente.
- **Permisos por tool:** `auto` (se ejecuta), `ask` (el runtime pide confirmación al usuario con
  la *elicitation* de MCP antes de ejecutar; si el cliente no la admite, se niega) y `off` (no
  se registra). Por defecto, lecturas `auto` y escrituras `ask`.
- **Aprobación ligada al código:** un `auto` de escritura solo vale mientras la huella SHA-256
  de `sites/<site>.py` coincida con la aprobada (`reviewed`); si el módulo cambia, vuelve a
  `ask`. Conceder `auto` o aprobar un módulo exige una consola interactiva, y
  `.claude/settings.json` bloquea esos comandos y la edición de `config.toml` al agente.
- **Ajustes por web:** valores para los `SETTINGS` del módulo, que llegan en `ctx.settings`.
- **Auditoría:** cada llamada se anota en `logs/audit.jsonl` (tool, permiso, resultado,
  duración y nombres de los argumentos, nunca sus valores). `python -m mcp_maker.tools log`.

`call` y el doctor aplican los ajustes pero no las desactivaciones: verifican el módulo entero.

### Análisis estático y errores con categoría
- `mcp_maker/lint.py` analiza cada módulo con `ast` sin ejecutarlo; `server.load_sites` lo
  aplica, así que lo usan el servidor, `call`, el doctor y `tools`. Con errores (código
  dinámico, escrituras no declaradas), el módulo no se carga.
- Los mensajes de error con prefijo (`SESSION_EXPIRED:`, `ANTIBOT:`, `RATE_LIMITED:`,
  `NOT_FOUND:`, `INVALID_INPUT:`) reciben una pista para el agente y se registran con su
  categoría; `runtime.check_http` los genera a partir del código HTTP y detecta los retos
  antibot (nunca los resuelve: regla 7).
Si `config.toml` no es válido, el servidor avisa en stderr y usa los valores por defecto.

### 4. Login (`mcp_maker/login.py`)
- Abre `profiles/<site>` en modo visible en `LOGIN_URL` para que el usuario inicie sesión a mano
  (incluido el 2FA). El código nunca maneja contraseñas.

### Call (`mcp_maker/call.py`)
- Ejecuta una función de **lectura** del módulo por el mismo camino que el servidor MCP, para
  verificarla con distintos argumentos. Rechaza siempre las de `WRITE_TOOLS`.

### 5. Doctor (`mcp_maker/doctor.py`)
- Para cada web (o la indicada), llama a las funciones de `SMOKE_TESTS` con sus argumentos de
  ejemplo y comprueba que no lanzan excepción y devuelven algo no vacío.
- Distingue sesión caducada (`SESSION_EXPIRED`) de función rota (excepción o tiempo agotado) y
  de resultado vacío. Nunca ejecuta funciones de `WRITE_TOOLS`.
- Código de salida: 0 todo OK, 2 solo sesiones caducadas, 1 algún fallo.

### 6. Exportador (`mcp_maker/export.py`)
- `python -m mcp_maker.export <site> [--out DIR] [--force]` genera `exports/<site>/`: un
  servidor MCP independiente para una sola web, que funciona sin el repo ni MCP-MAKER instalado
  (solo `mcp<2` y `playwright`).
- Antes valida el módulo con `validate_module(module, prefix_tools=False)` y rechaza los que
  importan `mcp_maker` o `sites` (no serían autocontenidos).
- Contenido: `mcp_runtime.py` (copia literal de `mcp_maker/runtime.py`; por eso el núcleo del
  runtime no puede importar nada más de `mcp_maker`), `site_module.py` (copia literal del
  módulo), `server.py` (cabecera con versión de MCP-MAKER y fecha), `login.py`,
  `pyproject.toml` + `requirements.txt`, `README.md` (instalación en Windows, login, registro en
  Claude Code y Claude Desktop, lista de tools), `config.example.toml`, `.gitignore` y la marca
  `.mcp-maker-export`. No copia nada de `profiles/`, `captures/`, `.env`, `logs/` ni
  `config.toml` del repo.
- Las tools se exponen sin el prefijo `<site>__`, porque el cliente ya las agrupa por servidor.
  Mantiene anotaciones, rate limiting y logs a stderr: es el mismo runtime.
- El perfil se configura con `MCP_PROFILE_DIR` (por defecto, `profile/` junto al servidor).
  `server.py` carga `.env` junto a él con un lector mínimo propio (sin `python-dotenv`).
- Política: `server.py` define su propia `ToolPolicy`, que lee un `config.toml` opcional junto
  al servidor (`disabled_tools`, `[defaults] writes`, `[permissions]`, `[settings]`), editado
  a mano. Por defecto, lecturas `auto` y escrituras `ask`, como el principal; si el archivo no es
  válido, avisa en stderr y usa los valores por defecto. Sin huella (`reviewed`), CLI ni
  auditoría: el servidor exportado es de quien lo instala.
- Es una copia congelada: para recibir mejoras se vuelve a exportar. `--force` solo reescribe
  los archivos generados, y solo en una carpeta con la marca de export; nunca borra `profile/`,
  `.env` ni `config.toml`.

## Decisiones de diseño

| Decisión | Motivo |
|---|---|
| API oficial antes que la web | Rápida, estable, sin cambios de diseño ni antibot, y con permiso explícito de la web |
| Un servidor MCP con plugins por web | Añadir una web es añadir un archivo; se registra en el cliente una sola vez |
| Funciones fijas, no scripts arbitrarios | Bowmark ejecuta JS del agente en *su* sandbox; en local equivaldría a ejecutar código de un LLM con la sesión del usuario |
| `context.request` en vez de `httpx` | Hereda cookies, user-agent y huella del navegador: menos bloqueos y sin extraer cookies |
| Perfil persistente por web | Login manual una vez (con 2FA); la sesión no sale del PC |
| API interna primero, DOM como respaldo | Los endpoints JSON son rápidos y estables; los selectores del DOM son frágiles |
| El modelo explora y propone; el usuario revisa | El usuario no programa ni graba: su trabajo es decidir qué tools quiere. Etiquetar cada tarea (`set_task`) permite saber qué peticiones corresponden a qué función |
| Escrituras bloqueadas al explorar | Explorar no debe modificar la cuenta del usuario sin su permiso explícito |
| VM local con HTTP + token en vez de servidor en la nube | Las sesiones siguen en el PC del usuario y las webs no ven una IP de centro de datos (menos captchas) |
| Permisos en el servidor (`ask` con elicitation) además de `destructiveHint` | El cliente puede tener las tools preautorizadas; la confirmación del servidor no depende de cómo esté configurado, y el usuario decide por tool y por web |
| Lo desactivado no se registra (en vez de devolver error) | Cada tool registrada ocupa contexto del agente aunque no se use |
| Export autocontenido (copia el núcleo) en vez de depender del paquete | El servidor exportado sigue funcionando aunque MCP-MAKER cambie o no esté instalado; a cambio, no recibe mejoras salvo que se vuelva a exportar |

## Lo que no se copia de Bowmark

- Credenciales o cookies guardadas en servidores ajenos.
- Ejecución de código enviado por el agente.
- Creación automatizada de cuentas.
