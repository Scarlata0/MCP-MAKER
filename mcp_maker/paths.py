"""Rutas del proyecto y validación del id de web.

`MCP_MAKER_HOME` permite usar otra carpeta raíz (por defecto, la raíz del repositorio) para
`profiles/`, `captures/`, `logs/` y `config.toml`.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

ROOT = Path(os.environ.get("MCP_MAKER_HOME") or Path(__file__).resolve().parents[1])
PROFILES_DIR = ROOT / "profiles"
CAPTURES_DIR = ROOT / "captures"
LOGS_DIR = ROOT / "logs"

SITE_RE = re.compile(r"^[a-z0-9][a-z0-9_]{0,40}$")


def load_env(path: Path | None = None) -> bool:
    """Carga las variables de `.env` (claves de API) sin sobrescribir las que ya existan.

    `.env` está en .gitignore y Claude Code tiene prohibido leerlo: las claves las escribe el
    usuario y los módulos las leen con `os.environ` en tiempo de ejecución.
    """
    from dotenv import load_dotenv

    env_file = path or ROOT / ".env"
    return env_file.is_file() and load_dotenv(env_file, override=False)


def check_site(site: str) -> str:
    """Valida el id de la web (minúsculas ASCII, dígitos y `_`); evita rutas raras."""
    if not SITE_RE.match(site):
        raise ValueError(
            f"id de web no válido: {site!r} (usa minúsculas ASCII, dígitos y '_', p. ej. 'letterboxd')"
        )
    return site


def profile_dir(site: str) -> Path:
    """Carpeta del perfil persistente de Chromium de una web: profiles/<site>/."""
    return PROFILES_DIR / check_site(site)


def captures_dir(site: str) -> Path:
    """Carpeta de capturas de una web: captures/<site>/."""
    return CAPTURES_DIR / check_site(site)
