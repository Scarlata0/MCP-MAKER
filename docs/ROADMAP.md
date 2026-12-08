# Roadmap

**Enfoque:** el usuario no programa ni graba. Claude Code investiga cada web con el explorador,
propone las tools, las genera y las verifica; el usuario solo revisa, pide cambios o tools
nuevas, inicia sesión y aprueba las escrituras. La grabación manual queda como plan B.

## Fase 0: Contexto ✅
- [x] CLAUDE.md, documentación de arquitectura, contrato y generador
- [x] Estructura, `pyproject.toml`, `.gitignore`, `.claude/settings.json`
- [x] Plantilla `sites/_template.py`

## Fase 1: Núcleo ✅
- [x] `mcp_maker/runtime.py`: `create_server(modules, prefix_tools=True) -> FastMCP`, autocontenido
      (el exportador de la Fase 5 lo copia tal cual)
- [x] `mcp_maker/server.py`: carga de `sites/` y servidor MCP por stdio
- [x] `mcp_maker/login.py`: login manual en el perfil de la web
- [x] `mcp_maker/recorder.py`: grabación manual (plan B), con capturas saneadas
- [x] Bloqueo propio del perfil (en Windows Chromium permite abrirlo dos veces)

## Fase 2: Robustez ✅
- [x] `mcp_maker/doctor.py` (SMOKE_TESTS; `OK` / `SESION` / `VACIO` / `ROTA` / `INVALIDO`)
- [x] Rate limiting por web, anotaciones `readOnlyHint`/`destructiveHint`, logs a stderr,
      errores legibles sin el "Call log" de Playwright
- [x] Tests del runtime, grabador, doctor y de extremo a extremo con Chromium

## Fase 3: Generación autónoma
- [x] `mcp_maker/explorer.py`: servidor MCP con el que Claude Code navega la web con el perfil
      del usuario (snapshot con referencias, clic, escribir, peticiones de red, GET de prueba);
      bloquea las escrituras hasta `allow_mutations` y avisa de captchas
- [x] `mcp_maker/call.py`: ejecutar una función de lectura del módulo para verificarla
- [x] `.mcp.json` con el explorador y el servidor principal
- [x] `docs/GENERADOR.md` reescrito: reconocimiento → propuesta → revisión del usuario →
      investigación → módulo → verificación → informe
- [x] Comandos `/new-site`, `/add-tool` y `/fix-site`
- [x] **API primero** (fase 0 de `GENERADOR.md`): si la web tiene API oficial, pública y gratuita,
      el módulo se hace con la API (`BROWSER = False`: sin Chromium ni perfil, plantilla
      `sites/_template_api.py`); claves de API en `.env`, que cargan el servidor, `call` y el
      doctor
- [ ] Preautorizar en `.claude/settings.json` las tools de solo navegación del explorador y
      `doctor`/`call` (decisión del usuario; `allow_mutations` siempre con confirmación)
- [ ] **Primera web real de extremo a extremo** en el PC del usuario con `/new-site`
      (← siguiente paso) y ajustar el explorador y el procedimiento con lo aprendido
  - 2026-12-08, Letterboxd: catálogo aprobado (8 lecturas + 3 escrituras), pero Cloudflare
    muestra su verificación anti-bot al Chromium del proyecto en búsqueda, reseñas, `/films/`
    filtrado y `/s/*` (escrituras). Sin módulo: pendiente decidir entre módulo parcial de solo
    lectura (fichas y perfiles públicos, `HEADLESS = False`), no compatible o reintentar más tarde.
    Decisión: aparcada; la primera web será Open Library (API pública y gratuita)
  - [x] Lo aprendido: el explorador detecta el reto de Cloudflare por la marca del HTML
        (`_cf_chl_opt`, independiente del idioma) y `launch_context` distingue "falta
        Chromium" de "perfil en uso"
- [ ] Mejoras pendientes tras el intento con Letterboxd:
  - [ ] Chequeo antibot temprano en la fase 1 (probar 2-3 rutas clave antes de proponer)
  - [ ] Limitar y espaciar las peticiones de prueba del explorador (`fetch_get`)
  - [x] Estado `ANTIBOT` uniforme (rama `antibot-humano`): `CHALLENGE_REQUIRED`,
        `runtime.pass_challenge` y estado `ANTIBOT` en el doctor
  - [x] Modo "verificación a mano" (rama `antibot-humano`): el usuario resuelve el reto en la
        ventana o con `login`; `runtime.browser_fetch` y `fetch_get(via_browser=True)` piden
        desde la página; modo sigiloso (`MCP_STEALTH`, `MCP_BROWSER_CHANNEL`). La regla 7 queda
        relajada solo en esa rama, que no se fusiona en `main`. Probado con Letterboxd
        (ver abajo)
  - [x] 2026-12-08, Letterboxd en la rama `antibot-humano` (`site/letterboxd`):
        `sites/letterboxd.py` con 11 tools (8 lecturas + 3 escrituras). Con el modo sigiloso
        y ventana visible (`HEADLESS = False`) las rutas que antes daban el reto cargan; sin
        ventana Cloudflare sigue pidiendo verificación. Lecturas del HTML con extractores JS
        fijos (`DOMParser`) dentro de la pestaña; escrituras por la API interna `/api/v0` de la
        web con `X-CSRF-TOKEN`. Doctor 9 OK; escrituras probadas en la cuenta del usuario con
        su permiso y deshechas
  - Lo aprendido con Letterboxd: las rutas de escritura no se ven en el tráfico si el botón
    es un componente React (el explorador no registra nada al pulsarlo); se sacaron de los
    bundles JS estáticos y de los formularios de la página, sin enviar nada. Los formularios
    HTML de la página pueden estar obsoletos (`/s/save-diary-entry` → 404)
  - [ ] Avisar al arrancar el explorador si falta Chromium

## 🏁 Versión 1.0
La 1.0 queda cerrada cuando las fases 0 a 3 estén completas: al menos una web real generada con
`/new-site`, verificada con el doctor y usada desde Claude Code en el PC del usuario.

## Fase 4: Servidor en una máquina virtual (siguiente paso tras la 1.0)
Objetivo: que Chromium, los perfiles con las sesiones y el servidor de tools vivan en una VM
local, aislados del Windows del usuario, siempre disponibles y sin abrir ventanas en su
escritorio; los clientes (Claude Code en el PC u otros equipos) se conectan por red.

- [ ] Transporte HTTP en el servidor principal: `python -m mcp_maker.server --http [--host H]
      [--port P]` con FastMCP `streamable-http`; stdio sigue siendo el modo por defecto
- [ ] **Autenticación obligatoria** en modo HTTP: token en `MCP_MAKER_TOKEN` (cabecera
      `Authorization: Bearer`); el servidor se niega a arrancar sin token y por defecto solo
      escucha en `127.0.0.1` (exponerlo en otra interfaz exige indicarlo de forma explícita)
- [ ] Todo dentro de la VM (repositorio, `.venv`, Claude Code, `profiles/`, `captures/`): la
      generación con `/new-site` se hace en la VM y desde fuera solo se expone el servidor de
      tools
- [ ] Guía `docs/VM.md`: VM con Hyper-V (Windows Pro) o VirtualBox, red privada solo entre el PC
      y la VM (nunca expuesta a la LAN ni a internet), instalación, login en las webs desde la
      consola de la VM o escritorio remoto, arranque automático del servidor
- [ ] Conectar clientes: Claude Code con `claude mcp add --transport http mcp-maker
      http://<ip-vm>:<puerto>/mcp --header "Authorization: Bearer ..."`; investigar la opción
      para Claude Desktop (puente stdio→HTTP), cuyos conectores remotos esperan URLs públicas
- [ ] Recomendar VM local y no en la nube: con IP de centro de datos muchas webs muestran
      captchas (regla 7) y las sesiones dejarían de estar en el PC del usuario
- [ ] Tests: el servidor HTTP rechaza peticiones sin token o con token incorrecto y lista las
      mismas tools que en stdio

## Fase 5: Exportar servidores independientes
Objetivo: convertir `sites/<site>.py` en un servidor MCP propio que funcione fuera del repo
(otro PC, otra carpeta, compartirlo) sin instalar MCP-MAKER.

- [ ] `mcp_maker/export.py`: `python -m mcp_maker.export <site> [--out DIR]` genera `exports/<site>/`
- [ ] Contenido del export:
  - `server.py` autocontenido: copia de `runtime.py` + el módulo de la web, con una cabecera
    que indique la versión de MCP-MAKER y la fecha de exportación
  - `login.py` propio para iniciar sesión en el perfil del servidor exportado
  - `pyproject.toml` solo con `mcp` (`<2`, mismas cotas que el principal) y `playwright`
  - `README.md` con instalación (Windows) y registro en Claude Code / Claude Desktop
- [ ] Tools **sin prefijo** de web (`search_film`, no `letterboxd__search_film`): el cliente ya
      añade el nombre del servidor (`mcp__letterboxd__search_film`), así que el prefijo sobra
- [ ] Ruta del perfil configurable con `MCP_PROFILE_DIR` (por defecto, `profile/` junto al
      servidor); el export no depende de `profiles/` del repo
- [ ] El export mantiene las reglas del runtime: anotaciones `readOnlyHint`/`destructiveHint`,
      rate limiting, logs a stderr y ningún secreto
- [ ] Test: el servidor exportado arranca y lista las mismas tools que el principal (sin prefijo)
- [ ] (Opcional) Empaquetar como extensión `.mcpb` para Claude Desktop. Antes hay que investigar
      cómo resolver la descarga de Chromium que Playwright necesita aparte

## Ideas (sin priorizar)
- Auxiliares comunes para webs sin JSON (extracción del DOM)
- Varias cuentas por web (`profiles/<site>-<cuenta>`)
