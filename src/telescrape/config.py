"""Configuration and credential resolution."""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass
from pathlib import Path


class ConfigError(ValueError):
    """Raised for missing or invalid configuration."""


@dataclass(slots=True)
class Settings:
    api_id: int | None = None
    api_hash: str | None = None
    session_path: Path | None = None
    config_path: Path | None = None

    @property
    def complete(self) -> bool:
        return bool(self.api_id and self.api_hash and self.session_path)


def config_dir() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config")
    return Path(base).expanduser() / "telescrape"


def config_path() -> Path:
    override = os.environ.get("TELESCRAPE_CONFIG")
    return Path(override).expanduser() if override else config_dir() / "config.toml"


def data_dir() -> Path:
    base = os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local" / "share")
    return Path(base).expanduser() / "telescrape"


def default_session_path() -> Path:
    return data_dir() / "telescrape.session"


def load_config(path: str | Path | None = None) -> dict:
    path = Path(path).expanduser() if path else config_path()
    if not path.exists():
        return {}
    with path.open("rb") as handle:
        data = tomllib.load(handle)
    return data.get("telegram", data)


def resolve_settings(
    *,
    api_id: int | str | None = None,
    api_hash: str | None = None,
    session: str | Path | None = None,
    path: str | Path | None = None,
) -> Settings:
    """Resolve settings from CLI flags, environment, then config.toml."""
    config_file = Path(path).expanduser() if path else config_path()
    data = load_config(config_file)

    raw_id = (
        api_id
        if api_id not in (None, "")
        else os.environ.get("TELESCRAPE_API_ID")
        or os.environ.get("TELEGRAM_API_ID")
        or data.get("api_id")
    )
    raw_hash = (
        api_hash
        if api_hash not in (None, "")
        else os.environ.get("TELESCRAPE_API_HASH")
        or os.environ.get("TELEGRAM_API_HASH")
        or data.get("api_hash")
    )
    raw_session = (
        session
        if session not in (None, "")
        else os.environ.get("TELESCRAPE_SESSION")
        or data.get("session")
        or default_session_path()
    )

    parsed_id: int | None = None
    if raw_id not in (None, ""):
        try:
            parsed_id = int(raw_id)
        except (TypeError, ValueError) as exc:
            raise ConfigError("Telegram API ID must be a number") from exc
        if parsed_id <= 0:
            raise ConfigError("Telegram API ID must be a positive number")

    return Settings(
        api_id=parsed_id,
        api_hash=str(raw_hash).strip() if raw_hash else None,
        session_path=Path(raw_session).expanduser(),
        config_path=config_file,
    )


def save_config(settings: Settings, *, path: str | Path | None = None) -> Path:
    if not settings.api_id or not settings.api_hash:
        raise ConfigError("cannot save config without api_id and api_hash")
    target = Path(path).expanduser() if path else (settings.config_path or config_path())
    target.parent.mkdir(parents=True, exist_ok=True)
    content = (
        "# TeleScrape credentials - keep this file private.\n"
        "# Create your own app at https://my.telegram.org/apps\n"
        "[telegram]\n"
        f"api_id = {settings.api_id}\n"
        f'api_hash = "{settings.api_hash}"\n'
        f'session = "{settings.session_path}"\n'
    )
    target.write_text(content, encoding="utf-8")
    try:
        target.chmod(0o600)
    except OSError:  # pragma: no cover - filesystems without POSIX permissions
        pass
    return target


def require_credentials(settings: Settings) -> Settings:
    if not settings.api_id or not settings.api_hash:
        raise ConfigError(
            "Telegram API credentials are missing. Create an app at "
            "https://my.telegram.org/apps, then run:\n"
            "  telescrape login --api-id YOUR_ID --api-hash YOUR_HASH\n"
            "Alternatively set TELESCRAPE_API_ID / TELESCRAPE_API_HASH."
        )
    if settings.session_path is None:
        settings.session_path = default_session_path()
    return settings
