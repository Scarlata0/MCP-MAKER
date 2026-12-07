# Arquitectura

## Objetivo

Dar a los agentes (Claude Code, Claude Desktop, cualquier cliente MCP) herramientas tipadas para
usar webs concretas **como si fueran APIs**, ejecutándose en el PC del usuario y con sus propias
sesiones, sin intermediarios.

## Flujo

```
┌──────────────┐  tareas etiquetadas  ┌──────────────┐  código revisado  ┌────────────────┐
│ 1. Grabador  │ ───────────────────► │ 2. Generador │ ────────────────► │ sites/<site>.py│
│  Playwright  │  captures/*.jsonl    │ Claude Code  │                   │ + SMOKE_TESTS  │
└──────────────┘                      └──────────────┘                   └───────┬────────┘
                                                                                 │ carga
┌────────────────────────────────────────────────────────────────────────────────▼───────┐
│ 3. Runtime: un servidor MCP (stdio) → tools <site>__<function>                          │
│    cada llamada se ejecuta con context.request del perfil profiles/<site>               │
└─────────────────────────────────────────────────────────────────────────────────────────┘
          ▲
          │ 4. Doctor: ejecuta SMOKE_TESTS → si falla, regrabar la tarea y regenerar
```

## Componentes

### 1. Grabador (`mcp_maker/recorder.py`)
- Lanza `chromium.launch_persistent_context("profiles/<site>", headless=False)`.
- Bucle de consola: el usuario escribe el nombre de una tarea (`search_film`, `add_to_watchlist`…)
  y luego la realiza en el navegador; `fin` termina.
- Escucha `context.on("response")` y guarda solo `xhr`, `fetch` y `document`, con el cuerpo
  truncado (JSON/HTML). Formato: ver [CONTRATO_SITES.md](CONTRATO_SITES.md#formato-de-captura).
- Elimina `Cookie`, `Set-Cookie` y `Authorization` antes de escribir.

### 2. Generador (Claude Code)
- No es código del proyecto: es el procedimiento de [GENERADOR.md](GENERADOR.md), que Claude Code
  sigue para convertir capturas en un módulo. Más adelante se empaquetará como comando
  `/new-site`.

### 3. Runtime (`mcp_maker/server.py`)
- Descubre los módulos con `pkgutil.iter_modules(sites.__path__)`, salvo los que empiezan por `_`.
- Registra cada función async pública como tool `<SITE>__<nombre>`, sin el parámetro `ctx`, con
  su docstring como descripción y anotaciones `readOnlyHint`/`destructiveHint` según `WRITE_TOOLS`.
- Abre de forma perezosa un `BrowserContext` persistente por web y lo reutiliza.
- Aplica `MIN_INTERVAL_S` entre llamadas a la misma web.
- Convierte las excepciones en errores de tool legibles. Nunca escribe en stdout.

### 4. Login (`mcp_maker/login.py`)
- Abre `profiles/<site>` en modo visible en `LOGIN_URL` para que el usuario inicie sesión a mano
  (incluido el 2FA). El código nunca maneja contraseñas.

### 5. Doctor (`mcp_maker/doctor.py`)
- Para cada web (o la indicada), llama a las funciones de `SMOKE_TESTS` con sus argumentos de
  ejemplo y comprueba que no lanzan excepción y devuelven algo no vacío.
- Distingue sesión caducada (redirección a login, 401/403) de función rota (cambió la web).

## Decisiones de diseño

| Decisión | Motivo |
|---|---|
| Un servidor MCP con plugins por web | Añadir una web es añadir un archivo; se registra en el cliente una sola vez |
| Funciones fijas, no scripts arbitrarios | Bowmark ejecuta JS del agente en *su* sandbox; en local equivaldría a ejecutar código de un LLM con la sesión del usuario |
| `context.request` en vez de `httpx` | Hereda cookies, user-agent y huella del navegador: menos bloqueos y sin extraer cookies |
| Perfil persistente por web | Login manual una vez (con 2FA); la sesión no sale del PC |
| API interna primero, DOM como respaldo | Los endpoints JSON son rápidos y estables; los selectores del DOM son frágiles |
| Grabación guiada por tareas | Etiquetar cada tarea permite al generador saber qué peticiones corresponden a qué función |

## Lo que no se copia de Bowmark

- Credenciales o cookies guardadas en servidores ajenos.
- Ejecución de código enviado por el agente.
- Creación automatizada de cuentas.
