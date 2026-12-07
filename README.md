# MCP-MAKER

Convierte las webs que uses en **herramientas MCP locales** para tus agentes (Claude Code,
Claude Desktop…), sin pasar por servicios de terceros.

1. Grabas en el navegador las tareas que quieres automatizar (buscar, añadir a una lista…).
2. Claude Code genera un módulo Python con una función por tarea.
3. Un servidor MCP local expone esas funciones como tools, usando tu propia sesión del navegador,
   que nunca sale de tu PC.

> **Estado:** Fase 1 casi terminada: grabador, login y servidor MCP funcionan; falta el primer
> módulo de una web real. Ver [docs/ROADMAP.md](docs/ROADMAP.md).

## Instalación (Windows)

```powershell
git clone https://github.com/Scarlata0/MCP-MAKER.git
cd MCP-MAKER
python -m venv .venv
.venv\Scripts\activate
pip install -e ".[dev]"
playwright install chromium
```

## Uso

1. **Graba las tareas** que quieres automatizar. Se abre Chromium con un perfil propio para esa
   web (`profiles/<web>/`). En la consola escribes el nombre de la tarea (`search_film`) y luego
   la haces en el navegador; `fin` termina.

   ```powershell
   python -m mcp_maker.recorder letterboxd https://letterboxd.com
   ```

   Si la web necesita cuenta, inicia sesión **antes** de grabar (y cada vez que caduque). Las
   capturas ocultan contraseñas y tokens, pero así ni siquiera pasan por ellas:

   ```powershell
   python -m mcp_maker.login letterboxd https://letterboxd.com/sign-in/
   ```

2. **Genera el módulo:** pide a Claude Code *"genera el módulo de letterboxd"*. Seguirá
   [docs/GENERADOR.md](docs/GENERADOR.md) y escribirá `sites/letterboxd.py`.

3. **Registra el servidor** en Claude Code (una sola vez; sirve para todas las webs):

   ```powershell
   claude mcp add mcp-maker -- C:\ruta\MCP-MAKER\.venv\Scripts\python.exe -m mcp_maker.server
   ```

   O en Claude Desktop (`%APPDATA%\Claude\claude_desktop_config.json`):

   ```json
   {
     "mcpServers": {
       "mcp-maker": {
         "command": "C:\\ruta\\MCP-MAKER\\.venv\\Scripts\\python.exe",
         "args": ["-m", "mcp_maker.server"]
       }
     }
   }
   ```

Las tools aparecen como `<web>__<función>` (p. ej. `letterboxd__search_film`). Un perfil solo
lo puede usar un proceso a la vez: cierra el grabador o el login antes de usar el servidor.

Para comprobar que las funciones siguen funcionando (las webs cambian):

```powershell
python -m mcp_maker.doctor letterboxd
```

Marca cada función como `OK`, `SESION` (inicia sesión otra vez), `VACIO` o `ROTA` (regraba esa
tarea y pide a Claude Code que actualice el módulo). Nunca ejecuta funciones que modifican datos.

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
