# MCP-MAKER

Convierte las webs que uses en **herramientas MCP locales** para tus agentes (Claude Code,
Claude Desktop…), sin pasar por servicios de terceros.

1. Grabas en el navegador las tareas que quieres automatizar (buscar, añadir a una lista…).
2. Claude Code genera un módulo Python con una función por tarea.
3. Un servidor MCP local expone esas funciones como tools, usando tu propia sesión del navegador,
   que nunca sale de tu PC.

> **Estado:** en fase inicial. Hay documentación y estructura; la implementación empieza en la
> Fase 1 de [docs/ROADMAP.md](docs/ROADMAP.md).

## Instalación (prevista, Windows)

```powershell
git clone https://github.com/Scarlata0/MCP-MAKER.git
cd MCP-MAKER
python -m venv .venv
.venv\Scripts\activate
pip install -e ".[dev]"
playwright install chromium
```

## Uso (previsto)

```powershell
python -m mcp_maker.recorder letterboxd https://letterboxd.com   # grabar tareas
# → pedir a Claude Code: "genera el módulo de letterboxd"
python -m mcp_maker.doctor letterboxd                            # comprobar
claude mcp add mcp-maker -- C:\ruta\MCP-MAKER\.venv\Scripts\python.exe -m mcp_maker.server
```

## Seguridad

- Los perfiles de navegador (`profiles/`) y las capturas (`captures/`) están en `.gitignore`:
  contienen tu sesión y tus datos. No los subas nunca.
- El servidor solo ejecuta funciones escritas y revisadas; las que modifican datos se marcan
  como destructivas.
- No está pensado para banca ni pagos, ni para saltarse captchas o protecciones antibot.
- Automatizar una web puede ir contra sus términos de uso: úsalo a escala personal y con
  moderación.

## Documentación

- [CLAUDE.md](CLAUDE.md): contexto y reglas para Claude Code
- [docs/ARQUITECTURA.md](docs/ARQUITECTURA.md)
- [docs/CONTRATO_SITES.md](docs/CONTRATO_SITES.md)
- [docs/GENERADOR.md](docs/GENERADOR.md)
- [docs/ROADMAP.md](docs/ROADMAP.md)
