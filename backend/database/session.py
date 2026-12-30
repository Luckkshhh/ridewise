"""SQLAlchemy 2.0 engine, declarative Base, and session management for RideWise.

Engine creation is lazy so importing modules or running offline unit tests does
not open a TCP connection to PostgreSQL.
"""

from __future__ import annotations

from collections.abc import Generator

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from database.config import DatabaseSettings, get_database_settings


class Base(DeclarativeBase):
    """Shared SQLAlchemy 2.0 declarative base for all RideWise ORM models."""


class DatabaseConnectionError(RuntimeError):
    """Raised when RideWise cannot connect to PostgreSQL or verify PostGIS."""


_engine: Engine | None = None
_session_factory: sessionmaker[Session] | None = None


def build_engine(settings: DatabaseSettings | None = None) -> Engine:
    """Create a configured SQLAlchemy Engine with pre-ping health checks."""
    active = settings if settings is not None else get_database_settings()
    kwargs: dict[str, object] = {
        "echo": active.echo,
        "pool_pre_ping": True,
        "future": True,
    }
    if active.sqlalchemy_url.startswith("postgresql"):
        kwargs.update(
            {
                "pool_size": active.pool_size,
                "max_overflow": active.max_overflow,
                "pool_timeout": active.pool_timeout,
            }
        )
    if active.sqlalchemy_url.startswith("postgresql+psycopg:"):
        # Supabase's pooler (port 6543) is PgBouncer in transaction mode: consecutive statements of one
        # client can run on different server connections. psycopg 3 prepares a statement server-side
        # after 5 uses and then reuses its name (_pg3_0, ...), which collides with
        # "prepared statement already exists" on a connection that did not create it. Turning
        # prepared statements off fixes that and costs one extra parse per query.
        kwargs["connect_args"] = {"prepare_threshold": None}
    return create_engine(active.sqlalchemy_url, **kwargs)


def get_engine() -> Engine:
    """Return the lazily initialized application Engine singleton."""
    global _engine
    if _engine is None:
        _engine = build_engine()
    return _engine


def get_session_factory() -> sessionmaker[Session]:
    """Return the lazily initialized SQLAlchemy sessionmaker."""
    global _session_factory
    if _session_factory is None:
        _session_factory = sessionmaker(
            bind=get_engine(),
            autoflush=False,
            autocommit=False,
            expire_on_commit=False,
        )
    return _session_factory


def reset_engine() -> None:
    """Dispose and clear cached engine/session state (useful in tests)."""
    global _engine, _session_factory
    if _engine is not None:
        _engine.dispose()
    _engine = None
    _session_factory = None


def get_db() -> Generator[Session, None, None]:
    """FastAPI dependency yielding a database session with rollback safety."""
    session = get_session_factory()()
    try:
        yield session
    except SQLAlchemyError as exc:
        session.rollback()
        raise DatabaseConnectionError(
            "Database session error while communicating with PostgreSQL."
        ) from exc
    finally:
        session.close()


def check_database_connection(engine: Engine | None = None) -> dict[str, str | bool]:
    """Verify PostgreSQL connectivity and report installed PostGIS version."""
    settings = get_database_settings()
    active_engine = engine if engine is not None else get_engine()
    try:
        with active_engine.connect() as conn:
            conn.execute(text("SELECT 1"))
            postgis_version = conn.execute(text("SELECT PostGIS_Version()")).scalar_one_or_none()
    except SQLAlchemyError as exc:
        raise DatabaseConnectionError(
            f"Unable to connect to PostgreSQL ({settings.masked_url()}) or verify PostGIS: {exc}"
        ) from exc

    return {
        "connected": True,
        "postgis_enabled": bool(postgis_version),
        "postgis_version": str(postgis_version) if postgis_version else "",
    }
