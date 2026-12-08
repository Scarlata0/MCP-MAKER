# Servidor en una máquina virtual (Fase 4)

Objetivo: Chromium, los perfiles con tus sesiones y el servidor de tools viven en una VM de tu
PC, aislados de Windows, siempre encendidos y sin abrir ventanas en tu escritorio. Claude Code
(en el PC u otro equipo) se conecta por red al servidor, que exige un token en cada petición.

```
 Windows (tu PC)                                 VM Linux (red privada solo PC ↔ VM)
 ┌───────────────────────────┐   HTTP + token    ┌──────────────────────────────────────┐
 │ Claude Code / Desktop      │ ────────────────► │ python -m mcp_maker.server --http     │
 │ (Desktop: mcp_maker.bridge)│ ◄──────────────── │ sites/, profiles/, config.toml, logs/ │
 └───────────────────────────┘                   └──────────────────────────────────────┘
```

**Usa una VM local, no un servidor en la nube.** Con IP de centro de datos muchas webs muestran
captchas (regla 7) y tus sesiones dejarían de estar en tu PC.

## 1. Crear la VM

- **Hyper-V** (Windows Pro/Enterprise) o **VirtualBox** (cualquier Windows).
- Ubuntu Server 24.04 LTS (o Debian 12), 2 CPU, 4 GB de RAM y 20 GB de disco.
- **Red:**
  - Hyper-V: un conmutador **interno** (solo PC ↔ VM) para el servidor de tools, más el
    *Default Switch* para que la VM salga a internet.
  - VirtualBox: un adaptador **solo-anfitrión** (`192.168.56.0/24`) más uno **NAT**.
  - Nunca uses un adaptador puente: expondría el servidor a tu LAN.
- Anota la IP de la VM en la red privada (`ip -4 addr`), p. ej. `192.168.56.10`.

## 2. Instalar MCP-MAKER dentro de la VM

```bash
sudo apt update && sudo apt install -y git python3-venv
git clone https://github.com/Scarlata0/MCP-MAKER.git && cd MCP-MAKER
python3 -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
playwright install --with-deps chromium
```

Todo se hace dentro de la VM: el repositorio, `.venv`, `profiles/`, `captures/`, `config.toml`
y, si quieres generar webs nuevas, también Claude Code (`/new-site` se ejecuta en la VM). Desde
fuera solo se usa el servidor de tools.

## 3. Token

```bash
python -m mcp_maker.server --new-token
```

Copia el resultado en el `.env` del proyecto **en la VM**:

```
MCP_MAKER_TOKEN=<token>
```

Sin token, o con uno de menos de 32 caracteres, el servidor no arranca en modo HTTP. No lo
pegues en chats ni en archivos que se suban a git.

## 4. Iniciar sesión en las webs

El login abre un navegador visible, así que necesita escritorio:

- **Opción sencilla:** instala un escritorio ligero en la VM (`sudo apt install -y xfce4`) y
  usa la consola de Hyper-V/VirtualBox para ejecutar `python -m mcp_maker.login <web> <url>`.
- **Escritorio remoto:** `xrdp` (`sudo apt install -y xrdp`) y "Conexión a Escritorio remoto"
  desde Windows a la IP privada.

Haz el login antes de arrancar el servidor, o para el servidor mientras: un perfil solo lo
puede abrir un proceso a la vez.

## 5. Arrancar el servidor

Prueba a mano, escuchando en la IP privada (no en `0.0.0.0`):

```bash
python -m mcp_maker.server --http --host 192.168.56.10 --port 8765
```

Para que arranque solo, crea `/etc/systemd/system/mcp-maker.service` (cambia el usuario y las
rutas):

```ini
[Unit]
Description=MCP-MAKER (servidor de tools)
After=network-online.target

[Service]
User=usuario
WorkingDirectory=/home/usuario/MCP-MAKER
ExecStart=/home/usuario/MCP-MAKER/.venv/bin/python -m mcp_maker.server --http --host 192.168.56.10 --port 8765
Restart=on-failure

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload && sudo systemctl enable --now mcp-maker
journalctl -u mcp-maker -f     # logs
```

Opcional: limita el puerto a la red privada con el cortafuegos (`sudo ufw allow from
192.168.56.0/24 to any port 8765`).

## 6. Conectar los clientes

**Claude Code** (en Windows), sin escribir el token en un comando que quede en el historial.
En PowerShell:

```powershell
$env:MCP_MAKER_TOKEN = Read-Host "Token"
claude mcp add --scope user --transport http mcp-maker http://192.168.56.10:8765/mcp --header "Authorization: Bearer $env:MCP_MAKER_TOKEN"
```

**Claude Desktop** solo lanza servidores locales: usa el puente stdio → HTTP del proyecto,
instalado también en Windows (sigue el README). Pon el token en el `.env` del proyecto en
Windows y en `%APPDATA%\Claude\claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "mcp-maker": {
      "command": "C:\\ruta\\MCP-MAKER\\.venv\\Scripts\\python.exe",
      "args": ["-m", "mcp_maker.bridge", "http://192.168.56.10:8765/mcp"],
      "cwd": "C:\\ruta\\MCP-MAKER"
    }
  }
}
```

El puente reenvía las tools y las confirmaciones de las escrituras. Si Claude Desktop no las
muestra, las escrituras con permiso `ask` se rechazan: nunca se aprueban solas.

## Seguridad

- El token va en **todas** las peticiones (`Authorization: Bearer`); sin él, 401.
- Por defecto el servidor solo escucha en `127.0.0.1`. Otra interfaz hay que pedirla con
  `--host`, y debe ser la IP de la red privada.
- En otra interfaz se desactiva la protección de FastMCP contra *DNS rebinding* (los clientes
  llegan con la IP de la VM como `Host`). Protege el token, que es lo que la sustituye.
- El servidor es HTTP sin cifrar: úsalo solo en la red privada PC ↔ VM. Para cualquier otra red
  haría falta TLS (proxy inverso), y no está previsto.
- Lo demás no cambia: permisos `ask` para escrituras, auditoría en `logs/audit.jsonl` de la VM y
  `config.toml` de la VM (edítalo en la VM con `python -m mcp_maker.tools`).
