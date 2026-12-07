# Roadmap

## Fase 0: Contexto ✅
- [x] CLAUDE.md, documentación de arquitectura, contrato y generador
- [x] Estructura, `pyproject.toml`, `.gitignore`, `.claude/settings.json`
- [x] Plantilla `sites/_template.py`

## Fase 1: MVP (una web, 2-3 tareas de lectura)
- [x] `mcp_maker/recorder.py` según el formato de captura del contrato (oculta además valores con
      pinta de contraseña/token en cabeceras, query y cuerpo)
- [x] `mcp_maker/login.py`
- [x] `mcp_maker/runtime.py`: núcleo reutilizable `create_server(modules, prefix_tools=True) -> FastMCP`
      (registro de tools sin `ctx`, contexto persistente perezoso). Debe ser autocontenido
      (sin importar nada más de `mcp_maker`), porque el exportador de la Fase 4 lo copia tal cual
- [x] `mcp_maker/server.py`: carga de `sites/` y llamada a `create_server`
- [ ] Primer módulo real `sites/<web>.py` generado siguiendo `docs/GENERADOR.md`
      ← **siguiente paso**: el usuario elige la web y graba 2-3 tareas en su PC
- [ ] Registrar en Claude Code y probar de extremo a extremo
- [x] Actualizar la sección "Comandos" de CLAUDE.md y el README

## Fase 2: Robustez
- [x] `mcp_maker/doctor.py` (SMOKE_TESTS; distinguir `SESSION_EXPIRED` de función rota, resultado
      vacío y tiempo agotado; avisa de funciones de lectura sin smoke test)
- [x] Rate limiting por web (`MIN_INTERVAL_S`) en el runtime
- [x] Anotaciones `readOnlyHint` / `destructiveHint` según `WRITE_TOOLS`
- [x] Logging a stderr y errores de tool legibles
- [x] Tests con pytest del runtime (carga de módulos, esquema sin `ctx`, nombres válidos), del
      grabador y de extremo a extremo con Chromium contra un servidor HTTP local

## Fase 3: Automatizar la generación
- [ ] Comando de Claude Code `/new-site <site> <url>` que encadene grabar → generar → doctor
- [ ] Flujo de reparación: doctor falla → regrabar tarea → actualizar función

## Fase 4: Exportar servidores independientes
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
