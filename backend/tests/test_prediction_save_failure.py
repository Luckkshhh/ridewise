"""A failed prediction save must not break /predict or /reposition/plan, and must be logged.

The real failure seen on Supabase was psycopg's DuplicatePreparedStatement ("prepared statement
"_pg3_0" already exists") raised from save_predictions_upsert's commit, when concurrent requests
went through the transaction pooler. These tests replay that exception without a database.
"""

from __future__ import annotations

import logging
import sys
from dataclasses import replace
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy.exc import ProgrammingError

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from fastapi.testclient import TestClient

import main
from database.config import DatabaseSettings
from database.session import build_engine
from main import app, get_optional_db
from services import db_service, ml_service
from services.logging_setup import redact

client = TestClient(app)


class DuplicatePreparedStatement(Exception):
    """Stand-in for psycopg.errors.DuplicatePreparedStatement (same message)."""


def _pooler_error() -> ProgrammingError:
    return ProgrammingError(
        "UPDATE predictions SET predicted_demand=%(predicted_demand)s WHERE predictions.id = %(predictions_id)s",
        {},
        DuplicatePreparedStatement('prepared statement "_pg3_0" already exists'),
    )


@pytest.fixture
def failing_db():
    """A DB session whose commit fails the way the pooler made it fail; reads come from the CSV data."""
    session = MagicMock()
    session.scalars.return_value.all.return_value = []
    session.commit.side_effect = _pooler_error()
    csv_inputs = main._load_validated_data(None)
    csv_ctx = ml_service._load_ml_context(None)
    app.dependency_overrides[get_optional_db] = lambda: session
    original = app.state.db_settings
    app.state.db_settings = replace(original, use_database_backend=False)
    with patch.object(main, "_load_validated_data", return_value=csv_inputs), \
            patch.object(ml_service, "_load_ml_context", return_value=csv_ctx):
        yield session
    app.dependency_overrides.clear()
    app.state.db_settings = original


@pytest.fixture
def log_records():
    records: list[logging.LogRecord] = []
    handler = logging.Handler()
    handler.emit = records.append  # type: ignore[method-assign]
    ml_service.logger.addHandler(handler)
    yield records
    ml_service.logger.removeHandler(handler)


@pytest.mark.parametrize(
    "path",
    ["/predict?hour=18&scenario=event&interval=60", "/predict?hour=18&scenario=normal&interval=60", "/reposition/plan?hour=18&scenario=event"],
)
def test_failed_save_returns_200_and_logs_the_traceback(failing_db, log_records, path) -> None:
    r = client.get(path)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body.get("demand") or body.get("moves") is not None
    assert failing_db.commit.called, "the save was attempted"
    assert failing_db.rollback.called, "the session was rolled back after the failed save"
    errors = [rec for rec in log_records if rec.levelno == logging.ERROR]
    assert errors and errors[0].exc_info, "logged with the traceback"
    assert "already exists" in str(errors[0].exc_info[1].__cause__)


def test_forecast_is_identical_whether_or_not_the_save_fails(failing_db) -> None:
    failed = client.get("/predict?hour=18&scenario=event&interval=60").json()
    failing_db.commit.side_effect = None
    saved = client.get("/predict?hour=18&scenario=event&interval=60").json()
    assert failed == saved


def test_a_read_failure_is_still_a_500_and_is_logged(log_records) -> None:
    """Only the save is made non-fatal: a forecast that cannot be computed still fails loudly."""
    original = app.state.db_settings
    app.state.db_settings = replace(original, use_database_backend=False)
    main_records: list[logging.LogRecord] = []
    handler = logging.Handler(); handler.emit = main_records.append  # type: ignore[method-assign]
    main.logger.addHandler(handler)
    try:
        with patch.object(ml_service, "predict_for_frontend", side_effect=RuntimeError("model file missing")):
            r = client.get("/predict?hour=18&scenario=event&interval=60")
        assert r.status_code == 500
        assert any(rec.exc_info for rec in main_records)
    finally:
        main.logger.removeHandler(handler)
        app.state.db_settings = original


def test_save_predictions_upsert_rolls_back_and_raises_on_commit_error() -> None:
    session = MagicMock()
    session.scalars.return_value.all.return_value = []
    session.commit.side_effect = _pooler_error()
    from datetime import datetime, timezone
    from models.schemas import PredictionRecord
    rec = PredictionRecord(zone_id="Z01", predicted_demand=3.0, timestamp=datetime(2026, 12, 20, 18, tzinfo=timezone.utc), event_influence=False)
    with pytest.raises(db_service.DatabaseQueryError):
        db_service.save_predictions_upsert(session, [rec])
    session.rollback.assert_called_once()


def test_engine_disables_prepared_statements_for_psycopg() -> None:
    """The root cause: psycopg's automatic prepared statements are not safe through a transaction pooler."""
    url = "postgresql+psycopg://user:pw@pooler.example.com:6543/postgres"
    settings = DatabaseSettings(use_database_backend=True, sqlalchemy_url=url)
    with patch("database.session.create_engine") as create:
        build_engine(settings)
    assert create.call_args.kwargs["connect_args"] == {"prepare_threshold": None}


def test_log_lines_never_contain_the_database_password() -> None:
    line = 'connection to postgresql+psycopg://postgres.abc:S3cr3t!x@aws-1.pooler.supabase.com:6543/postgres failed; password=S3cr3t!x'
    out = redact(line)
    assert "S3cr3t" not in out and "postgres.abc:***@aws-1.pooler.supabase.com" in out
