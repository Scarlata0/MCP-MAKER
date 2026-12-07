# Roadmap

## Fase 0: Contexto ✅
- [x] CLAUDE.md, documentación de arquitectura, contrato y generador
- [x] Estructura, `pyproject.toml`, `.gitignore`, `.claude/settings.json`
- [x] Plantilla `sites/_template.py`

## Fase 1: MVP (una web, 2-3 tareas de lectura)
- [ ] `mcp_maker/recorder.py` según el formato de captura del contrato
- [ ] `mcp_maker/login.py`
- [ ] `mcp_maker/server.py`: carga de `sites/`, registro de tools sin `ctx`, contexto persistente perezoso
- [ ] Primer módulo real `sites/<web>.py` generado siguiendo `docs/GENERADOR.md`
- [ ] Registrar en Claude Code y probar de extremo a extremo
- [ ] Actualizar la sección "Comandos" de CLAUDE.md y el README

## Fase 2: Robustez
- [ ] `mcp_maker/doctor.py` (SMOKE_TESTS; distinguir `SESSION_EXPIRED` de función rota)
- [ ] Rate limiting por web (`MIN_INTERVAL_S`) en el runtime
- [ ] Anotaciones `readOnlyHint` / `destructiveHint` según `WRITE_TOOLS`
- [ ] Logging a stderr y errores de tool legibles
- [ ] Tests con pytest del runtime (carga de módulos, esquema sin `ctx`, nombres válidos)

## Fase 3: Automatizar la generación
- [ ] Comando de Claude Code `/new-site <site> <url>` que encadene grabar → generar → doctor
- [ ] Flujo de reparación: doctor falla → regrabar tarea → actualizar función

## Ideas (sin priorizar)
- Auxiliares comunes para webs sin JSON (extracción del DOM)
- Varias cuentas por web (`profiles/<site>-<cuenta>`)
- Exportar un módulo de web como servidor MCP independiente
