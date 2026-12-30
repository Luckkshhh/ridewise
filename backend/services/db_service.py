"""Reusable PostgreSQL + PostGIS database and spatial query services.

Provides read/write helpers aligned with the six existing RideWise endpoints
plus SRID 4326 spatial queries (radius search, nearest zones, geographic
distance). Straight-line PostGIS distance is strictly for spatial analytics
and lookup — it never replaces Dijkstra road distance inside `reposition.py`.
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import hmac
import re
from typing import Sequence

from geoalchemy2 import Geography
from sqlalchemy import Select, cast, func, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from models.db_models import (
    DEFAULT_SRID,
    ControllerCredential,
    Driver,
    DriverCredential,
    DriverResponse,
    Event,
    HistoricalDemand,
    Prediction,
    RepositionRecommendation,
    Zone,
)
from models.schemas import (
    DriverRecord,
    EventRecord,
    PredictionRecord,
    RepositionRecommendationDBBase,
    ZoneDistanceResult,
    ZoneInput,
)


class DatabaseQueryError(RuntimeError):
    """Raised when a database query or transaction fails."""


def build_point_geometry(longitude: float, latitude: float, srid: int = DEFAULT_SRID):
    """Build a PostGIS POINT geometry expression in SRID 4326 (lon, lat order)."""
    if not (-90.0 <= latitude <= 90.0):
        raise ValueError(f"latitude must be between -90 and 90, got {latitude}")
    if not (-180.0 <= longitude <= 180.0):
        raise ValueError(f"longitude must be between -180 and 180, got {longitude}")
    return func.ST_SetSRID(func.ST_MakePoint(longitude, latitude), srid)


def build_point_wkt(longitude: float, latitude: float) -> str:
    """Return EWKT string for a WGS 84 (SRID 4326) point."""
    if not (-90.0 <= latitude <= 90.0):
        raise ValueError(f"latitude must be between -90 and 90, got {latitude}")
    if not (-180.0 <= longitude <= 180.0):
        raise ValueError(f"longitude must be between -180 and 180, got {longitude}")
    return f"SRID={DEFAULT_SRID};POINT({longitude} {latitude})"


# ---------------------------------------------------------------------------
# PostGIS spatial query helpers (SRID 4326 / WGS 84 Geography calculations)
# ---------------------------------------------------------------------------


def find_zones_within_radius_km(
    db: Session,
    latitude: float,
    longitude: float,
    radius_km: float,
) -> list[ZoneDistanceResult]:
    """Return all zones within `radius_km` of (latitude, longitude), nearest first."""
    if radius_km < 0:
        raise ValueError(f"radius_km must be non-negative, got {radius_km}")

    origin_geog = cast(build_point_geometry(longitude, latitude), Geography)
    zone_geog = cast(Zone.location, Geography)
    distance_meters = func.ST_Distance(zone_geog, origin_geog).label("distance_meters")

    stmt = (
        select(
            Zone.id,
            Zone.name,
            Zone.latitude,
            Zone.longitude,
            distance_meters,
        )
        .where(func.ST_DWithin(zone_geog, origin_geog, radius_km * 1000.0))
        .order_by(distance_meters.asc())
    )
    try:
        rows = db.execute(stmt).all()
    except SQLAlchemyError as exc:
        raise DatabaseQueryError(f"Spatial radius query failed: {exc}") from exc

    return [
        ZoneDistanceResult(
            zone_id=row.id,
            zone_name=row.name,
            latitude=row.latitude,
            longitude=row.longitude,
            distance_km=round(float(row.distance_meters) / 1000.0, 3),
        )
        for row in rows
    ]


def find_nearest_zones(
    db: Session,
    latitude: float,
    longitude: float,
    limit: int = 5,
) -> list[ZoneDistanceResult]:
    """Return the `limit` closest zones to (latitude, longitude) using PostGIS."""
    if limit <= 0:
        raise ValueError(f"limit must be positive, got {limit}")

    origin_geog = cast(build_point_geometry(longitude, latitude), Geography)
    zone_geog = cast(Zone.location, Geography)
    distance_meters = func.ST_Distance(zone_geog, origin_geog).label("distance_meters")

    stmt = (
        select(
            Zone.id,
            Zone.name,
            Zone.latitude,
            Zone.longitude,
            distance_meters,
        )
        .order_by(distance_meters.asc())
        .limit(limit)
    )
    try:
        rows = db.execute(stmt).all()
    except SQLAlchemyError as exc:
        raise DatabaseQueryError(f"Nearest-zone spatial query failed: {exc}") from exc

    return [
        ZoneDistanceResult(
            zone_id=row.id,
            zone_name=row.name,
            latitude=row.latitude,
            longitude=row.longitude,
            distance_km=round(float(row.distance_meters) / 1000.0, 3),
        )
        for row in rows
    ]


def calculate_zone_distance_km(
    db: Session,
    from_zone_id: str,
    to_zone_id: str,
) -> float | None:
    """Compute ellipsoidal geographic distance (km) between two stored zones.

    Returns None if either zone does not exist. Note: intended for spatial
    queries/analytics only, not as a substitute for Dijkstra road distance.
    """
    source_zone = Zone.__table__.alias("source_zone")
    dest_zone = Zone.__table__.alias("dest_zone")

    stmt = select(
        (
            func.ST_Distance(
                cast(source_zone.c.location, Geography),
                cast(dest_zone.c.location, Geography),
            )
            / 1000.0
        ).label("distance_km")
    ).where(
        source_zone.c.id == from_zone_id,
        dest_zone.c.id == to_zone_id,
    )
    try:
        distance = db.execute(stmt).scalar_one_or_none()
    except SQLAlchemyError as exc:
        raise DatabaseQueryError(f"Zone distance spatial query failed: {exc}") from exc

    return round(float(distance), 3) if distance is not None else None


# ---------------------------------------------------------------------------
# Entity query helpers supporting the six RideWise API endpoints
# ---------------------------------------------------------------------------


def _execute_scalars(db: Session, stmt: Select, label: str) -> list:
    try:
        return list(db.scalars(stmt).all())
    except SQLAlchemyError as exc:
        raise DatabaseQueryError(f"Database query failed while fetching {label}: {exc}") from exc


def fetch_zones(db: Session, zone_id: str | None = None) -> list[Zone]:
    """Fetch stored zones, optionally filtered by zone ID."""
    stmt = select(Zone).order_by(Zone.id.asc())
    if zone_id is not None:
        stmt = stmt.where(Zone.id == zone_id)
    return _execute_scalars(db, stmt, "zones")


def fetch_events(
    db: Session,
    zone_id: str | None = None,
    category: str | None = None,
    data_status: str | None = None,
) -> list[Event]:
    """Fetch stored events with optional zone, category, and data_status filters."""
    stmt = select(Event).order_by(Event.event_datetime.asc(), Event.id.asc())
    if zone_id is not None:
        stmt = stmt.where(Event.zone_id == zone_id)
    if category is not None:
        stmt = stmt.where(Event.category == category)
    if data_status is not None:
        stmt = stmt.where(Event.data_status == data_status)
    return _execute_scalars(db, stmt, "events")


def fetch_historical_demand(
    db: Session,
    zone_id: str | None = None,
    start_time: datetime | None = None,
    end_time: datetime | None = None,
    data_status: str | None = None,
) -> list[HistoricalDemand]:
    """Fetch historical demand records with optional zone, time, and data_status bounds."""
    stmt = select(HistoricalDemand).order_by(
        HistoricalDemand.timestamp.asc(), HistoricalDemand.zone_id.asc()
    )
    if zone_id is not None:
        stmt = stmt.where(HistoricalDemand.zone_id == zone_id)
    if start_time is not None:
        stmt = stmt.where(HistoricalDemand.timestamp >= start_time)
    if end_time is not None:
        stmt = stmt.where(HistoricalDemand.timestamp <= end_time)
    if data_status is not None:
        stmt = stmt.where(HistoricalDemand.data_status == data_status)
    return _execute_scalars(db, stmt, "historical demand")


def fetch_predictions(
    db: Session,
    zone_id: str | None = None,
    start_time: datetime | None = None,
    end_time: datetime | None = None,
) -> list[Prediction]:
    """Fetch demand predictions with optional zone and time bounds."""
    stmt = select(Prediction).order_by(Prediction.timestamp.asc(), Prediction.zone_id.asc())
    if zone_id is not None:
        stmt = stmt.where(Prediction.zone_id == zone_id)
    if start_time is not None:
        stmt = stmt.where(Prediction.timestamp >= start_time)
    if end_time is not None:
        stmt = stmt.where(Prediction.timestamp <= end_time)
    return _execute_scalars(db, stmt, "predictions")


def fetch_drivers(
    db: Session,
    zone_id: str | None = None,
    status: str | None = None,
) -> list[Driver]:
    """Fetch drivers with optional current zone and status filters."""
    stmt = select(Driver).order_by(Driver.id.asc())
    if zone_id is not None:
        stmt = stmt.where(Driver.current_zone_id == zone_id)
    if status is not None:
        stmt = stmt.where(Driver.status == status)
    return _execute_scalars(db, stmt, "drivers")


def fetch_reposition_recommendations(
    db: Session,
    driver_id: str | None = None,
    source_zone_id: str | None = None,
    destination_zone_id: str | None = None,
) -> list[RepositionRecommendation]:
    """Fetch persisted repositioning recommendations."""
    stmt = select(RepositionRecommendation).order_by(
        RepositionRecommendation.created_at.desc(), RepositionRecommendation.id.desc()
    )
    if driver_id is not None:
        stmt = stmt.where(RepositionRecommendation.driver_id == driver_id)
    if source_zone_id is not None:
        stmt = stmt.where(RepositionRecommendation.source_zone_id == source_zone_id)
    if destination_zone_id is not None:
        stmt = stmt.where(RepositionRecommendation.destination_zone_id == destination_zone_id)
    return _execute_scalars(db, stmt, "reposition recommendations")


def save_predictions_upsert(
    db: Session,
    items: Sequence[PredictionRecord],
) -> int:
    """Persist predictions in PostgreSQL, updating existing (timestamp, zone_id) rows."""
    if not items:
        return 0

    try:
        timestamps = {item.timestamp for item in items}
        existing_rows = list(
            db.scalars(
                select(Prediction).where(Prediction.timestamp.in_(timestamps))
            ).all()
        )
        existing_by_key = {(row.timestamp, row.zone_id): row for row in existing_rows}

        saved = 0
        for item in items:
            key = (item.timestamp, item.zone_id)
            existing = existing_by_key.get(key)
            if existing is not None:
                existing.predicted_demand = float(item.predicted_demand)
                existing.event_influence = bool(item.event_influence)
            else:
                db.add(
                    Prediction(
                        timestamp=item.timestamp,
                        zone_id=item.zone_id,
                        predicted_demand=float(item.predicted_demand),
                        event_influence=bool(item.event_influence),
                    )
                )
            saved += 1

        db.commit()
        return saved
    except SQLAlchemyError as exc:
        db.rollback()
        raise DatabaseQueryError(f"Failed to persist predictions: {exc}") from exc


def save_reposition_recommendations(
    db: Session,
    items: Sequence[RepositionRecommendationDBBase],
) -> list[RepositionRecommendation]:
    """Persist repositioning recommendations without mutating driver statuses."""
    records = [
        RepositionRecommendation(
            driver_id=item.driver_id,
            source_zone_id=item.source_zone_id,
            destination_zone_id=item.destination_zone_id,
            estimated_distance_km=item.estimated_distance_km,
            priority_score=item.priority_score,
            reason=item.reason,
        )
        for item in items
    ]
    if not records:
        return []

    try:
        db.add_all(records)
        db.commit()
        for record in records:
            db.refresh(record)
    except SQLAlchemyError as exc:
        db.rollback()
        raise DatabaseQueryError(
            f"Failed to persist reposition recommendations: {exc}"
        ) from exc
    return records


def fetch_dashboard_counts(
    db: Session,
    reference_time: datetime | None = None,
) -> dict[str, int | float]:
    """Aggregate core operational counts directly in PostgreSQL for GET /dashboard."""
    ref_time = reference_time if reference_time is not None else datetime.now(timezone.utc)
    try:
        total_zones = db.execute(select(func.count(Zone.id))).scalar_one()
        total_drivers = db.execute(select(func.count(Driver.id))).scalar_one()
        status_rows = db.execute(
            select(Driver.status, func.count(Driver.id)).group_by(Driver.status)
        ).all()
        status_counts = {row[0]: int(row[1]) for row in status_rows}
        upcoming_events = db.execute(
            select(func.count(Event.id)).where(Event.event_datetime >= ref_time)
        ).scalar_one()
        total_predicted_demand = db.execute(
            select(func.coalesce(func.sum(Prediction.predicted_demand), 0.0))
        ).scalar_one()
        total_recommendations = db.execute(
            select(func.count(RepositionRecommendation.id))
        ).scalar_one()
    except SQLAlchemyError as exc:
        raise DatabaseQueryError(f"Failed to aggregate dashboard counts: {exc}") from exc

    return {
        "total_zones": int(total_zones),
        "total_drivers": int(total_drivers),
        "available_drivers": status_counts.get("Available", 0),
        "busy_drivers": status_counts.get("Busy", 0),
        "offline_drivers": status_counts.get("Offline", 0),
        "repositioning_drivers": status_counts.get("Repositioning", 0),
        "upcoming_event_count": int(upcoming_events),
        "total_predicted_demand": round(float(total_predicted_demand), 2),
        "total_recommendations": int(total_recommendations),
    }


def load_api_inputs_from_db(
    db: Session,
    reference_time: datetime | None = None,
    default_max_capacity: int = 50,
) -> tuple[list[ZoneInput], list[PredictionRecord], list[DriverRecord], list[EventRecord]]:
    """Load ORM entities from PostgreSQL and map them to API/algorithm schemas."""
    ref_time = reference_time if reference_time is not None else datetime.now(timezone.utc)
    db_zones = fetch_zones(db)
    db_predictions = fetch_predictions(db)
    db_drivers = fetch_drivers(db)
    db_events = fetch_events(db)

    latest_pred_by_zone: dict[str, Prediction] = {}
    for pred in db_predictions:
        latest_pred_by_zone[pred.zone_id] = pred

    available_counts: dict[str, int] = {}
    for drv in db_drivers:
        if drv.status == "Available":
            available_counts[drv.current_zone_id] = available_counts.get(drv.current_zone_id, 0) + 1

    zones = [
        ZoneInput(
            zone_id=z.id,
            name=z.name,
            latitude=z.latitude,
            longitude=z.longitude,
            available_drivers=available_counts.get(z.id, 0),
            required_drivers=0,
            max_capacity=default_max_capacity,
        )
        for z in db_zones
    ]

    predictions = [
        PredictionRecord(
            zone_id=p.zone_id,
            predicted_demand=p.predicted_demand,
            timestamp=p.timestamp,
            event_influence=p.event_influence,
        )
        for p in latest_pred_by_zone.values()
    ]

    drivers = [
        DriverRecord(
            driver_id=d.id,
            current_zone=d.current_zone_id,
            status=d.status,  # type: ignore[arg-type]
            willing_to_reposition=d.willing_to_reposition,
        )
        for d in db_drivers
    ]

    events: list[EventRecord] = []
    for ev in db_events:
        start_dt = ev.event_datetime
        end_dt = ev.end_datetime or start_dt
        if ref_time < start_dt:
            ev_status = "upcoming"
        elif ref_time <= end_dt:
            ev_status = "ongoing"
        else:
            ev_status = "completed"
        events.append(
            EventRecord(
                event_id=ev.id,
                name=ev.name,
                category=ev.category,  # type: ignore[arg-type]
                venue=ev.venue,
                zone_id=ev.zone_id,
                latitude=ev.latitude,
                longitude=ev.longitude,
                date=start_dt.strftime("%Y-%m-%d"),
                start_time=start_dt.strftime("%H:%M"),
                end_time=end_dt.strftime("%H:%M"),
                estimated_attendance=ev.estimated_attendance,
                attendance_source=ev.attendance_source,
                source_url=ev.source_url,
                data_status=ev.data_status,
                status=ev_status,  # type: ignore[arg-type]
            )
        )

    return zones, predictions, drivers, events


def update_driver_status(
    db: Session,
    driver_id: str,
    status: str | None = None,
    willing_to_reposition: bool | None = None,
    current_zone_id: str | None = None,
) -> Driver:
    """Validate and persist driver status, willingness, or zone updates in PostgreSQL."""
    cleaned_id = driver_id.strip().upper()
    valid_statuses = {"Available", "Busy", "Offline", "Repositioning"}
    if status is not None and status not in valid_statuses:
        raise ValueError(f"Invalid driver status '{status}'. Must be one of {sorted(valid_statuses)}")

    try:
        driver = db.get(Driver, cleaned_id)
        if driver is None:
            raise LookupError(f"Unknown driver_id '{cleaned_id}'")

        if current_zone_id is not None:
            if db.get(Zone, current_zone_id) is None:
                raise ValueError(f"Unknown zone_id '{current_zone_id}'")
            driver.current_zone_id = current_zone_id
        if status is not None:
            driver.status = status
        if willing_to_reposition is not None:
            driver.willing_to_reposition = willing_to_reposition

        db.commit()
        db.refresh(driver)
        return driver
    except SQLAlchemyError as exc:
        db.rollback()
        raise DatabaseQueryError(f"Failed to update driver '{cleaned_id}': {exc}") from exc


def _hash_pin(pin: str) -> str:
    return hashlib.sha256(pin.strip().encode("utf-8")).hexdigest()


_DRIVER_ID_RE = re.compile(r"^KA-D(\d+)$")
_CONTROLLER_ID_RE = re.compile(r"^KA-C(\d+)$")


def _generate_next_driver_id(db: Session) -> str:
    """Generate the next unique sequential `KA-D###` ID across all driver tables."""
    # Prevent simultaneous registrations from picking the same ID inside a transaction.
    if db.bind is not None and db.bind.dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(hashtext('ridewise_driver_id_gen'))"))

    existing_ids: set[str] = set()
    existing_ids.update(db.scalars(select(Driver.id)).all())
    existing_ids.update(db.scalars(select(DriverCredential.driver_id)).all())
    existing_ids.update(db.scalars(select(DriverResponse.driver_id)).all())

    max_num = 0
    for item in existing_ids:
        match = _DRIVER_ID_RE.match(item.strip().upper())
        if match:
            max_num = max(max_num, int(match.group(1)))

    next_num = max_num + 1
    while True:
        candidate = f"KA-D{next_num:03d}"
        if candidate not in existing_ids:
            return candidate
        next_num += 1


def _generate_next_controller_id(db: Session) -> str:
    """Generate the next unique sequential `KA-C###` controller ID."""
    if db.bind is not None and db.bind.dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(hashtext('ridewise_controller_id_gen'))"))

    existing_ids = set(db.scalars(select(ControllerCredential.controller_id)).all())
    max_num = 0
    for item in existing_ids:
        match = _CONTROLLER_ID_RE.match(item.strip().upper())
        if match:
            max_num = max(max_num, int(match.group(1)))

    next_num = max_num + 1
    while True:
        candidate = f"KA-C{next_num:03d}"
        if candidate not in existing_ids:
            return candidate
        next_num += 1


def register_user_credential(
    db: Session,
    login_name: str,
    password: str,
    role: str = "driver",
) -> dict[str, str]:
    """Create a driver or controller account and generate its prefixed ID."""
    cleaned_name = login_name.strip()
    cleaned_pw = password.strip()
    if not cleaned_name or not cleaned_pw:
        raise ValueError("Login name and password are required")
    if role not in {"driver", "operator"}:
        raise ValueError("Role must be 'driver' or 'operator'")

    try:
        existing_driver_name = db.scalar(
            select(DriverCredential).where(
                func.lower(DriverCredential.login_name) == cleaned_name.lower()
            )
        )
        existing_controller_name = db.scalar(
            select(ControllerCredential).where(
                func.lower(ControllerCredential.login_name) == cleaned_name.lower()
            )
        )
        if existing_driver_name is not None or existing_controller_name is not None:
            raise ValueError(f"Login name '{cleaned_name}' is already registered")

        if role == "operator":
            account_id = _generate_next_controller_id(db)
            credential = ControllerCredential(
                controller_id=account_id,
                login_name=cleaned_name,
                pin_hash=_hash_pin(cleaned_pw),
                last_login_at=datetime.now(timezone.utc),
            )
            result = {"controllerId": account_id, "loginName": cleaned_name, "role": role}
        else:
            account_id = _generate_next_driver_id(db)
            default_zone = db.scalar(select(Zone.id).order_by(Zone.id.asc()).limit(1))
            if default_zone is None:
                raise ValueError("Cannot create a driver account: no zones are configured")
            db.add(
                Driver(
                    id=account_id,
                    current_zone_id=default_zone,
                    status="Available",
                    willing_to_reposition=True,
                )
            )
            db.flush()
            credential = DriverCredential(
                driver_id=account_id,
                login_name=cleaned_name,
                pin_hash=_hash_pin(cleaned_pw),
                last_login_at=datetime.now(timezone.utc),
            )
            result = {"driverId": account_id, "loginName": cleaned_name, "role": role}

        db.add(credential)
        db.commit()
        return result
    except SQLAlchemyError as exc:
        db.rollback()
        raise DatabaseQueryError(f"Signup failed: {exc}") from exc


def authenticate_and_store_driver_login(
    db: Session,
    identifier: str,
    secret: str,
    role: str | None = None,
) -> dict[str, str] | None:
    """Authenticate against the driver or controller credential table."""
    cleaned_id = identifier.strip()
    cleaned_secret = secret.strip()
    if not cleaned_id or not cleaned_secret:
        return None

    try:
        secret_hash = _hash_pin(cleaned_secret)
        if role == "operator":
            cred = db.scalar(
                select(ControllerCredential).where(
                    func.lower(ControllerCredential.login_name) == cleaned_id.lower()
                )
            )
        else:
            cred = db.scalar(
                select(DriverCredential).where(
                    func.lower(DriverCredential.login_name) == cleaned_id.lower()
                )
            )
        if cred is None and role != "operator":
            cred = db.get(DriverCredential, cleaned_id.upper())

        if cred is None:
            return None
        if not hmac.compare_digest(cred.pin_hash, secret_hash):
            return None

        cred.last_login_at = datetime.now(timezone.utc)
        db.commit()
        if role == "operator":
            return {
                "controllerId": cred.controller_id,
                "loginName": cred.login_name or cred.controller_id,
                "role": "operator",
            }
        return {
            "driverId": cred.driver_id,
            "loginName": cred.login_name or cred.driver_id,
            "role": "driver",
        }
    except SQLAlchemyError as exc:
        db.rollback()
        raise DatabaseQueryError(f"Driver login failed: {exc}") from exc


def verify_driver_identity(
    db: Session,
    login_name: str,
    driver_id: str,
) -> dict[str, str] | None:
    """Verify a driver's login name and ID against `driver_credentials`."""
    cleaned_name = login_name.strip()
    cleaned_id = driver_id.strip().upper()
    if not cleaned_name or not cleaned_id:
        return None

    try:
        cred = db.scalar(
            select(DriverCredential).where(
                func.lower(DriverCredential.login_name) == cleaned_name.lower(),
                DriverCredential.driver_id == cleaned_id,
            )
        )
        if cred is None:
            return None
        return {
            "driverId": cred.driver_id,
            "loginName": cred.login_name or cred.driver_id,
            "role": "driver",
        }
    except SQLAlchemyError as exc:
        raise DatabaseQueryError(f"Identity verification failed: {exc}") from exc


def verify_controller_identity(db: Session, login_name: str) -> dict[str, str] | None:
    """Look up a Control Centre account by its unique login name."""
    cleaned_name = login_name.strip()
    if not cleaned_name:
        return None

    try:
        cred = db.scalar(
            select(ControllerCredential).where(
                func.lower(ControllerCredential.login_name) == cleaned_name.lower()
            )
        )
        if cred is None:
            return None
        return {
            "controllerId": cred.controller_id,
            "loginName": cred.login_name or cred.controller_id,
            "role": "operator",
        }
    except SQLAlchemyError as exc:
        raise DatabaseQueryError(f"Controller identity verification failed: {exc}") from exc


def reset_driver_password(
    db: Session,
    login_name: str,
    driver_id: str,
    new_password: str,
) -> bool:
    """Reset a driver's password after verifying login name and driver ID."""
    cleaned_name = login_name.strip()
    cleaned_id = driver_id.strip().upper()
    cleaned_pw = new_password.strip()
    if not cleaned_name or not cleaned_id or not cleaned_pw:
        return False

    try:
        cred = db.scalar(
            select(DriverCredential).where(
                func.lower(DriverCredential.login_name) == cleaned_name.lower(),
                DriverCredential.driver_id == cleaned_id,
            )
        )
        if cred is None:
            return False
        cred.pin_hash = _hash_pin(cleaned_pw)
        db.commit()
        return True
    except SQLAlchemyError as exc:
        db.rollback()
        raise DatabaseQueryError(f"Password reset failed: {exc}") from exc


def reset_controller_password(db: Session, login_name: str, new_password: str) -> bool:
    """Reset a controller password after looking up its unique login name."""
    cleaned_name = login_name.strip()
    cleaned_pw = new_password.strip()
    if not cleaned_name or not cleaned_pw:
        return False

    try:
        cred = db.scalar(
            select(ControllerCredential).where(
                func.lower(ControllerCredential.login_name) == cleaned_name.lower()
            )
        )
        if cred is None:
            return False
        cred.pin_hash = _hash_pin(cleaned_pw)
        db.commit()
        return True
    except SQLAlchemyError as exc:
        db.rollback()
        raise DatabaseQueryError(f"Controller password reset failed: {exc}") from exc


def fetch_driver_responses(db: Session) -> dict[str, dict[str, str | None]]:
    """Return persisted driver responses keyed by driver_id."""
    try:
        rows = list(db.scalars(select(DriverResponse)).all())
    except SQLAlchemyError as exc:
        raise DatabaseQueryError(f"Failed to fetch driver responses: {exc}") from exc

    return {
        row.driver_id: {"status": row.status, "to": row.destination_zone_id}
        for row in rows
    }


def upsert_driver_response(
    db: Session,
    driver_id: str,
    response_status: str,
    destination_zone_id: str | None = None,
) -> dict[str, str | None]:
    """Persist or update a driver's response to a repositioning recommendation."""
    cleaned_id = driver_id.strip().upper()
    try:
        driver = db.get(Driver, cleaned_id)
        if driver is None:
            raise ValueError(f"Unknown driver_id '{cleaned_id}'")

        existing = db.get(DriverResponse, cleaned_id)
        if existing is None:
            existing = DriverResponse(
                driver_id=cleaned_id,
                status=response_status,
                destination_zone_id=destination_zone_id,
            )
            db.add(existing)
        else:
            existing.status = response_status
            existing.destination_zone_id = destination_zone_id

        db.commit()
        db.refresh(existing)
        return {"status": existing.status, "to": existing.destination_zone_id}
    except SQLAlchemyError as exc:
        db.rollback()
        raise DatabaseQueryError(f"Failed to save driver response: {exc}") from exc
