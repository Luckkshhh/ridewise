"""Reusable CSV-to-PostgreSQL/PostGIS data importer for RideWise.

Imports directly from the project's `data/` directory in dependency order:
1. `zones.csv` -> `zones` (with SRID 4326 PostGIS POINT geometry: lon, lat)
2. `events.csv` -> `events` (with Asia/Kolkata datetimes, nullable attendance, nearest-zone PostGIS lookup)
3. `historical_demand.csv` -> `historical_demand` (with Asia/Kolkata timestamps, FK validation, duplicate prevention)

Run manually from the project root:
    python -m services.data_importer
"""

from __future__ import annotations

import argparse
import csv
import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone, tzinfo
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import insert, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from database.session import get_session_factory
from models.db_models import Driver, Event, HistoricalDemand, Prediction, Zone
from services.db_service import build_point_geometry, find_nearest_zones

logger = logging.getLogger(__name__)

DEFAULT_DATA_DIR = Path(__file__).resolve().parent.parent / "data"


def get_kolkata_tz() -> tzinfo:
    """Return Asia/Kolkata tzinfo, falling back to fixed +05:30 if tzdata is absent."""
    try:
        return ZoneInfo("Asia/Kolkata")
    except ZoneInfoNotFoundError:
        return timezone(timedelta(hours=5, minutes=30), name="Asia/Kolkata")


ASIA_KOLKATA = get_kolkata_tz()


@dataclass
class InvalidRowReport:
    """Details of a single invalid CSV row encountered during import."""

    row_number: int
    reason: str


@dataclass
class DatasetImportSummary:
    """Structured import report for a single CSV dataset."""

    dataset: str
    total_found: int = 0
    inserted: int = 0
    updated: int = 0
    skipped_duplicates: int = 0
    invalid: int = 0
    errors: list[str] = field(default_factory=list)
    invalid_rows: list[InvalidRowReport] = field(default_factory=list)

    def add_invalid(self, row_number: int, reason: str) -> None:
        self.invalid += 1
        self.invalid_rows.append(InvalidRowReport(row_number=row_number, reason=reason))
        logger.warning("[%s] Row %d invalid: %s", self.dataset, row_number, reason)


@dataclass
class FullImportSummary:
    """Combined import report across zones, events, historical demand, drivers, and predictions."""

    zones: DatasetImportSummary
    events: DatasetImportSummary
    historical_demand: DatasetImportSummary
    drivers: DatasetImportSummary | None = None
    predictions: DatasetImportSummary | None = None


def parse_attendance(raw: str | None) -> int | None:
    """Parse estimated attendance; 'unknown' or blank becomes None (never 0)."""
    if raw is None:
        return None
    cleaned = raw.strip()
    if not cleaned or cleaned.lower() == "unknown":
        return None
    value = int(cleaned)
    if value < 0:
        raise ValueError(f"estimated_attendance must be non-negative, got {value}")
    return value


def parse_optional_coordinate(
    raw: str | None,
    *,
    name: str,
    minimum: float,
    maximum: float,
) -> float | None:
    """Parse an optional float coordinate and validate its geographic bounds."""
    if raw is None:
        return None
    cleaned = raw.strip()
    if not cleaned:
        return None
    value = float(cleaned)
    if not (minimum <= value <= maximum):
        raise ValueError(f"{name} must be between {minimum} and {maximum}, got {value}")
    return value


def parse_kolkata_datetime(date_str: str, time_str: str) -> datetime:
    """Parse YYYY-MM-DD and HH:MM strings into an Asia/Kolkata-aware datetime."""
    dt = datetime.strptime(f"{date_str.strip()} {time_str.strip()}", "%Y-%m-%d %H:%M")
    return dt.replace(tzinfo=ASIA_KOLKATA)


def parse_kolkata_timestamp(raw: str) -> datetime:
    """Parse a timestamp string into an Asia/Kolkata-aware datetime."""
    cleaned = raw.strip()
    if not cleaned:
        raise ValueError("timestamp cannot be empty")
    dt = datetime.fromisoformat(cleaned)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=ASIA_KOLKATA)
    return dt.astimezone(ASIA_KOLKATA)


def _clean_optional_str(raw: str | None) -> str | None:
    if raw is None:
        return None
    cleaned = raw.strip()
    return cleaned if cleaned else None


def import_zones_csv(
    db: Session,
    csv_path: Path | None = None,
) -> DatasetImportSummary:
    """Import zones from `data/zones.csv` into PostgreSQL with PostGIS POINT(lon lat)."""
    path = Path(csv_path) if csv_path is not None else DEFAULT_DATA_DIR / "zones.csv"
    if not path.exists():
        raise FileNotFoundError(f"Zones CSV not found: {path}")

    summary = DatasetImportSummary(dataset="zones")
    existing_by_id: dict[str, Zone] = {
        zone.id: zone for zone in db.scalars(select(Zone)).all()
    }
    seen_in_csv: set[str] = set()

    try:
        with path.open("r", encoding="utf-8", newline="") as handle:
            reader = csv.DictReader(handle)
            for row_num, row in enumerate(reader, start=2):
                summary.total_found += 1
                zone_id = (row.get("zone_id") or "").strip()
                zone_name = (row.get("zone_name") or "").strip()
                if not zone_id or not zone_name:
                    summary.add_invalid(row_num, "Missing zone_id or zone_name")
                    continue

                if zone_id in seen_in_csv:
                    summary.skipped_duplicates += 1
                    continue
                seen_in_csv.add(zone_id)

                try:
                    lat = parse_optional_coordinate(
                        row.get("latitude"), name="latitude", minimum=-90.0, maximum=90.0
                    )
                    lon = parse_optional_coordinate(
                        row.get("longitude"), name="longitude", minimum=-180.0, maximum=180.0
                    )
                    if lat is None or lon is None:
                        raise ValueError("Missing latitude or longitude")
                except ValueError as exc:
                    summary.add_invalid(row_num, str(exc))
                    continue

                existing = existing_by_id.get(zone_id)
                if existing is not None:
                    if (
                        existing.name == zone_name
                        and existing.latitude == lat
                        and existing.longitude == lon
                    ):
                        summary.skipped_duplicates += 1
                    else:
                        existing.name = zone_name
                        existing.latitude = lat
                        existing.longitude = lon
                        existing.location = build_point_geometry(lon, lat)
                        summary.updated += 1
                else:
                    zone = Zone(
                        id=zone_id,
                        name=zone_name,
                        latitude=lat,
                        longitude=lon,
                        location=build_point_geometry(lon, lat),
                    )
                    db.add(zone)
                    existing_by_id[zone_id] = zone
                    summary.inserted += 1

        db.commit()
    except (SQLAlchemyError, OSError) as exc:
        db.rollback()
        summary.errors.append(str(exc))
        logger.error("[zones] Import failed, transaction rolled back: %s", exc)
        raise

    return summary


def import_events_csv(
    db: Session,
    csv_path: Path | None = None,
) -> DatasetImportSummary:
    """Import events from `data/events.csv`, associating each with its nearest zone."""
    path = Path(csv_path) if csv_path is not None else DEFAULT_DATA_DIR / "events.csv"
    if not path.exists():
        raise FileNotFoundError(f"Events CSV not found: {path}")

    summary = DatasetImportSummary(dataset="events")
    existing_by_id: dict[str, Event] = {
        event.id: event for event in db.scalars(select(Event)).all()
    }
    seen_in_csv: set[str] = set()

    try:
        with path.open("r", encoding="utf-8", newline="") as handle:
            reader = csv.DictReader(handle)
            for row_num, row in enumerate(reader, start=2):
                summary.total_found += 1
                event_id = (row.get("event_id") or "").strip()
                name = (row.get("event_name") or "").strip()
                category = (row.get("event_type") or "").strip()
                venue = (row.get("venue") or "").strip()

                if not event_id or not name or not category or not venue:
                    summary.add_invalid(
                        row_num, "Missing required event_id, event_name, event_type, or venue"
                    )
                    continue

                if event_id in seen_in_csv:
                    summary.skipped_duplicates += 1
                    continue
                seen_in_csv.add(event_id)

                try:
                    lat = parse_optional_coordinate(
                        row.get("latitude"), name="latitude", minimum=-90.0, maximum=90.0
                    )
                    lon = parse_optional_coordinate(
                        row.get("longitude"), name="longitude", minimum=-180.0, maximum=180.0
                    )
                    if (lat is None) != (lon is None):
                        raise ValueError("Both latitude and longitude must be provided together")

                    start_dt = parse_kolkata_datetime(
                        row.get("event_date") or "", row.get("start_time") or ""
                    )
                    end_raw = _clean_optional_str(row.get("end_time"))
                    end_dt: datetime | None = None
                    if end_raw is not None:
                        end_dt = parse_kolkata_datetime(row.get("event_date") or "", end_raw)
                        if end_dt < start_dt:
                            end_dt = end_dt + timedelta(days=1)

                    attendance = parse_attendance(row.get("estimated_attendance"))
                except ValueError as exc:
                    summary.add_invalid(row_num, str(exc))
                    continue

                attendance_source = _clean_optional_str(row.get("attendance_source"))
                source_url = _clean_optional_str(row.get("source_url"))
                data_status = _clean_optional_str(row.get("data_status"))

                zone_id: str | None = None
                if lat is not None and lon is not None:
                    nearest = find_nearest_zones(db, latitude=lat, longitude=lon, limit=1)
                    if nearest:
                        zone_id = nearest[0].zone_id

                existing = existing_by_id.get(event_id)
                if existing is not None:
                    changed = (
                        existing.name != name
                        or existing.category != category
                        or existing.venue != venue
                        or existing.zone_id != zone_id
                        or existing.latitude != lat
                        or existing.longitude != lon
                        or existing.event_datetime != start_dt
                        or existing.end_datetime != end_dt
                        or existing.estimated_attendance != attendance
                        or existing.attendance_source != attendance_source
                        or existing.source_url != source_url
                        or existing.data_status != data_status
                    )
                    if not changed:
                        summary.skipped_duplicates += 1
                    else:
                        existing.name = name
                        existing.category = category
                        existing.venue = venue
                        existing.zone_id = zone_id
                        existing.latitude = lat
                        existing.longitude = lon
                        existing.event_datetime = start_dt
                        existing.end_datetime = end_dt
                        existing.estimated_attendance = attendance
                        existing.attendance_source = attendance_source
                        existing.source_url = source_url
                        existing.data_status = data_status
                        summary.updated += 1
                else:
                    event = Event(
                        id=event_id,
                        name=name,
                        category=category,
                        venue=venue,
                        zone_id=zone_id,
                        latitude=lat,
                        longitude=lon,
                        event_datetime=start_dt,
                        end_datetime=end_dt,
                        estimated_attendance=attendance,
                        attendance_source=attendance_source,
                        source_url=source_url,
                        data_status=data_status,
                    )
                    db.add(event)
                    existing_by_id[event_id] = event
                    summary.inserted += 1

        db.commit()
    except (SQLAlchemyError, OSError) as exc:
        db.rollback()
        summary.errors.append(str(exc))
        logger.error("[events] Import failed, transaction rolled back: %s", exc)
        raise

    return summary


def _normalize_key_dt(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=ASIA_KOLKATA).astimezone(timezone.utc)
    return dt.astimezone(timezone.utc)


def import_historical_demand_csv(
    db: Session,
    csv_path: Path | None = None,
    batch_size: int = 2000,
) -> DatasetImportSummary:
    """Import historical demand from `data/historical_demand.csv` in batches."""
    path = (
        Path(csv_path)
        if csv_path is not None
        else DEFAULT_DATA_DIR / "historical_demand.csv"
    )
    if not path.exists():
        raise FileNotFoundError(f"Historical demand CSV not found: {path}")

    summary = DatasetImportSummary(dataset="historical_demand")
    valid_zone_ids: set[str] = set(db.scalars(select(Zone.id)).all())
    existing_keys: set[tuple[datetime, str]] = {
        (_normalize_key_dt(ts), z_id)
        for ts, z_id in db.execute(
            select(HistoricalDemand.timestamp, HistoricalDemand.zone_id)
        ).all()
    }
    pending_rows: list[dict[str, Any]] = []

    try:
        with path.open("r", encoding="utf-8", newline="") as handle:
            reader = csv.DictReader(handle)
            for row_num, row in enumerate(reader, start=2):
                summary.total_found += 1
                zone_id = (row.get("zone_id") or "").strip()
                if not zone_id:
                    summary.add_invalid(row_num, "Missing zone_id")
                    continue
                if zone_id not in valid_zone_ids:
                    summary.add_invalid(row_num, f"Unknown zone_id '{zone_id}' (FK violation)")
                    continue

                try:
                    ts = parse_kolkata_timestamp(row.get("timestamp") or "")
                    raw_demand = (row.get("pickup_count") or "").strip()
                    if not raw_demand:
                        raise ValueError("Missing pickup_count")
                    ride_demand = float(raw_demand)
                    if ride_demand < 0.0:
                        raise ValueError(f"pickup_count must be >= 0, got {ride_demand}")
                except ValueError as exc:
                    summary.add_invalid(row_num, str(exc))
                    continue

                key = (_normalize_key_dt(ts), zone_id)
                if key in existing_keys:
                    summary.skipped_duplicates += 1
                    continue
                existing_keys.add(key)

                pending_rows.append(
                    {
                        "timestamp": ts,
                        "zone_id": zone_id,
                        "ride_demand": ride_demand,
                        "data_status": _clean_optional_str(row.get("data_status")),
                    }
                )
                summary.inserted += 1

                if len(pending_rows) >= batch_size:
                    db.execute(insert(HistoricalDemand), pending_rows)
                    pending_rows.clear()

        if pending_rows:
            db.execute(insert(HistoricalDemand), pending_rows)
            pending_rows.clear()

        db.commit()
    except (SQLAlchemyError, OSError) as exc:
        db.rollback()
        summary.errors.append(str(exc))
        logger.error("[historical_demand] Import failed, transaction rolled back: %s", exc)
        raise

    return summary


def _parse_bool_str(raw: str | None) -> bool:
    return (raw or "").strip().lower() in {"1", "true", "yes", "on"}


VALID_DRIVER_STATUSES = {"Available", "Busy", "Offline", "Repositioning"}


def import_drivers_csv(
    db: Session,
    csv_path: Path | None = None,
) -> DatasetImportSummary:
    """Import drivers from `data/drivers.csv` into PostgreSQL idempotently."""
    path = Path(csv_path) if csv_path is not None else DEFAULT_DATA_DIR / "drivers.csv"
    if not path.exists():
        raise FileNotFoundError(f"Drivers CSV not found: {path}")

    summary = DatasetImportSummary(dataset="drivers")
    valid_zone_ids: set[str] = set(db.scalars(select(Zone.id)).all())
    existing_by_id: dict[str, Driver] = {
        drv.id: drv for drv in db.scalars(select(Driver)).all()
    }
    seen_in_csv: set[str] = set()

    try:
        with path.open("r", encoding="utf-8", newline="") as handle:
            reader = csv.DictReader(handle)
            for row_num, row in enumerate(reader, start=2):
                summary.total_found += 1
                driver_id = (row.get("driver_id") or "").strip()
                zone_id = (row.get("current_zone") or "").strip()
                driver_status = (row.get("status") or "").strip()

                if not driver_id or not zone_id or not driver_status:
                    summary.add_invalid(row_num, "Missing driver_id, current_zone, or status")
                    continue
                if zone_id not in valid_zone_ids:
                    summary.add_invalid(row_num, f"Unknown current_zone '{zone_id}' (FK violation)")
                    continue
                if driver_status not in VALID_DRIVER_STATUSES:
                    summary.add_invalid(row_num, f"Invalid driver status '{driver_status}'")
                    continue
                if driver_id in seen_in_csv:
                    summary.skipped_duplicates += 1
                    continue
                seen_in_csv.add(driver_id)

                willing = _parse_bool_str(row.get("willing_to_reposition"))
                existing = existing_by_id.get(driver_id)
                if existing is not None:
                    if (
                        existing.current_zone_id == zone_id
                        and existing.status == driver_status
                        and existing.willing_to_reposition == willing
                    ):
                        summary.skipped_duplicates += 1
                    else:
                        existing.current_zone_id = zone_id
                        existing.status = driver_status
                        existing.willing_to_reposition = willing
                        summary.updated += 1
                else:
                    drv = Driver(
                        id=driver_id,
                        current_zone_id=zone_id,
                        status=driver_status,
                        willing_to_reposition=willing,
                    )
                    db.add(drv)
                    existing_by_id[driver_id] = drv
                    summary.inserted += 1

        db.commit()
    except (SQLAlchemyError, OSError) as exc:
        db.rollback()
        summary.errors.append(str(exc))
        logger.error("[drivers] Import failed, transaction rolled back: %s", exc)
        raise

    return summary


def import_predictions_csv(
    db: Session,
    csv_path: Path | None = None,
) -> DatasetImportSummary:
    """Import predictions from `data/predictions.csv` into PostgreSQL idempotently."""
    path = Path(csv_path) if csv_path is not None else DEFAULT_DATA_DIR / "predictions.csv"
    if not path.exists():
        raise FileNotFoundError(f"Predictions CSV not found: {path}")

    summary = DatasetImportSummary(dataset="predictions")
    valid_zone_ids: set[str] = set(db.scalars(select(Zone.id)).all())
    existing_keys: set[tuple[datetime, str]] = {
        (_normalize_key_dt(ts), z_id)
        for ts, z_id in db.execute(select(Prediction.timestamp, Prediction.zone_id)).all()
    }

    try:
        with path.open("r", encoding="utf-8", newline="") as handle:
            reader = csv.DictReader(handle)
            for row_num, row in enumerate(reader, start=2):
                summary.total_found += 1
                zone_id = (row.get("zone_id") or "").strip()
                if not zone_id:
                    summary.add_invalid(row_num, "Missing zone_id")
                    continue
                if zone_id not in valid_zone_ids:
                    summary.add_invalid(row_num, f"Unknown zone_id '{zone_id}' (FK violation)")
                    continue

                try:
                    ts = parse_kolkata_timestamp(row.get("timestamp") or "")
                    raw_demand = (row.get("predicted_demand") or "").strip()
                    if not raw_demand:
                        raise ValueError("Missing predicted_demand")
                    predicted_demand = float(raw_demand)
                    if predicted_demand < 0.0:
                        raise ValueError(f"predicted_demand must be >= 0, got {predicted_demand}")
                except ValueError as exc:
                    summary.add_invalid(row_num, str(exc))
                    continue

                key = (_normalize_key_dt(ts), zone_id)
                if key in existing_keys:
                    summary.skipped_duplicates += 1
                    continue
                existing_keys.add(key)

                db.add(
                    Prediction(
                        timestamp=ts,
                        zone_id=zone_id,
                        predicted_demand=predicted_demand,
                        event_influence=_parse_bool_str(row.get("event_influence")),
                    )
                )
                summary.inserted += 1

        db.commit()
    except (SQLAlchemyError, OSError) as exc:
        db.rollback()
        summary.errors.append(str(exc))
        logger.error("[predictions] Import failed, transaction rolled back: %s", exc)
        raise

    return summary


def import_all_csv_datasets(
    db: Session,
    data_dir: Path | None = None,
) -> FullImportSummary:
    """Run the full CSV import in dependency order."""
    base_dir = Path(data_dir) if data_dir is not None else DEFAULT_DATA_DIR
    zones_summary = import_zones_csv(db, base_dir / "zones.csv")
    events_summary = import_events_csv(db, base_dir / "events.csv")
    demand_summary = import_historical_demand_csv(db, base_dir / "historical_demand.csv")
    drivers_path = base_dir / "drivers.csv"
    predictions_path = base_dir / "predictions.csv"
    drivers_summary = import_drivers_csv(db, drivers_path) if drivers_path.exists() else None
    predictions_summary = (
        import_predictions_csv(db, predictions_path) if predictions_path.exists() else None
    )
    return FullImportSummary(
        zones=zones_summary,
        events=events_summary,
        historical_demand=demand_summary,
        drivers=drivers_summary,
        predictions=predictions_summary,
    )


def _format_summary(summary: DatasetImportSummary) -> str:
    lines = [
        f"[{summary.dataset}] total={summary.total_found}, "
        f"inserted={summary.inserted}, updated={summary.updated}, "
        f"skipped_duplicates={summary.skipped_duplicates}, "
        f"invalid={summary.invalid}, errors={len(summary.errors)}"
    ]
    for item in summary.invalid_rows[:20]:
        lines.append(f"  - Row {item.row_number}: {item.reason}")
    if len(summary.invalid_rows) > 20:
        lines.append(f"  - ... and {len(summary.invalid_rows) - 20} more invalid rows")
    for err in summary.errors:
        lines.append(f"  - ERROR: {err}")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Import RideWise CSV datasets into PostgreSQL + PostGIS."
    )
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=DEFAULT_DATA_DIR,
        help="Directory containing zones.csv, events.csv, and historical_demand.csv",
    )
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    session_factory = get_session_factory()
    with session_factory() as db:
        result = import_all_csv_datasets(db, data_dir=args.data_dir)

    print(_format_summary(result.zones))
    print(_format_summary(result.events))
    print(_format_summary(result.historical_demand))
    if result.drivers is not None:
        print(_format_summary(result.drivers))
    if result.predictions is not None:
        print(_format_summary(result.predictions))


if __name__ == "__main__":
    main()
