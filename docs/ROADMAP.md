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

## Fase 3: Generación autónoma ✅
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
- [x] **Primera web real de extremo a extremo** en el PC del usuario con `/new-site`
      y ajustar el explorador y el procedimiento con lo aprendido
  - 2026-12-08, Letterboxd: catálogo aprobado (8 lecturas + 3 escrituras), pero Cloudflare
    muestra su verificación anti-bot al Chromium del proyecto en búsqueda, reseñas, `/films/`
    filtrado y `/s/*` (escrituras). Sin módulo: pendiente decidir entre módulo parcial de solo
    lectura (fichas y perfiles públicos, `HEADLESS = False`), no compatible o reintentar más tarde.
    Decisión: aparcada; la primera web será Open Library (API pública y gratuita)
  - [x] 2026-12-08, Open Library: `sites/openlibrary.py` con la API oficial (`BROWSER = False`),
        14 tools de lectura (8 básicas + 6 consultas complejas) y doctor 14 OK (PR #9,
        fusionada)
  - [x] 2026-12-08, usadas desde Claude Code en el PC del usuario ("busca libros parecidos a
        Dune y dime cuáles puedo leer gratis"): Claude Code eligió solo las tools
        `openlibrary__*`. Lo aprendido y corregido:
    - El modelo escribió de memoria un work_id equivocado. Los docstrings de las tools que
      reciben un id dicen ahora de qué tool sale (`search_books`, `search_authors`)
    - `find_similar_books` daba "ciencia ficción premiada" en vez de libros parecidos: los
      temas genéricos (ciencia ficción, premio Hugo...) ya no entran en la búsqueda si hay
      temas concretos, pesan poco y no bastan por sí solos; los temas raros pesan más
    - `find_free_ebooks` buscaba cualquiera de las palabras (Shakespeare para "space viking"):
      ahora exige todas, y si texto y tema juntos no dan nada repite sin el tema
    - "Gratis" no es "dominio público": cada resultado lleva `access` (lectura libre con
      dominio público o licencia abierta, préstamo con cuenta, solo discapacidad lectora)
    - El servidor carga los `sites/` de la rama activa: para usar una web hay que estar en
      una rama que tenga su módulo
  - [x] Lo aprendido: el explorador detecta el reto de Cloudflare por la marca del HTML
        (`_cf_chl_opt`, independiente del idioma) y `launch_context` distingue "falta
        Chromium" de "perfil en uso"
- [ ] Mejoras pendientes tras el intento con Letterboxd:
  - [ ] Chequeo antibot temprano en la fase 1 (probar 2-3 rutas clave antes de proponer)
  - [ ] Limitar y espaciar las peticiones de prueba del explorador (`fetch_get`)
  - [ ] Estado `ANTIBOT` uniforme: auxiliar que detecte el reto en los módulos y el doctor lo
        distinga de `ROTA`
  - [ ] Modo "verificación a mano": para webs con antibot, el usuario hace `login` y resuelve él
        la verificación; las tools navegan con el navegador (no `ctx.request`). Requiere precisar
        la regla 7 ("no eludir de forma automática; el usuario puede resolverlo a mano") si el
        usuario lo aprueba
  - [ ] Avisar al arrancar el explorador si falta Chromium
- [x] `MIN_INTERVAL_S` también entre las peticiones internas de una misma llamada (las tools
      compuestas de Open Library hacían hasta 6 seguidas)

## Adaptación al usuario (ideas de OpenTabs)
Análisis completo en [IDEAS_OPENTABS.md](IDEAS_OPENTABS.md). Objetivo: que el servidor se adapte a
cada usuario sin servicios externos ni tocar el código de las webs.

- [x] `config.toml` local (ignorado por git) y `python -m mcp_maker.tools`: activar y desactivar
      webs y tools; lo desactivado no se registra (ahorra contexto)
- [x] Permisos por tool `off` / `ask` / `auto`; `ask` pide confirmación con la *elicitation* de
      MCP y se niega si el cliente no la admite. Por defecto, escrituras `ask`
- [x] `auto` de escritura ligado a la huella del módulo (`reviewed`); conceder `auto` y `review`
      exigen consola interactiva y están bloqueados al agente en `.claude/settings.json`
- [x] `SETTINGS` por web (contrato) con valores del usuario en `ctx.settings`
- [x] Auditoría en `logs/audit.jsonl` (sin valores de argumentos) y `tools log`
- [ ] Comprobar en el PC del usuario que Claude Code muestra la confirmación (elicitation) de
      una escritura real (la primera web con escrituras)
- [ ] Tool `mcp_maker__status`: webs cargadas, estado de sesión conocido (último
      `SESSION_EXPIRED`) y comando de login, para que el agente sepa qué tiene disponible
- [ ] Recarga en caliente de `sites/` y `config.toml` sin reiniciar Claude Code
      (`remove_tool`/`add_tool` + notificación `tools/list_changed`)
- [ ] (A estudiar) Modo "Chrome del usuario" vía CDP como alternativa a los perfiles aislados:
      solo con un perfil de Chrome dedicado, nunca el principal (ver riesgos en IDEAS_OPENTABS.md)
- [x] El exportador (Fase 5) usa `ToolPolicy` con un `config.toml` propio del servidor exportado

## 🏁 Versión 1.0 ✅ (2026-12-08)
Cerrada con Open Library: generada con `/new-site`, verificada con el doctor y usada desde
Claude Code en el PC del usuario. La condición era que la 1.0 queda cerrada cuando las fases 0 a 3 estén completas: al menos una web real generada con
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

## Fase 5: Exportar servidores independientes ✅ (salvo el `.mcpb` opcional)
Objetivo: convertir `sites/<site>.py` en un servidor MCP propio que funcione fuera del repo
(otro PC, otra carpeta, compartirlo) sin instalar MCP-MAKER.

- [x] `mcp_maker/export.py`: `python -m mcp_maker.export <site> [--out DIR] [--force]` genera
      `exports/<site>/`. Valida el módulo (sin prefijo) y rechaza los que importan `mcp_maker` o
      `sites`. Sin `--force` no toca una carpeta existente; con `--force` solo reescribe los
      archivos generados de un export anterior (marca `.mcp-maker-export`) y nunca `profile/`,
      `.env` ni `config.toml`
- [x] Contenido del export:
  - `mcp_runtime.py` (copia literal de `runtime.py`) + `site_module.py` (copia literal del
    módulo) + `server.py`, con una cabecera que indica la versión de MCP-MAKER y la fecha de
    exportación; carga `.env` con un lector propio (sin `python-dotenv`)
  - `login.py` propio para iniciar sesión en el perfil del servidor exportado (en los módulos
    de API dice que no hace falta)
  - `pyproject.toml` y `requirements.txt` solo con `mcp` (`<2`, mismas cotas que el principal)
    y `playwright`
  - `README.md` con instalación (Windows), login, registro en Claude Code / Claude Desktop,
    lista de tools y aviso de copia congelada; `config.example.toml` y `.gitignore`
- [x] Tools **sin prefijo** de web (`search_film`, no `letterboxd__search_film`): el cliente ya
      añade el nombre del servidor (`mcp__letterboxd__search_film`), así que el prefijo sobra
- [x] Ruta del perfil configurable con `MCP_PROFILE_DIR` (por defecto, `profile/` junto al
      servidor); el export no depende de `profiles/` del repo
- [x] El export mantiene las reglas del runtime: anotaciones `readOnlyHint`/`destructiveHint`,
      rate limiting, logs a stderr y ningún secreto (solo copia los dos archivos de código)
- [x] Política propia: `config.toml` opcional junto al servidor (`disabled_tools`,
      `[defaults] writes`, `[permissions]`, `[settings]`), editado a mano; por defecto lecturas
      `auto` y escrituras `ask`. Sin huella ni auditoría
- [x] Test: el servidor exportado arranca aislado (sin el repo ni `mcp_maker` importables) y
      lista las mismas tools que el principal, sin prefijo y con los mismos esquemas
- [ ] (Opcional) Empaquetar como extensión `.mcpb` para Claude Desktop. Antes hay que investigar
      cómo resolver la descarga de Chromium que Playwright necesita aparte

## Ideas (sin priorizar)
- Auxiliares comunes para webs sin JSON (extracción del DOM)
- Varias cuentas por web (`profiles/<site>-<cuenta>`)
