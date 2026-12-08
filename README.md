# MCP-MAKER

Convierte las webs que uses en **herramientas MCP locales** para tus agentes (Claude Code,
Claude Desktop…), sin pasar por servicios de terceros.

1. Le dices a Claude Code qué web quieres (`/new-site https://letterboxd.com`).
2. Claude Code **investiga la web él solo** y te **propone** qué herramientas crear (buscar
   películas, ver una ficha, tu watchlist…). Si la web tiene una API pública y gratuita, lo
   hace todo con la API; si no, la recorre con un navegador.
3. Tú revisas la propuesta y pides cambios. Claude Code escribe el módulo y lo verifica.
4. Un servidor MCP local expone esas funciones como tools, usando tu propia sesión del navegador,
   que nunca sale de tu PC.

Tu trabajo es revisar y pedir. Lo único que haces con tus manos es iniciar sesión en la web
(el modelo nunca ve tus contraseñas) y aprobar cuando quiera probar algo que modifica datos.

> **Estado:** el núcleo y la generación autónoma funcionan y tienen tests; falta estrenarlo con
> una web real. Ver [docs/ROADMAP.md](docs/ROADMAP.md).

## Instalación (Windows)

Necesitas Git, Python 3.11 o superior y [Claude Code](https://code.claude.com/docs/en/setup).

```powershell
git clone https://github.com/Scarlata0/MCP-MAKER.git
cd MCP-MAKER
py -3.12 -m venv .venv
.venv\Scripts\activate
pip install -e ".[dev]"
playwright install chromium
```

## Uso

Abre siempre Claude Code desde la carpeta del proyecto **con el entorno virtual activado**:

```powershell
cd C:\ruta\MCP-MAKER
.venv\Scripts\activate
claude
```

La primera vez, Claude Code te preguntará si confías en los servidores MCP del proyecto
(`.mcp.json`): el explorador y el servidor de tools. Acepta.

| Quieres… | Escribe en Claude Code |
|---|---|
| Crear las tools de una web nueva | `/new-site https://letterboxd.com` (puedes añadir notas: "me interesa mi watchlist") |
| Añadir algo a una web que ya tienes | `/add-tool letterboxd puntuar películas` |
| Arreglar una web que ha dejado de ir | `/fix-site letterboxd` |

Si la web necesita cuenta, Claude Code te pedirá que inicies sesión con:

```powershell
python -m mcp_maker.login letterboxd https://letterboxd.com/sign-in/
```

Se abre el navegador: inicia sesión normalmente y pulsa Enter en la consola.

Si la API de una web pide una clave (gratuita), Claude Code te dirá cómo conseguirla. Cópiala
en un archivo `.env` en la carpeta del proyecto (usa `.env.example` como modelo), nunca en el
chat. `.env` no se sube a GitHub y Claude Code no puede leerlo.

Las tools aparecen como `<web>__<función>` (p. ej. `letterboxd__search_films`). Tras crear o
cambiar tools, reinicia Claude Code para que las cargue.

### Adaptarlo a ti: qué tools cargar, permisos y ajustes

Por defecto se cargan todas las webs y tools, las lecturas se ejecutan sin preguntar y **cada
escritura te pide confirmación** en Claude Code antes de ejecutarse. Puedes cambiarlo:

```powershell
python -m mcp_maker.tools list                                  # qué hay y con qué permiso
python -m mcp_maker.tools disable openlibrary trending_books    # quitar una tool que no usas
python -m mcp_maker.tools disable openlibrary                   # quitar una web entera
python -m mcp_maker.tools permission letterboxd rate_film auto  # no preguntar para esa escritura
python -m mcp_maker.tools settings letterboxd language=es       # ajustes de la web, si tiene
python -m mcp_maker.tools log                                   # últimas llamadas a tools
```

- Lo que desactivas no se carga, así que no gasta contexto del agente.
- `auto` en una escritura solo vale para el código que aprobaste: si el módulo de la web cambia,
  vuelve a pedirte confirmación hasta que lo apruebes con `python -m mcp_maker.tools review <web>`.
  Estos dos comandos solo funcionan escritos por ti en la consola, nunca desde Claude Code.
- Todo se guarda en `config.toml` (no se sube a GitHub). Reinicia Claude Code para aplicarlo.

### Usar las tools fuera de esta carpeta

En Claude Code (en cualquier carpeta):

```powershell
claude mcp add --scope user mcp-maker -- C:\ruta\MCP-MAKER\.venv\Scripts\python.exe -m mcp_maker.server
```

En Claude Desktop (`%APPDATA%\Claude\claude_desktop_config.json`):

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

### Servidor en una máquina virtual

Para que el navegador y tus sesiones vivan aislados en una VM de tu PC y Claude Code se conecte
por red (con un token obligatorio), sigue [docs/VM.md](docs/VM.md):

```powershell
python -m mcp_maker.server --new-token                              # en la VM, va a su .env
python -m mcp_maker.server --http --host 192.168.56.10 --port 8765  # en la VM
```

### Exportar una web como servidor independiente

Para usar las tools de una web en otro PC o compartirlas sin instalar MCP-MAKER:

```powershell
python -m mcp_maker.export openlibrary
```

Crea `exports\openlibrary\` con su propio `server.py`, `login.py` y un `README.md` que explica
cómo instalarlo y registrarlo en Claude Code o Claude Desktop. Las tools se llaman sin el
prefijo de la web (`search_books`) y la sesión vive en `profile/` dentro de esa carpeta. Es una
copia congelada: si mejoras el módulo, vuelve a exportarlo con `--force` (conserva `profile/`,
`.env` y `config.toml`).

### Comprobar que todo sigue funcionando

```powershell
python -m mcp_maker.doctor letterboxd
```

Marca cada función como `OK`, `SESION` (inicia sesión otra vez), `VACIO` o `ROTA` (usa
`/fix-site`). Nunca ejecuta funciones que modifican datos.

### Plan B: grabar a mano

Si el explorador no consigue reproducir una tarea, puedes grabarla tú y Claude Code usará esa
grabación: `python -m mcp_maker.recorder letterboxd https://letterboxd.com`.

## Seguridad

- Los perfiles de navegador (`profiles/`) y las capturas (`captures/`) están en `.gitignore`:
  contienen tu sesión y tus datos. No los subas nunca.
- El servidor solo ejecuta funciones escritas y revisadas; las que modifican datos se marcan
  como destructivas y te piden confirmación (salvo que tú digas lo contrario).
- Cada llamada a una tool queda anotada en `logs/audit.jsonl` (sin los valores de los
  argumentos), para que puedas revisar qué ha hecho el agente.
- Mientras explora, el explorador bloquea cualquier petición que pueda modificar datos hasta
  que tú lo apruebes. Si aparece un captcha, espera a que lo resuelvas tú en la ventana.
- **Webs con antibot (p. ej. Cloudflare):** los retos que aparezcan los resuelves tú (en la
  ventana o con `python -m mcp_maker.login <site>`); nunca se resuelven solos. Para webs que
  los muestran a todo navegador automatizado hay un modo sigiloso opcional: añade
  `MCP_STEALTH=1` a tu `.env` (sin marcas de automatización y con el user-agent de Chrome
  normal). Úsalo solo a escala personal.
- No está pensado para banca ni pagos.
- Automatizar una web puede ir contra sus términos de uso: úsalo a escala personal y con
  moderación.

## Documentación

- [CLAUDE.md](CLAUDE.md): contexto y reglas para Claude Code
- [docs/ARQUITECTURA.md](docs/ARQUITECTURA.md)
- [docs/CONTRATO_SITES.md](docs/CONTRATO_SITES.md)
- [docs/GENERADOR.md](docs/GENERADOR.md)
- [docs/ROADMAP.md](docs/ROADMAP.md)
