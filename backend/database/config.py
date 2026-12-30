"""Environment-based PostgreSQL + PostGIS configuration for RideWise.

Credentials are never hardcoded. Configure either `DATABASE_URL` or the
individual `POSTGRES_*` variables in a local `.env` file (excluded from Git)
or in the runtime environment.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote_plus, urlsplit, urlunsplit

from dotenv import load_dotenv

BACKEND_DIR = Path(__file__).resolve().parent.parent
PROJECT_ROOT = BACKEND_DIR

DEFAULT_POSTGRES_HOST = "localhost"
DEFAULT_POSTGRES_PORT = 5432
DEFAULT_POSTGRES_DB = "ridewise"
DEFAULT_POSTGRES_USER = "postgres"


def _load_env_files() -> None:
    """Load `.env` from the project root without overriding OS env."""
    env_file = PROJECT_ROOT / ".env"
    if env_file.exists():
        load_dotenv(dotenv_path=env_file, override=False)


def _parse_bool(raw: str | None, default: bool = False) -> bool:
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _parse_int(name: str, raw: str | None, default: int, minimum: int = 0) -> int:
    if raw is None or raw.strip() == "":
        return default
    try:
        value = int(raw.strip())
    except ValueError as exc:
        raise ValueError(f"Environment variable {name} must be an integer, got '{raw}'") from exc
    if value < minimum:
        raise ValueError(f"Environment variable {name} must be >= {minimum}, got {value}")
    return value


def normalize_database_url(url: str) -> str:
    """Normalize PostgreSQL URLs to use the SQLAlchemy Psycopg v3 dialect."""
    cleaned = url.strip()
    if not cleaned:
        raise ValueError("DATABASE_URL cannot be empty")
    if cleaned.startswith("postgres://"):
        return "postgresql+psycopg://" + cleaned[len("postgres://") :]
    if cleaned.startswith("postgresql://"):
        return "postgresql+psycopg://" + cleaned[len("postgresql://") :]
    return cleaned


@dataclass(frozen=True)
class DatabaseSettings:
    """Immutable database connection and pool configuration."""

    sqlalchemy_url: str
    echo: bool = False
    pool_size: int = 5
    max_overflow: int = 10
    pool_timeout: int = 30
    use_database_backend: bool = False

    def masked_url(self) -> str:
        """Return the connection URL with any password redacted for safe logging."""
        parts = urlsplit(self.sqlalchemy_url)
        if parts.password is None:
            return self.sqlalchemy_url
        username = parts.username or ""
        host = parts.hostname or ""
        port = f":{parts.port}" if parts.port is not None else ""
        netloc = f"{username}:***@{host}{port}"
        return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))


def get_database_settings(load_dotenv_files: bool = True) -> DatabaseSettings:
    """Build DatabaseSettings from environment variables (and optional `.env`)."""
    if load_dotenv_files:
        _load_env_files()

    raw_url = os.getenv("DATABASE_URL")
    if raw_url and raw_url.strip():
        sqlalchemy_url = normalize_database_url(raw_url)
    else:
        host = os.getenv("POSTGRES_HOST", DEFAULT_POSTGRES_HOST).strip() or DEFAULT_POSTGRES_HOST
        port = _parse_int(
            "POSTGRES_PORT", os.getenv("POSTGRES_PORT"), DEFAULT_POSTGRES_PORT, minimum=1
        )
        database = os.getenv("POSTGRES_DB", DEFAULT_POSTGRES_DB).strip() or DEFAULT_POSTGRES_DB
        user = os.getenv("POSTGRES_USER", DEFAULT_POSTGRES_USER).strip() or DEFAULT_POSTGRES_USER
        password = os.getenv("POSTGRES_PASSWORD", "")

        encoded_user = quote_plus(user)
        if password:
            encoded_password = quote_plus(password)
            auth = f"{encoded_user}:{encoded_password}"
        else:
            auth = encoded_user
        sqlalchemy_url = f"postgresql+psycopg://{auth}@{host}:{port}/{database}"

    return DatabaseSettings(
        sqlalchemy_url=sqlalchemy_url,
        echo=_parse_bool(os.getenv("DB_ECHO"), default=False),
        pool_size=_parse_int("DB_POOL_SIZE", os.getenv("DB_POOL_SIZE"), 5, minimum=1),
        max_overflow=_parse_int("DB_MAX_OVERFLOW", os.getenv("DB_MAX_OVERFLOW"), 10, minimum=0),
        pool_timeout=_parse_int("DB_POOL_TIMEOUT", os.getenv("DB_POOL_TIMEOUT"), 30, minimum=1),
        use_database_backend=_parse_bool(os.getenv("USE_DATABASE_BACKEND"), default=False),
    )
