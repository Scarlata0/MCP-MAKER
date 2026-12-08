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
- Genera `exports/<site>/`: un servidor MCP independiente para una sola web, que funciona sin
  el repo ni MCP-MAKER instalado.
- Copia `mcp_maker/runtime.py` (por eso el núcleo del runtime no puede importar nada más de
  `mcp_maker`) junto con el módulo de la web, y añade `login.py`, `pyproject.toml` y `README.md`.
- Las tools se exponen sin el prefijo `<site>__`, porque el cliente ya las agrupa por servidor.
- El perfil se configura con `MCP_PROFILE_DIR` (por defecto, `profile/` junto al servidor).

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
| Export autocontenido (copia el núcleo) en vez de depender del paquete | El servidor exportado sigue funcionando aunque MCP-MAKER cambie o no esté instalado; a cambio, no recibe mejoras salvo que se vuelva a exportar |

## Lo que no se copia de Bowmark

- Credenciales o cookies guardadas en servidores ajenos.
- Ejecución de código enviado por el agente.
- Creación automatizada de cuentas.
