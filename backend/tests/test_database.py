"""Offline tests for RideWise PostgreSQL + PostGIS database configuration,
ORM metadata, Alembic migration wiring, Pydantic DB schemas, and spatial helpers.

These tests never require a running PostgreSQL server and never insert sample data.
"""

from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from geoalchemy2 import Geometry
from pydantic import ValidationError
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateTable

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import models.db_models as db_models
from database.config import get_database_settings, normalize_database_url
from database.session import Base
from models.schemas import (
    DriverDBBase,
    EventDBBase,
    HistoricalDemandBase,
    PredictionDBBase,
    RepositionRecommendationDBBase,
    ZoneDBBase,
)
from services.db_service import (
    _hash_pin,
    _generate_next_controller_id,
    _generate_next_driver_id,
    authenticate_and_store_driver_login,
    build_point_geometry,
    build_point_wkt,
    find_nearest_zones,
    find_zones_within_radius_km,
    register_user_credential,
    reset_controller_password,
    verify_controller_identity,
)

EXPECTED_TABLES = {
    "zones",
    "events",
    "historical_demand",
    "predictions",
    "drivers",
    "reposition_recommendations",
    "driver_credentials",
    "controller_credentials",
    "driver_responses",
}


def test_signup_generates_controller_id_and_stores_separate_credential() -> None:
    db = MagicMock()
    db.bind = None
    db.scalar.side_effect = [None, None]
    db.scalars.return_value.all.return_value = []

    created = register_user_credential(
        db,
        login_name="control-user",
        password="a-strong-password",
        role="operator",
    )

    assert created == {
        "controllerId": "KA-C001",
        "loginName": "control-user",
        "role": "operator",
    }
    assert db.add.call_args.args[0].controller_id == "KA-C001"


def test_signup_generates_driver_id_and_persists_driver_and_credential() -> None:
    db = MagicMock()
    db.bind = None
    db.scalar.side_effect = [None, None, "Z01"]
    db.scalars.side_effect = [
        SimpleNamespace(all=lambda: ["KA-D003"]),
        SimpleNamespace(all=lambda: ["KA-D009"]),
        SimpleNamespace(all=lambda: ["KA-D006"]),
    ]

    created = register_user_credential(
        db,
        login_name="driver-user",
        password="a-strong-password",
    )

    assert created["driverId"] == "KA-D010"
    driver, credential = [call.args[0] for call in db.add.call_args_list]
    assert isinstance(driver, db_models.Driver)
    assert driver.id == "KA-D010"
    assert isinstance(credential, db_models.DriverCredential)
    assert credential.driver_id == "KA-D010"


def test_driver_id_generation_scans_drivers_credentials_and_responses() -> None:
    db = MagicMock()
    db.bind = None
    results = [
        ["KA-D008"],
        ["KA-D015"],
        ["KA-D011"],
    ]
    db.scalars.side_effect = [
        SimpleNamespace(all=lambda rows=rows: rows)
        for rows in results
    ]

    assert _generate_next_driver_id(db) == "KA-D016"


def test_controller_id_generation_advances_from_existing_ids() -> None:
    db = MagicMock()
    db.bind = None
    db.scalars.return_value.all.return_value = ["KA-C001", "KA-C014"]

    assert _generate_next_controller_id(db) == "KA-C015"


def test_operator_login_uses_separate_controller_credentials() -> None:
    credential = SimpleNamespace(
        controller_id="KA-C045",
        login_name="control-user",
        pin_hash=_hash_pin("a-strong-password"),
    )
    db = MagicMock()
    db.scalar.return_value = credential

    logged_in = authenticate_and_store_driver_login(
        db,
        identifier="control-user",
        secret="a-strong-password",
        role="operator",
    )
    assert logged_in == {
        "controllerId": "KA-C045",
        "loginName": "control-user",
        "role": "operator",
    }

    assert authenticate_and_store_driver_login(
        db,
        identifier="control-user",
        secret="wrong-password",
        role="operator",
    ) is None

    db.scalar.return_value = None
    assert authenticate_and_store_driver_login(
        db,
        identifier="wrong-user",
        secret="a-strong-password",
        role="operator",
    ) is None


def test_controller_recovery_uses_controller_credentials_table() -> None:
    credential = SimpleNamespace(
        controller_id="KA-C045",
        login_name="control-user",
        pin_hash=_hash_pin("old-password"),
    )
    db = MagicMock()
    db.scalar.return_value = credential

    assert verify_controller_identity(db, "CONTROL-USER") == {
        "controllerId": "KA-C045",
        "loginName": "control-user",
        "role": "operator",
    }
    assert reset_controller_password(db, "control-user", "new-password")
    assert credential.pin_hash == _hash_pin("new-password")


class TestDatabaseConfig:
    def test_normalize_database_url_uses_psycopg_driver(self) -> None:
        assert normalize_database_url("postgres://u:p@host:5432/db").startswith(
            "postgresql+psycopg://"
        )
        assert normalize_database_url("postgresql://u:p@host:5432/db").startswith(
            "postgresql+psycopg://"
        )
        assert normalize_database_url("postgresql+psycopg://u:p@host:5432/db") == (
            "postgresql+psycopg://u:p@host:5432/db"
        )

    def test_env_parts_build_url_and_mask_password(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("DATABASE_URL", raising=False)
        monkeypatch.delenv("USE_DATABASE_BACKEND", raising=False)
        monkeypatch.setenv("POSTGRES_HOST", "db.local")
        monkeypatch.setenv("POSTGRES_PORT", "5433")
        monkeypatch.setenv("POSTGRES_DB", "ridewise_test")
        monkeypatch.setenv("POSTGRES_USER", "rw_user")
        monkeypatch.setenv("POSTGRES_PASSWORD", "s3cr3t@pass")

        settings = get_database_settings(load_dotenv_files=False)
        assert "postgresql+psycopg://" in settings.sqlalchemy_url
        assert "s3cr3t%40pass" in settings.sqlalchemy_url
        assert "s3cr3t" not in settings.masked_url()
        assert "***" in settings.masked_url()
        assert settings.use_database_backend is False

    def test_invalid_port_raises_value_error(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("DATABASE_URL", raising=False)
        monkeypatch.delenv("USE_DATABASE_BACKEND", raising=False)
        monkeypatch.setenv("POSTGRES_PORT", "not_a_port")
        with pytest.raises(ValueError, match="POSTGRES_PORT"):
            get_database_settings(load_dotenv_files=False)


class TestORMSchemaAndPostGIS:
    def test_all_nine_tables_registered_on_metadata(self) -> None:
        assert set(Base.metadata.tables.keys()) == EXPECTED_TABLES

    def test_zones_location_column_is_postgis_point_srid_4326(self) -> None:
        zones_table = Base.metadata.tables["zones"]
        location_col = zones_table.c["location"]
        assert isinstance(location_col.type, Geometry)
        assert location_col.type.geometry_type == "POINT"
        assert location_col.type.srid == 4326
        assert {"id", "name", "latitude", "longitude", "location"}.issubset(
            zones_table.columns.keys()
        )

    def test_required_columns_and_foreign_keys_exist(self) -> None:
        events_cols = Base.metadata.tables["events"].columns
        assert {
            "id",
            "name",
            "category",
            "venue",
            "zone_id",
            "event_datetime",
            "estimated_attendance",
        }.issubset(events_cols.keys())

        hist_cols = Base.metadata.tables["historical_demand"].columns
        assert {"id", "timestamp", "zone_id", "ride_demand"}.issubset(hist_cols.keys())

        pred_cols = Base.metadata.tables["predictions"].columns
        assert {"id", "timestamp", "zone_id", "predicted_demand", "event_influence"}.issubset(
            pred_cols.keys()
        )

        driver_cols = Base.metadata.tables["drivers"].columns
        assert {"id", "current_zone_id", "status", "willing_to_reposition"}.issubset(
            driver_cols.keys()
        )
        driver_credential_cols = Base.metadata.tables["driver_credentials"].columns
        assert {"driver_id", "login_name", "pin_hash"}.issubset(
            driver_credential_cols.keys()
        )
        controller_credential_cols = Base.metadata.tables["controller_credentials"].columns
        assert {"controller_id", "login_name", "pin_hash"}.issubset(
            controller_credential_cols.keys()
        )

        rec_cols = Base.metadata.tables["reposition_recommendations"].columns
        assert {
            "id",
            "driver_id",
            "source_zone_id",
            "destination_zone_id",
            "estimated_distance_km",
            "priority_score",
            "reason",
            "created_at",
        }.issubset(rec_cols.keys())

        rec_fks = {
            fk.target_fullname for fk in Base.metadata.tables["reposition_recommendations"].foreign_keys
        }
        assert rec_fks == {"drivers.id", "zones.id"}

    def test_orm_models_exposed_and_compile_to_postgres_ddl(self) -> None:
        assert db_models.DEFAULT_SRID == 4326
        dialect = postgresql.dialect()
        for table in Base.metadata.tables.values():
            ddl = str(CreateTable(table).compile(dialect=dialect))
            assert f"CREATE TABLE {table.name}" in ddl
        # Confirm spatial point expression compiles cleanly for PostgreSQL/PostGIS
        point_expr = build_point_geometry(77.59794, 12.98028)
        compiled = str(point_expr.compile(dialect=dialect))
        assert "ST_SetSRID" in compiled
        assert "ST_MakePoint" in compiled


class TestSpatialHelpersAndDBSchemas:
    def test_point_wkt_uses_longitude_latitude_order_and_validates_bounds(self) -> None:
        wkt = build_point_wkt(longitude=77.59794, latitude=12.98028)
        assert wkt == "SRID=4326;POINT(77.59794 12.98028)"

        with pytest.raises(ValueError, match="latitude"):
            build_point_wkt(77.59, 95.0)
        with pytest.raises(ValueError, match="longitude"):
            build_point_wkt(190.0, 12.98)

    def test_spatial_queries_validate_arguments_without_db_connection(self) -> None:
        with pytest.raises(ValueError, match="radius_km"):
            find_zones_within_radius_km(None, 12.98, 77.59, -1.0)  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="limit"):
            find_nearest_zones(None, 12.98, 77.59, 0)  # type: ignore[arg-type]

    def test_db_pydantic_schemas_enforce_constraints(self) -> None:
        now = datetime.now(timezone.utc)
        assert ZoneDBBase(id="Z01", name="Test Zone", latitude=12.98, longitude=77.59).id == "Z01"
        assert (
            EventDBBase(
                id="E1",
                name="Sample",
                category="cricket",
                venue="Venue",
                zone_id="Z01",
                event_datetime=now,
                estimated_attendance=100,
            ).estimated_attendance
            == 100
        )
        assert HistoricalDemandBase(timestamp=now, zone_id="Z01", ride_demand=10.5).ride_demand == 10.5
        assert PredictionDBBase(timestamp=now, zone_id="Z01", predicted_demand=12.0).event_influence is False
        assert DriverDBBase(id="D1", current_zone_id="Z01", status="Available").willing_to_reposition is False
        assert (
            RepositionRecommendationDBBase(
                driver_id="D1",
                source_zone_id="Z01",
                destination_zone_id="Z02",
                estimated_distance_km=4.2,
                priority_score=0.75,
                reason="Unit validation check",
            ).estimated_distance_km
            == 4.2
        )

        with pytest.raises(ValidationError):
            ZoneDBBase(id="Z01", name="Bad", latitude=100.0, longitude=77.59)
        with pytest.raises(ValidationError):
            HistoricalDemandBase(timestamp=now, zone_id="Z01", ride_demand=-1.0)
        with pytest.raises(ValidationError):
            DriverDBBase(id="D1", current_zone_id="Z01", status="UnknownStatus")  # type: ignore[arg-type]

    def test_alembic_migration_enables_postgis_and_inserts_no_data(self) -> None:
        migration_path = (
            Path(__file__).resolve().parent.parent
            / "alembic"
            / "versions"
            / "0001_initial_postgis_schema.py"
        )
        source = migration_path.read_text(encoding="utf-8")
        assert "CREATE EXTENSION IF NOT EXISTS postgis" in source
        assert "srid=4326" in source
        assert "postgresql_using=\"gist\"" in source
        assert "bulk_insert" not in source
        assert "INSERT INTO" not in source.upper()

    def test_incremental_migration_0002_is_non_destructive_and_compatible(self) -> None:
        migration_path = (
            Path(__file__).resolve().parent.parent
            / "alembic"
            / "versions"
            / "0002_csv_schema_compatibility.py"
        )
        source = migration_path.read_text(encoding="utf-8")
        assert 'down_revision: Union[str, Sequence[str], None] = "0001_initial_postgis_schema"' in source
        assert "drop_table" not in source
        assert "uq_historical_demand_timestamp_zone" in source
        assert "attendance_source" in source
        assert "source_url" in source
        assert "data_status" in source

    def test_event_and_historical_demand_orm_support_csv_fields(self) -> None:
        event_cols = {col.name: col for col in db_models.Event.__table__.columns}
        assert event_cols["zone_id"].nullable is True
        assert event_cols["estimated_attendance"].nullable is True
        assert {"latitude", "longitude", "end_datetime", "attendance_source", "source_url", "data_status"}.issubset(
            event_cols.keys()
        )

        hd_cols = {col.name: col for col in db_models.HistoricalDemand.__table__.columns}
        assert "data_status" in hd_cols
        constraint_names = {c.name for c in db_models.HistoricalDemand.__table__.constraints}
        assert "uq_historical_demand_timestamp_zone" in constraint_names

        # Unknown attendance is represented as None, not 0
        ev_unknown = EventDBBase(
            id="E003",
            name="Tech Summit",
            category="conference",
            venue="BIEC",
            zone_id=None,
            event_datetime=datetime.now(timezone.utc),
            estimated_attendance=None,
            attendance_source="not published",
            source_url="https://www.biec.in/",
            data_status="verified",
        )
        assert ev_unknown.estimated_attendance is None
        assert HistoricalDemandBase(
            timestamp=datetime.now(timezone.utc),
            zone_id="Z01",
            ride_demand=8.0,
            data_status="simulated",
        ).data_status == "simulated"
