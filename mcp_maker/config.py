"""Configuración local del usuario: qué webs y tools se cargan, sus permisos y sus ajustes.

Vive en `config.toml` en la raíz (o en `MCP_MAKER_HOME`), que está en `.gitignore`: es de cada
usuario y nunca se sube. Si no existe, todo funciona con los valores por defecto:

- Todas las webs y tools activas.
- Lecturas sin confirmación (`auto`); escrituras con confirmación del usuario (`ask`).
- Un permiso `auto` para una escritura solo vale mientras el módulo sea el que el usuario
  aprobó (`reviewed`, huella SHA-256 de `sites/<site>.py`). Si el módulo cambia, vuelve a `ask`
  hasta que el usuario lo apruebe otra vez.

Formato (ver `config.example.toml`):

    [defaults]
    writes = "ask"                 # permiso por defecto de las escrituras: off | ask | auto

    [sites.letterboxd]
    enabled = true                 # false: la web no se carga (no ocupa contexto del agente)
    disabled_tools = ["get_diary"] # tools que no se registran
    writes = "ask"                 # permiso de las escrituras de esta web
    reviewed = "3f2a9c..."         # huella del módulo aprobada para los permisos `auto`

    [sites.letterboxd.permissions] # permiso por tool (gana a `writes`)
    rate_film = "auto"

    [sites.letterboxd.settings]    # valores para los SETTINGS que declara el módulo
    language = "es"

Este archivo no guarda secretos: las claves de API van en `.env`.
Lo edita `python -m mcp_maker.tools` (ver `mcp_maker/tools.py`) o el usuario a mano.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import time
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType
from typing import Any

from mcp_maker import paths
from mcp_maker.runtime import PERMISSIONS, SETTING_TYPES, ToolPolicy

log = logging.getLogger("mcp_maker")

CONFIG_FILE = "config.toml"
DEFAULT_WRITES = "ask"
_SITE_KEYS = {"enabled", "disabled_tools", "writes", "reviewed", "permissions", "settings"}


class ConfigError(ValueError):
    """La configuración no se puede leer o tiene valores no válidos."""


def config_path() -> Path:
    return paths.ROOT / CONFIG_FILE


def audit_path() -> Path:
    return paths.LOGS_DIR / "audit.jsonl"


def fingerprint(module: ModuleType) -> str | None:
    """Huella del código del módulo (12 primeros hex de SHA-256 del archivo), o None si no tiene."""
    file = getattr(module, "__file__", None)
    if not file or not Path(file).is_file():
        return None
    return hashlib.sha256(Path(file).read_bytes()).hexdigest()[:12]


@dataclass
class SiteConfig:
    enabled: bool = True
    disabled_tools: list[str] = field(default_factory=list)
    writes: str | None = None
    reviewed: str | None = None
    permissions: dict[str, str] = field(default_factory=dict)
    settings: dict[str, Any] = field(default_factory=dict)

    def is_empty(self) -> bool:
        return self == SiteConfig()


@dataclass
class Config:
    writes: str = DEFAULT_WRITES
    sites: dict[str, SiteConfig] = field(default_factory=dict)

    def site(self, site: str) -> SiteConfig:
        return self.sites.get(site) or SiteConfig()

    def edit(self, site: str) -> SiteConfig:
        """SiteConfig modificable (la crea si no existe)."""
        paths.check_site(site)
        return self.sites.setdefault(site, SiteConfig())

    # ----------------------------------------------------------------- decisiones

    def site_enabled(self, site: str) -> bool:
        return self.site(site).enabled

    def configured_permission(self, site: str, function: str, writes: bool) -> str:
        """Permiso escrito en la configuración, sin comprobar la huella."""
        sc = self.site(site)
        if function in sc.permissions:
            return sc.permissions[function]
        if writes:
            return sc.writes or self.writes
        return "auto"

    def permission(self, site: str, function: str, writes: bool,
                   current_fingerprint: str | None) -> str:
        """Permiso efectivo: un `auto` de escritura exige que el módulo sea el aprobado."""
        perm = self.configured_permission(site, function, writes)
        if perm == "auto" and writes:
            reviewed = self.site(site).reviewed
            if not reviewed or reviewed != current_fingerprint:
                return "ask"
        return perm


def _check_permission(value: Any, where: str) -> str:
    if value not in PERMISSIONS:
        raise ConfigError(f"{where}: permiso {value!r} no válido (usa off, ask o auto)")
    return value


def parse(data: dict[str, Any]) -> Config:
    """Convierte el TOML leído en Config, validando tipos y valores. Lanza ConfigError."""
    unknown = set(data) - {"defaults", "sites"}
    if unknown:
        raise ConfigError(f"secciones desconocidas: {', '.join(sorted(unknown))}")
    defaults = data.get("defaults", {})
    if not isinstance(defaults, dict) or set(defaults) - {"writes"}:
        raise ConfigError("[defaults] solo admite 'writes'")
    cfg = Config(writes=_check_permission(defaults.get("writes", DEFAULT_WRITES), "[defaults] writes"))
    sites = data.get("sites", {})
    if not isinstance(sites, dict):
        raise ConfigError("[sites] debe ser una tabla")
    for site, raw in sites.items():
        where = f"[sites.{site}]"
        try:
            paths.check_site(site)
        except ValueError as e:
            raise ConfigError(f"{where}: {e}") from None
        if not isinstance(raw, dict):
            raise ConfigError(f"{where} debe ser una tabla")
        if extra := set(raw) - _SITE_KEYS:
            raise ConfigError(f"{where}: claves desconocidas: {', '.join(sorted(extra))}")
        sc = SiteConfig()
        if "enabled" in raw:
            if not isinstance(raw["enabled"], bool):
                raise ConfigError(f"{where} enabled debe ser true o false")
            sc.enabled = raw["enabled"]
        tools = raw.get("disabled_tools", [])
        if not isinstance(tools, list) or not all(isinstance(t, str) for t in tools):
            raise ConfigError(f"{where} disabled_tools debe ser una lista de nombres")
        sc.disabled_tools = list(tools)
        if "writes" in raw:
            sc.writes = _check_permission(raw["writes"], f"{where} writes")
        if "reviewed" in raw:
            if not isinstance(raw["reviewed"], str):
                raise ConfigError(f"{where} reviewed debe ser texto")
            sc.reviewed = raw["reviewed"]
        perms = raw.get("permissions", {})
        if not isinstance(perms, dict):
            raise ConfigError(f"{where}.permissions debe ser una tabla")
        sc.permissions = {k: _check_permission(v, f"{where}.permissions {k}") for k, v in perms.items()}
        settings = raw.get("settings", {})
        if not isinstance(settings, dict) or not all(isinstance(v, SETTING_TYPES) for v in settings.values()):
            raise ConfigError(f"{where}.settings solo admite texto, números y true/false")
        sc.settings = dict(settings)
        cfg.sites[site] = sc
    return cfg


def load(path: Path | None = None) -> Config:
    """Lee la configuración. Si no existe, devuelve los valores por defecto. Lanza ConfigError."""
    path = path or config_path()
    if not path.is_file():
        return Config()
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as e:
        raise ConfigError(f"no se pudo leer {path.name}: {e}") from None
    return parse(data)


# --------------------------------------------------------------------------- escritura


def _toml_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)  # cadena básica de TOML válida
    if isinstance(value, list):
        return "[" + ", ".join(_toml_value(v) for v in value) + "]"
    raise TypeError(f"valor no admitido en la configuración: {value!r}")


def _toml_key(key: str) -> str:
    return key if key.replace("_", "").replace("-", "").isalnum() and key.isascii() else json.dumps(key)


def dumps(cfg: Config) -> str:
    """Serializa la configuración en TOML (solo los valores que difieren de los por defecto)."""
    lines = [
        "# Configuración local de MCP-MAKER (no se sube a git). La reescribe",
        "# `python -m mcp_maker.tools`: los comentarios que añadas a mano se pierden.",
        "",
        "[defaults]",
        f"writes = {_toml_value(cfg.writes)}",
    ]
    for site in sorted(cfg.sites):
        sc = cfg.sites[site]
        if sc.is_empty():
            continue
        lines += ["", f"[sites.{site}]"]
        if not sc.enabled:
            lines.append("enabled = false")
        if sc.disabled_tools:
            lines.append(f"disabled_tools = {_toml_value(sorted(set(sc.disabled_tools)))}")
        if sc.writes:
            lines.append(f"writes = {_toml_value(sc.writes)}")
        if sc.reviewed:
            lines.append(f"reviewed = {_toml_value(sc.reviewed)}")
        for table in ("permissions", "settings"):
            values = getattr(sc, table)
            if values:
                lines += ["", f"[sites.{site}.{table}]"]
                lines += [f"{_toml_key(k)} = {_toml_value(v)}" for k, v in sorted(values.items())]
    return "\n".join(lines) + "\n"


def save(cfg: Config, path: Path | None = None) -> Path:
    path = path or config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(dumps(cfg), encoding="utf-8")
    os.replace(tmp, path)
    return path


# --------------------------------------------------------------------------- política


class ConfigPolicy(ToolPolicy):
    """`ToolPolicy` del servidor principal: aplica `config.toml` y guarda la auditoría.

    El registro (`logs/audit.jsonl`, ignorado por git) guarda qué tool se llamó, cuándo, con
    qué permiso y cómo acabó, y los NOMBRES de los argumentos, nunca sus valores.
    """

    def __init__(self, cfg: Config, modules: list[ModuleType] | None = None,
                 audit_file: Path | None = None):
        self.cfg = cfg
        self._fingerprints = {m.SITE: fingerprint(m) for m in modules or []}
        self._audit_file = audit_file

    def enabled(self, site: str, function: str, writes: bool) -> bool:
        return self.cfg.site_enabled(site) and function not in self.cfg.site(site).disabled_tools

    def permission(self, site: str, function: str, writes: bool) -> str:
        perm = self.cfg.permission(site, function, writes, self._fingerprints.get(site))
        if perm != self.cfg.configured_permission(site, function, writes):
            log.warning("%s__%s: el módulo ha cambiado desde que se aprobó; pedirá confirmación "
                        "hasta que lo apruebes de nuevo (python -m mcp_maker.tools review %s)",
                        site, function, site)
        return perm

    def settings(self, site: str) -> dict[str, Any]:
        return self.cfg.site(site).settings

    def allow_hint(self, site: str, function: str) -> str:
        return f"python -m mcp_maker.tools permission {site} {function} auto"

    def audit(self, event: dict[str, Any]) -> None:
        if self._audit_file is None:
            return
        self._audit_file.parent.mkdir(parents=True, exist_ok=True)
        with open(self._audit_file, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(event, ensure_ascii=False) + "\n")


class SettingsPolicy(ToolPolicy):
    """Solo aplica los ajustes de `config.toml` (para `call` y el doctor, que verifican el
    módulo entero aunque el usuario haya desactivado alguna web o tool)."""

    def __init__(self, cfg: Config):
        self.cfg = cfg

    def settings(self, site: str) -> dict[str, Any]:
        return self.cfg.site(site).settings


def load_or_default() -> Config:
    """Como `load`, pero si la configuración no es válida avisa en stderr y usa la por defecto
    (escrituras con confirmación), para que un error de edición no deje sin servicio."""
    try:
        return load()
    except ConfigError as e:
        log.error("se ignora %s: %s. Se usan los valores por defecto (escrituras con "
                  "confirmación). Revísalo con: python -m mcp_maker.tools list", CONFIG_FILE, e)
        return Config()


def read_audit(limit: int = 20, path: Path | None = None) -> list[dict[str, Any]]:
    """Últimos `limit` eventos del registro de auditoría (el más reciente al final)."""
    path = path or audit_path()
    if not path.is_file():
        return []
    events = []
    for line in path.read_text(encoding="utf-8").splitlines()[-limit:]:
        try:
            events.append(json.loads(line))
        except ValueError:
            continue
    return events


def format_ts(ts: float) -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts))
