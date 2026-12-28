"""CSV data access layer for RideWise.

Loads zones, events, predictions, and drivers from `data/*.csv` when
PostgreSQL is not enabled.
"""

from __future__ import annotations

import csv
from datetime import datetime, timedelta, timezone
from pathlib import Path

from models.schemas import DriverRecord, EventRecord, PredictionRecord, ZoneInput
from services.distance import RoadGraph, build_default_road_graph, haversine_km

DEFAULT_DATA_DIR = Path(__file__).resolve().parent.parent / "data"
IST = timezone(timedelta(hours=5, minutes=30))


class DataNotFoundError(FileNotFoundError):
    """Raised when a required dataset file is missing."""


class DataValidationError(ValueError):
    """Raised when loaded dataset files fail schema or referential validation."""


def _parse_bool_str(raw: str | None) -> bool:
    return (raw or "").strip().lower() in {"1", "true", "yes", "on"}


class DataService:
    """Repository wrapper around RideWise CSV data files."""

    def __init__(self, data_dir: Path | None = None) -> None:
        self.data_dir = Path(data_dir) if data_dir is not None else DEFAULT_DATA_DIR

    def _read_csv_rows(self, filename: str) -> list[dict[str, str]]:
        path = self.data_dir / filename
        if not path.exists():
            raise DataNotFoundError(f"Required data file not found: {path}")
        try:
            with path.open("r", encoding="utf-8", newline="") as handle:
                return list(csv.DictReader(handle))
        except OSError as exc:
            raise DataValidationError(f"Failed reading CSV {path}: {exc}") from exc

    def load_zones(self) -> list[ZoneInput]:
        """Load and validate all zones from `zones.csv`, ensuring unique zone IDs."""
        raw_rows = self._read_csv_rows("zones.csv")
        zones: list[ZoneInput] = []
        seen: set[str] = set()
        try:
            for row in raw_rows:
                zone = ZoneInput(
                    zone_id=row["zone_id"].strip(),
                    name=row["zone_name"].strip(),
                    latitude=float(row["latitude"]),
                    longitude=float(row["longitude"]),
                    available_drivers=0,
                    required_drivers=0,
                    max_capacity=50,
                )
                if zone.zone_id in seen:
                    raise DataValidationError(f"Duplicate zone_id found: {zone.zone_id}")
                seen.add(zone.zone_id)
                zones.append(zone)
        except DataValidationError:
            raise
        except Exception as exc:
            raise DataValidationError(f"Invalid zone CSV data: {exc}") from exc
        return zones

    def load_events(
        self,
        valid_zone_ids: set[str] | None = None,
        zones: list[ZoneInput] | None = None,
        reference_time: datetime | None = None,
    ) -> list[EventRecord]:
        """Load and validate all events from `events.csv`."""
        raw_rows = self._read_csv_rows("events.csv")
        zone_list = zones if zones is not None else self.load_zones()
        ref_dt = reference_time if reference_time is not None else datetime.now(IST)
        if ref_dt.tzinfo is None:
            ref_dt = ref_dt.replace(tzinfo=IST)

        events: list[EventRecord] = []
        try:
            for row in raw_rows:
                lat_raw = (row.get("latitude") or "").strip()
                lon_raw = (row.get("longitude") or "").strip()
                lat = float(lat_raw) if lat_raw else None
                lon = float(lon_raw) if lon_raw else None

                zone_id: str | None = None
                if lat is not None and lon is not None and zone_list:
                    nearest = min(
                        zone_list,
                        key=lambda z: haversine_km(lat, lon, z.latitude, z.longitude),
                    )
                    zone_id = nearest.zone_id

                att_raw = (row.get("estimated_attendance") or "").strip()
                attendance = (
                    None if (not att_raw or att_raw.lower() == "unknown") else int(att_raw)
                )

                date_str = row["event_date"].strip()
                start_str = row["start_time"].strip()
                end_str = (row.get("end_time") or start_str).strip()
                start_dt = datetime.strptime(f"{date_str} {start_str}", "%Y-%m-%d %H:%M").replace(
                    tzinfo=IST
                )
                end_dt = datetime.strptime(f"{date_str} {end_str}", "%Y-%m-%d %H:%M").replace(
                    tzinfo=IST
                )
                if end_dt < start_dt:
                    end_dt = end_dt + timedelta(days=1)

                if ref_dt < start_dt:
                    ev_status = "upcoming"
                elif ref_dt <= end_dt:
                    ev_status = "ongoing"
                else:
                    ev_status = "completed"

                event = EventRecord(
                    event_id=row["event_id"].strip(),
                    name=row["event_name"].strip(),
                    category=row["event_type"].strip(),  # type: ignore[arg-type]
                    venue=row["venue"].strip(),
                    zone_id=zone_id,
                    latitude=lat,
                    longitude=lon,
                    date=date_str,
                    start_time=start_str,
                    end_time=end_str,
                    estimated_attendance=attendance,
                    attendance_source=(row.get("attendance_source") or "").strip() or None,
                    source_url=(row.get("source_url") or "").strip() or None,
                    data_status=(row.get("data_status") or "").strip() or None,
                    status=ev_status,  # type: ignore[arg-type]
                )
                if valid_zone_ids is not None and event.zone_id is not None and event.zone_id not in valid_zone_ids:
                    raise DataValidationError(
                        f"Event {event.event_id} references unknown zone_id '{event.zone_id}'"
                    )
                events.append(event)
        except DataValidationError:
            raise
        except Exception as exc:
            raise DataValidationError(f"Invalid event CSV data: {exc}") from exc
        return events

    def load_predictions(
        self, valid_zone_ids: set[str] | None = None
    ) -> list[PredictionRecord]:
        """Load and validate 15-minute demand predictions from `predictions.csv`."""
        raw_rows = self._read_csv_rows("predictions.csv")
        try:
            predictions = [
                PredictionRecord(
                    zone_id=row["zone_id"].strip(),
                    predicted_demand=float(row["predicted_demand"]),
                    timestamp=datetime.fromisoformat(row["timestamp"].strip()),
                    event_influence=_parse_bool_str(row.get("event_influence")),
                    event_influence_factor=float(row.get("event_influence_factor") or 0.0),
                    related_event_id=(row.get("related_event_id") or "").strip() or None,
                )
                for row in raw_rows
            ]
        except Exception as exc:
            raise DataValidationError(f"Invalid prediction CSV data: {exc}") from exc

        if valid_zone_ids is not None:
            for prediction in predictions:
                if prediction.zone_id not in valid_zone_ids:
                    raise DataValidationError(
                        f"Prediction references unknown zone_id '{prediction.zone_id}'"
                    )
        return predictions

    def load_drivers(self, valid_zone_ids: set[str] | None = None) -> list[DriverRecord]:
        """Load and validate all drivers from `drivers.csv`."""
        raw_rows = self._read_csv_rows("drivers.csv")
        try:
            drivers = [
                DriverRecord(
                    driver_id=row["driver_id"].strip(),
                    current_zone=row["current_zone"].strip(),
                    status=row["status"].strip(),  # type: ignore[arg-type]
                    willing_to_reposition=_parse_bool_str(row.get("willing_to_reposition")),
                )
                for row in raw_rows
            ]
        except Exception as exc:
            raise DataValidationError(f"Invalid driver CSV data: {exc}") from exc

        seen_ids: set[str] = set()
        for driver in drivers:
            if driver.driver_id in seen_ids:
                raise DataValidationError(f"Duplicate driver_id found: {driver.driver_id}")
            seen_ids.add(driver.driver_id)
            if valid_zone_ids is not None and driver.current_zone not in valid_zone_ids:
                raise DataValidationError(
                    f"Driver {driver.driver_id} references unknown zone_id '{driver.current_zone}'"
                )
        return drivers

    def load_road_graph(self, zone_ids: set[str] | None = None) -> RoadGraph:
        """Load the configurable road network graph (decoupled from algorithms)."""
        return build_default_road_graph(zone_ids=zone_ids)

    def load_all(
        self,
    ) -> tuple[
        list[ZoneInput],
        list[PredictionRecord],
        list[DriverRecord],
        list[EventRecord],
        RoadGraph,
    ]:
        """Load and cross-validate all datasets together."""
        zones = self.load_zones()
        valid_zone_ids = {zone.zone_id for zone in zones}
        predictions = self.load_predictions(valid_zone_ids=valid_zone_ids)
        drivers = self.load_drivers(valid_zone_ids=valid_zone_ids)
        events = self.load_events(valid_zone_ids=valid_zone_ids, zones=zones)
        road_graph = self.load_road_graph(zone_ids=valid_zone_ids)
        return zones, predictions, drivers, events, road_graph
