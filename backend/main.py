"""FastAPI entrypoint for the RideWise backend.

Contains route definitions and HTTP error translation only. All repositioning,
priority scoring, distance calculations, and ML predictions live in
`reposition.py` and `services/`.
"""

from __future__ import annotations

import math
from collections.abc import Generator
from datetime import datetime, timedelta, timezone

from fastapi import Depends, FastAPI, HTTPException, Query, WebSocket, WebSocketDisconnect, status
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.orm import Session

from database.config import get_database_settings
from database.session import check_database_connection, get_db
from models.schemas import (
    DashboardResponse,
    DriverFrontendRecord,
    DriverOfferResponsePayload,
    DriverStatusUpdatePayload,
    EventRecord,
    EventStatus,
    ForgotPasswordResetRequest,
    ForgotPasswordVerifyRequest,
    LoginRequest,
    LoginResponse,
    PredictionRecord,
    RepositionRecommendationDBBase,
    RepositionRequest,
    RepositionResponse,
    SignupRequest,
    ZoneDashboardSummary,
    ZoneResponse,
)
from reposition import (
    DEFAULT_MAX_REPOSITION_KM,
    active_events_at,
    build_zone_states,
    generate_recommendations,
)
from services.data_service import DataNotFoundError, DataService, DataValidationError
from services.db_service import (
    DatabaseQueryError,
    authenticate_and_store_driver_login,
    fetch_driver_responses,
    find_nearest_zones,
    load_api_inputs_from_db,
    register_user_credential,
    reset_controller_password,
    reset_driver_password,
    save_reposition_recommendations,
    update_driver_status,
    upsert_driver_response,
    verify_controller_identity,
    verify_driver_identity,
)
from services.distance import RoadGraph
from services import ml_service
from services.logging_setup import get_logger
from services.demo_fleet import DEMO_PREFIX, make_demo_fleet
from services.ws_manager import ws_manager

IST = timezone(timedelta(hours=5, minutes=30))
logger = get_logger()

app = FastAPI(
    title="RideWise API",
    description=(
        "Event-aware ride demand prediction and smart driver repositioning backend "
        "for Bengaluru."
    ),
    version="1.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

data_service = DataService()
app.state.db_settings = get_database_settings()

DRIVER_STATUS_TO_FRONTEND: dict[str, str] = {
    "Available": "available",
    "Busy": "on trip",
    "Offline": "offline",
    "Repositioning": "repositioning",
}

FRONTEND_TO_DRIVER_STATUS: dict[str, str] = {
    "available": "Available",
    "on trip": "Busy",
    "offline": "Offline",
    "repositioning": "Repositioning",
}


def _hhmm_to_decimal_hour(hhmm: str) -> float:
    parts = hhmm.strip().split(":")
    h = int(parts[0])
    m = int(parts[1]) if len(parts) > 1 else 0
    return round(h + m / 60.0, 2)


def get_optional_db() -> Generator[Session | None, None, None]:
    """Yield a PostgreSQL Session when USE_DATABASE_BACKEND=true, else None."""
    if not app.state.db_settings.use_database_backend:
        yield None
        return
    yield from get_db()


def _load_validated_data(db: Session | None = None):
    if db is not None:
        try:
            zones, predictions, drivers, events = load_api_inputs_from_db(db)
            road_graph = data_service.load_road_graph(zones)
            return zones, predictions, drivers, events, road_graph
        except DatabaseQueryError as exc:
            logger.exception("Database read failed while loading API inputs")
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=str(exc),
            ) from exc
    try:
        return data_service.load_all()
    except DataNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(exc),
        ) from exc
    except DataValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(exc),
        ) from exc


def _validate_zone_filter(zone_id: str | None, valid_zone_ids: set[str]) -> None:
    if zone_id is not None and zone_id not in valid_zone_ids:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Invalid zone_id '{zone_id}'. Valid zones: {sorted(valid_zone_ids)}",
        )


@app.get("/zones", response_model=list[ZoneResponse], tags=["Zones"])
def get_zones(
    zone_id: str | None = Query(default=None, description="Optional zone ID filter"),
    db: Session | None = Depends(get_optional_db),
) -> list[ZoneResponse]:
    """Return Bengaluru zones with demand, supply, capacity, and status."""
    zones, predictions, drivers, _, _ = _load_validated_data(db)
    valid_zone_ids = {zone.zone_id for zone in zones}
    _validate_zone_filter(zone_id, valid_zone_ids)

    states = build_zone_states(zones=zones, predictions=predictions, drivers=drivers)
    results = [
        ZoneResponse(
            id=state.zone_id,
            zone_id=state.zone_id,
            name=state.name,
            lat=state.latitude,
            lng=state.longitude,
            latitude=state.latitude,
            longitude=state.longitude,
            predicted_demand=state.predicted_demand,
            available_drivers=state.available_drivers,
            required_drivers=state.required_drivers,
            fleet=state.available_drivers + state.required_drivers,
            max_capacity=state.max_capacity,
            status=state.status,
        )
        for state in states.values()
        if zone_id is None or state.zone_id == zone_id
    ]
    return results


@app.get("/events", response_model=list[EventRecord], tags=["Events"])
def get_events(
    zone_id: str | None = Query(default=None, description="Optional zone ID filter"),
    event_status: EventStatus | None = Query(
        default=None, alias="status", description="Optional event status filter"
    ),
    db: Session | None = Depends(get_optional_db),
) -> list[EventRecord]:
    """Return Bengaluru events with venue, timing, attendance, and status."""
    zones, _, _, events, _ = _load_validated_data(db)
    _validate_zone_filter(zone_id, {zone.zone_id for zone in zones})

    enriched: list[EventRecord] = []
    for event in events:
        if (zone_id is None or event.zone_id == zone_id) and (
            event_status is None or event.status == event_status
        ):
            enriched.append(
                event.model_copy(
                    update={
                        "id": event.event_id,
                        "zone": event.zone_id,
                        "lat": event.latitude,
                        "lng": event.longitude,
                        "start": _hhmm_to_decimal_hour(event.start_time),
                        "end": _hhmm_to_decimal_hour(event.end_time),
                        "attendance": event.estimated_attendance,
                    }
                )
            )
    return enriched


@app.get("/predict", tags=["Predictions"])
def get_predictions(
    zone_id: str | None = Query(default=None, description="Optional zone ID filter"),
    hour: float | None = Query(default=None, description="Decimal hour for ML forecast"),
    scenario: str | None = Query(default=None, description="'normal' or 'event'"),
    interval: int | None = Query(default=None, description="Trend interval in minutes"),
    ahead_minutes: int = Query(default=0, description="Plan-ahead: 0, 15 or 30. Uses the no-lag model and saves nothing"),
    demo: bool = Query(default=False, description="Demo scenario: predictions are not saved"),
    db: Session | None = Depends(get_optional_db),
):
    """Return zone-level 15-minute demand predictions (ML-backed when hour/scenario given)."""
    if hour is not None or scenario is not None or interval is not None:
        nolag = _check_ahead(ahead_minutes) > 0
        try:
            return ml_service.predict_for_frontend(
                db=db,
                hour=hour if hour is not None else 18.0,
                scenario=scenario or "event",
                interval_minutes=interval if interval is not None else 60,
                persist=db is not None and not demo,
                nolag=nolag,
            )
        except Exception as exc:
            logger.exception("ML prediction failed in /predict (hour=%s, scenario=%s)", hour, scenario)
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"ML prediction failed: {exc}",
            ) from exc

    zones, predictions, _, _, _ = _load_validated_data(db)
    _validate_zone_filter(zone_id, {zone.zone_id for zone in zones})

    return [
        prediction
        for prediction in predictions
        if zone_id is None or prediction.zone_id == zone_id
    ]


@app.get("/drivers", response_model=list[DriverFrontendRecord], tags=["Drivers"])
def get_drivers(
    zone_id: str | None = Query(default=None, description="Optional current zone ID filter"),
    driver_status: str | None = Query(
        default=None, alias="status", description="Optional driver status filter"
    ),
    db: Session | None = Depends(get_optional_db),
) -> list[DriverFrontendRecord]:
    """Return drivers with current zone, zone coordinates, and frontend-compatible status."""
    zones, _, drivers, _, _ = _load_validated_data(db)
    zone_by_id = {zone.zone_id: zone for zone in zones}
    _validate_zone_filter(zone_id, set(zone_by_id.keys()))

    normalized_filter = (
        FRONTEND_TO_DRIVER_STATUS.get(driver_status.lower(), driver_status)
        if driver_status is not None
        else None
    )

    results: list[DriverFrontendRecord] = []
    for driver in drivers:
        if (zone_id is None or driver.current_zone == zone_id) and (
            normalized_filter is None or driver.status == normalized_filter
        ):
            zone_obj = zone_by_id.get(driver.current_zone)
            results.append(
                DriverFrontendRecord(
                    id=driver.driver_id,
                    driver_id=driver.driver_id,
                    zone=driver.current_zone,
                    current_zone=driver.current_zone,
                    lat=zone_obj.latitude if zone_obj else 12.9716,
                    lng=zone_obj.longitude if zone_obj else 77.5946,
                    status=DRIVER_STATUS_TO_FRONTEND.get(driver.status, "available"),  # type: ignore[arg-type]
                    willing_to_reposition=driver.willing_to_reposition,
                )
            )
    return results


# Trip economics shown on driver offers. These are placeholder assumptions, not measured values.
SPEED_KMPH = 22.0
FARE_INR = 180
COST_PER_KM_INR = 5
TRIPS_PER_DRIVER_PER_HOUR = 2.0
EARNING_WINDOW_H = 2.0
INTERVALS_PER_HOUR = 4  # predicted demand is per 15 minutes


def _rides_per_hour(zone_row: dict) -> float:
    """Rides per hour one driver can expect in a zone, capped by the driver's own capacity."""
    hourly_demand = zone_row["predicted_demand"] * INTERVALS_PER_HOUR
    return min(TRIPS_PER_DRIVER_PER_HOUR, hourly_demand / max(1, zone_row["available_before"]))


AHEAD_CHOICES = (0, 15, 30)


def _check_ahead(ahead_minutes: int) -> int:
    if ahead_minutes not in AHEAD_CHOICES:
        raise HTTPException(
            status_code=422,
            detail=f"ahead_minutes must be one of {list(AHEAD_CHOICES)}",
        )
    return ahead_minutes


def _build_plan(
    db: Session | None,
    hour: float,
    scenario: str,
    max_km: float | None,
    ahead_minutes: int = 0,
    demo: bool = False,
) -> dict:
    """Forecast demand for the scenario slot and plan moves. Shared by GET /reposition endpoints.

    `hour` is the start of the demand window. With `ahead_minutes` > 0 the plan is made that many
    minutes earlier: the forecast uses the no-lag model (no demand from after the planning time)
    and a move is allowed only if its estimated travel time fits before the window starts, on top
    of the usual distance limit. With `demo` the fleet is a seeded in-memory fleet and nothing
    (fleet, predictions) is saved.
    """
    _check_ahead(ahead_minutes)
    zones, _, drivers, events, road_graph = _load_validated_data(db)

    try:
        ml_demand = ml_service.predict_zones_for_hour(
            db=db, hour=hour, scenario=scenario, persist=db is not None and not demo, nolag=ahead_minutes > 0
        )
        slot_time = ml_service.scenario_datetime(db, hour)
    except Exception as exc:
        logger.exception("ML demand prediction failed in /reposition (hour=%s, scenario=%s)", hour, scenario)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"ML demand prediction failed: {exc}",
        ) from exc

    predictions = [
        PredictionRecord(
            zone_id=z.zone_id,
            predicted_demand=float(ml_demand.get(z.zone_id, 0)),
            timestamp=slot_time,
            event_influence=(scenario == "event"),
        )
        for z in zones
    ]
    if demo:
        need = sum(s.required_drivers for s in build_zone_states(zones, predictions, drivers=[]).values())
        drivers = make_demo_fleet([z.zone_id for z in zones], need)
    reach_km = SPEED_KMPH * ahead_minutes / 60.0 if ahead_minutes else None  # farthest a driver can get in time
    limit_km = max_km if reach_km is None else reach_km if max_km is None else min(max_km, reach_km)
    result = generate_recommendations(
        zones=zones,
        predictions=predictions,
        drivers=drivers,
        events=active_events_at(events, slot_time) if scenario == "event" else [],
        road_graph=road_graph,
        reference_time=slot_time,
        max_travel_distance_km=limit_km,
    )

    rows = {row["zone_id"]: row for row in result["zones"]}
    moves: list[dict] = []
    for rec in result["recommendations"]:
        from_row, to_row = rows[rec["from_zone_id"]], rows[rec["to_zone_id"]]
        km_val = float(rec["estimated_distance_km"])
        travel_h = km_val / SPEED_KMPH
        expected_rides = round(_rides_per_hour(to_row) * max(0.0, EARNING_WINDOW_H - travel_h), 1)
        earnings = int(round(expected_rides * FARE_INR))
        cost = int(round(km_val * COST_PER_KM_INR))
        stay = int(round(_rides_per_hour(from_row) * EARNING_WINDOW_H * FARE_INR))
        moves.append(
            {
                "driverId": rec["driver_id"],
                "from": rec["from_zone_id"],
                "to": rec["to_zone_id"],
                "km": km_val,
                "travelMin": int(round(travel_h * 60)),
                "reason": rec["reason"],
                "lat": from_row["latitude"],
                "lng": from_row["longitude"],
                "driversNeeded": max(0, -to_row["gap_before"]),
                "destShort": max(0, -to_row["gap_before"]),
                "expectedRides": expected_rides,
                "earnings": earnings,
                "cost": cost,
                "stayEarnings": stay,
                "netGain": earnings - cost - stay,
                "willing": True,  # only drivers who opted in are ever moved
                "willingness": None,  # the data holds a yes/no flag, not a likelihood score
                "sourceAvailable": from_row["available_before"],
                "sourceNeeded": from_row["required_drivers"],
                "sourceReserve": 0,  # no reserve is held back: a zone gives up everything above its need
                "sourceSpare": max(0, from_row["gap_before"] - from_row["unwilling_spare"]),
            }
        )
    unmet = lambda key: sum(max(0, -row[key]) for row in result["zones"])  # requests the free drivers cannot serve
    plan = {
        "moves": moves,
        "zones": result["zones"],
        "remaining_shortages": result["remaining_shortages"],
        "max_distance_km": limit_km,
        "slot_time": slot_time.isoformat(),
        "mode": "replay",
        "ahead_minutes": ahead_minutes,
        "demo": demo,
        "unmet_before": unmet("gap_before"),
        "unmet_after": unmet("gap_after"),
        "forecast": ml_service.nolag_model_info() if ahead_minutes else {"model": ml_service.get_model_name()},
    }
    if demo:
        at = {z.zone_id: z for z in zones}
        plan["drivers"] = [
            {"id": d.driver_id, "zone": d.current_zone, "lat": at[d.current_zone].latitude, "lng": at[d.current_zone].longitude, "status": "available"}
            for d in drivers
        ]
    return plan


def _resolve_max_km(max_distance_km: float | None) -> float | None:
    return max_distance_km if max_distance_km is not None else DEFAULT_MAX_REPOSITION_KM


@app.get("/reposition", tags=["Repositioning"])
def get_reposition_moves(
    hour: float = Query(default=18.0, description="Decimal hour for demand forecast"),
    scenario: str = Query(default="event", description="'normal' or 'event'"),
    max_distance_km: float | None = Query(default=None, gt=0.0, description="Longest single move"),
    ahead_minutes: int = Query(default=0, description="Plan this many minutes before the window: 0, 15 or 30"),
    demo: bool = Query(default=False, description="Use a seeded in-memory demo fleet; nothing is saved"),
    db: Session | None = Depends(get_optional_db),
) -> list[dict]:
    """Run ML demand prediction + min-cost-flow repositioning; return the moves."""
    return _build_plan(db, hour, scenario, _resolve_max_km(max_distance_km), ahead_minutes, demo)["moves"]


@app.get("/reposition/plan", tags=["Repositioning"])
def get_reposition_plan(
    hour: float = Query(default=18.0, description="Decimal hour for demand forecast"),
    scenario: str = Query(default="event", description="'normal' or 'event'"),
    max_distance_km: float | None = Query(default=None, gt=0.0, description="Longest single move"),
    ahead_minutes: int = Query(default=0, description="Plan this many minutes before the window: 0, 15 or 30"),
    demo: bool = Query(default=False, description="Use a seeded in-memory demo fleet; nothing is saved"),
    db: Session | None = Depends(get_optional_db),
) -> dict:
    """Moves plus per-zone supply before and after, so clients show the backend's numbers."""
    return _build_plan(db, hour, scenario, _resolve_max_km(max_distance_km), ahead_minutes, demo)


@app.post("/reposition", response_model=RepositionResponse, tags=["Repositioning"])
def run_reposition(
    payload: RepositionRequest | None = None,
    db: Session | None = Depends(get_optional_db),
) -> RepositionResponse:
    """Run the event-aware Dijkstra + greedy driver repositioning workflow."""
    default_zones, default_predictions, default_drivers, default_events, default_graph = (
        _load_validated_data(db)
    )

    if payload is None:
        zones = default_zones
        predictions = default_predictions
        drivers = default_drivers
        events = default_events
        road_graph = default_graph
        weights = None
        reference_time = None
        max_distance_km = None
        demand_includes_event = True
    else:
        zones = payload.zones if payload.zones is not None else default_zones
        predictions = (
            payload.predictions if payload.predictions is not None else default_predictions
        )
        drivers = payload.drivers if payload.drivers is not None else default_drivers
        events = payload.events if payload.events is not None else default_events
        weights = payload.weights
        reference_time = payload.reference_time
        max_distance_km = payload.max_distance_km
        demand_includes_event = payload.demand_includes_event

        if payload.edges is not None:
            zone_ids = {zone.zone_id for zone in zones}
            for edge in payload.edges:
                if edge.from_zone not in zone_ids or edge.to_zone not in zone_ids:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail=(
                            f"Road edge ({edge.from_zone}, {edge.to_zone}) references "
                            "an unknown zone_id."
                        ),
                    )
            road_graph = RoadGraph.from_edges(
                [(edge.from_zone, edge.to_zone, edge.distance_km) for edge in payload.edges],
                nodes=zone_ids,
                bidirectional=True,
            )
        else:
            road_graph = default_graph

    try:
        result = generate_recommendations(
            zones=zones,
            predictions=predictions,
            drivers=drivers,
            events=events,
            road_graph=road_graph,
            weights=weights,
            reference_time=reference_time,
            max_travel_distance_km=_resolve_max_km(max_distance_km),
            demand_includes_event=demand_includes_event,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    if db is not None and payload is None and result["recommendations"]:
        zone_name_to_id = {zone.name: zone.zone_id for zone in zones}
        db_items = [
            RepositionRecommendationDBBase(
                driver_id=rec["driver_id"],
                source_zone_id=zone_name_to_id[rec["from_zone"]],
                destination_zone_id=zone_name_to_id[rec["to_zone"]],
                estimated_distance_km=rec["estimated_distance_km"],
                priority_score=rec["priority_score"],
                reason=rec["reason"],
            )
            for rec in result["recommendations"]
        ]
        save_reposition_recommendations(db, db_items)

    return RepositionResponse.model_validate(result)


@app.get("/dashboard", response_model=DashboardResponse, tags=["Dashboard"])
def get_dashboard(
    db: Session | None = Depends(get_optional_db),
) -> DashboardResponse:
    """Return aggregated operational metrics and zone-wise supply-demand summaries."""
    zones, predictions, drivers, events, road_graph = _load_validated_data(db)
    states = build_zone_states(zones=zones, predictions=predictions, drivers=drivers)
    reposition_result = generate_recommendations(
        zones=zones,
        predictions=predictions,
        drivers=drivers,
        events=events,
        road_graph=road_graph,
    )

    available_count = sum(1 for d in drivers if d.status == "Available")
    busy_count = sum(1 for d in drivers if d.status == "Busy")
    offline_count = sum(1 for d in drivers if d.status == "Offline")
    repositioning_count = sum(1 for d in drivers if d.status == "Repositioning")

    shortage_count = sum(1 for state in states.values() if state.status == "shortage")
    surplus_count = sum(1 for state in states.values() if state.status == "surplus")
    balanced_count = sum(1 for state in states.values() if state.status == "balanced")

    upcoming_events = sum(1 for event in events if event.status == "upcoming")
    total_predicted_demand = round(sum(state.predicted_demand for state in states.values()), 2)

    summaries = [
        ZoneDashboardSummary(
            zone_id=state.zone_id,
            zone_name=state.name,
            available_drivers=state.available_drivers,
            required_drivers=state.required_drivers,
            predicted_demand=state.predicted_demand,
            max_capacity=state.max_capacity,
            net_balance=state.net_balance,
            status=state.status,
        )
        for state in states.values()
    ]

    return DashboardResponse(
        total_zones=len(zones),
        total_drivers=len(drivers),
        available_drivers=available_count,
        busy_drivers=busy_count,
        offline_drivers=offline_count,
        repositioning_drivers=repositioning_count,
        shortage_zone_count=shortage_count,
        surplus_zone_count=surplus_count,
        balanced_zone_count=balanced_count,
        upcoming_event_count=upcoming_events,
        total_predicted_demand=total_predicted_demand,
        total_recommendations=int(reposition_result["total_recommendations"]),
        model=ml_service.get_model_name(),
        zone_summaries=summaries,
    )


# In-memory auth store used only when USE_DATABASE_BACKEND=false (no PostgreSQL).
_LOCAL_ACCOUNTS: dict[tuple[str, str], dict[str, str]] = {}
_LOCAL_COUNTER = {"driver": 250, "operator": 0}


def _hash_local_secret(secret: str) -> str:
    import hashlib
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()


@app.post("/signup", response_model=LoginResponse, tags=["Auth"])
def user_signup(
    payload: SignupRequest,
    db: Session | None = Depends(get_optional_db),
) -> LoginResponse:
    """Create an account with a database-generated (or local in-memory) driver/controller ID."""
    if db is None:
        role = payload.role if payload.role in ("driver", "operator") else "driver"
        name = payload.loginName.strip()
        key = (role, name.lower())
        if not name or not payload.password.strip():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="User name and password are required.",
            )
        if key in _LOCAL_ACCOUNTS:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="User name already exists.",
            )
        _LOCAL_COUNTER[role] += 1
        if role == "operator":
            acct = {
                "controllerId": f"CTRL-{_LOCAL_COUNTER[role]:03d}",
                "loginName": name,
                "role": "operator",
                "pw_hash": _hash_local_secret(payload.password.strip()),
            }
            _LOCAL_ACCOUNTS[key] = acct
            return LoginResponse(
                controllerId=acct["controllerId"],
                loginName=acct["loginName"],
                role="operator",
            )
        acct = {
            "driverId": f"KA-D{_LOCAL_COUNTER[role]:03d}",
            "loginName": name,
            "role": "driver",
            "pw_hash": _hash_local_secret(payload.password.strip()),
        }
        _LOCAL_ACCOUNTS[key] = acct
        return LoginResponse(
            driverId=acct["driverId"],
            loginName=acct["loginName"],
            role="driver",
        )
    try:
        created = register_user_credential(
            db,
            login_name=payload.loginName,
            password=payload.password,
            role=payload.role,
        )
        return LoginResponse(**created)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc


@app.post("/login", response_model=LoginResponse, tags=["Auth"])
def driver_login(
    payload: LoginRequest,
    db: Session | None = Depends(get_optional_db),
) -> LoginResponse:
    """Authenticate driver or operator via PostgreSQL (or local in-memory store when db is None)."""
    identifier = (payload.loginName or payload.driverId or "").strip()
    secret = (payload.password or payload.pin or "").strip()
    if not identifier or not secret:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid login name or password",
        )

    if db is None:
        role = payload.role if payload.role in ("driver", "operator") else "driver"
        acct = _LOCAL_ACCOUNTS.get((role, identifier.lower()))
        if acct and acct["pw_hash"] == _hash_local_secret(secret):
            return LoginResponse(
                driverId=acct.get("driverId"),
                controllerId=acct.get("controllerId"),
                loginName=acct["loginName"],
                role=role,
            )
        # Allow demo driver ID + PIN 1234 (documented in frontend/README.md) when no DB is attached.
        if role == "driver" and identifier.upper().startswith("KA-D") and secret == "1234":
            return LoginResponse(
                driverId=identifier.upper(),
                loginName=identifier.upper(),
                role="driver",
            )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid login name or password",
        )

    user = authenticate_and_store_driver_login(
        db,
        identifier=identifier,
        secret=secret,
        role=payload.role,
    )
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid login name or password",
        )
    return LoginResponse(**user)


@app.post("/forgot-password/verify", response_model=LoginResponse, tags=["Auth"])
def forgot_password_verify(
    payload: ForgotPasswordVerifyRequest,
    db: Session | None = Depends(get_optional_db),
) -> LoginResponse:
    """Verify driver or controller login name before password reset."""
    if db is not None:
        if payload.role == "operator":
            user = verify_controller_identity(db, payload.loginName)
        else:
            if not payload.driverId or not payload.driverId.strip():
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Driver ID is required",
                )
            user = verify_driver_identity(db, payload.loginName, payload.driverId)
        if user is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="User name does not match an account",
            )
        return LoginResponse(**user)

    if payload.role == "operator":
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database backend is required to verify controller accounts.",
        )
    if not payload.driverId or not payload.driverId.strip():
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Driver ID is required",
        )
    return LoginResponse(
        driverId=payload.driverId.strip().upper(),
        loginName=payload.loginName.strip(),
        role="driver",
    )


@app.post("/forgot-password/reset", tags=["Auth"])
def forgot_password_reset(
    payload: ForgotPasswordResetRequest,
    db: Session | None = Depends(get_optional_db),
) -> dict[str, str]:
    """Reset a driver or controller password after verifying its login name."""
    if db is not None:
        if payload.role == "operator":
            ok = reset_controller_password(db, payload.loginName, payload.newPassword)
        else:
            if not payload.driverId or not payload.driverId.strip():
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Driver ID is required",
                )
            ok = reset_driver_password(
                db,
                payload.loginName,
                payload.driverId,
                payload.newPassword,
            )
        if not ok:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="User name does not match an account",
            )
    elif payload.role == "operator":
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database backend is required to verify controller accounts.",
        )
    return {"status": "ok", "message": "Password updated successfully"}


@app.get("/responses", tags=["Drivers"])
def get_driver_responses(
    db: Session | None = Depends(get_optional_db),
) -> dict[str, dict[str, str | None]]:
    """Return persisted driver responses for repositioning offers."""
    if db is None:
        return {}
    return fetch_driver_responses(db)


@app.post("/responses/{driver_id}", tags=["Drivers"])
def post_driver_response(
    driver_id: str,
    payload: DriverOfferResponsePayload,
    db: Session | None = Depends(get_optional_db),
) -> dict[str, str | None]:
    """Persist a driver's accept/decline/completed response in PostgreSQL."""
    if driver_id.startswith(DEMO_PREFIX):  # demo drivers are never stored
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Demo drivers are not stored")
    if db is None:
        return {"status": payload.status, "to": payload.to}
    try:
        return upsert_driver_response(db, driver_id, payload.status, payload.to)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@app.get("/health", tags=["Health"])
def health_check() -> dict:
    """Production health check verifying PostgreSQL/PostGIS and ML model availability."""
    db_status: dict = {"connected": False, "postgis_enabled": False}
    if app.state.db_settings.use_database_backend:
        try:
            db_status = check_database_connection()
        except Exception as exc:
            db_status = {"connected": False, "error": str(exc)}

    model_status: dict = {"loaded": False}
    try:
        bundle = ml_service.load_model_bundle()
        model_status = {"loaded": True, "model_name": str(bundle.get("model_name", "unknown"))}
    except Exception as exc:
        model_status = {"loaded": False, "error": str(exc)}

    healthy = bool(model_status.get("loaded")) and (
        not app.state.db_settings.use_database_backend or bool(db_status.get("connected"))
    )
    return {
        "status": "ok" if healthy else "degraded",
        "database": db_status,
        "ml_model": model_status,
        "websocket_clients": ws_manager.connection_count,
    }


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket) -> None:
    """Live WebSocket feed for Control Centre and Driver clients."""
    await ws_manager.connect(websocket)
    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        ws_manager.disconnect(websocket)


@app.post("/drivers/{driver_id}/location", tags=["Drivers"])
async def update_driver_location(
    driver_id: str,
    payload: dict,
    db: Session | None = Depends(get_optional_db),
) -> dict:
    """Match driver GPS (latitude, longitude) to the nearest zone using PostGIS."""
    if db is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database backend is required to update driver location.",
        )

    try:
        lat = float(payload["latitude"])
        lon = float(payload["longitude"])
    except (KeyError, TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Valid numeric 'latitude' and 'longitude' are required.",
        ) from exc

    nearest = find_nearest_zones(db, latitude=lat, longitude=lon, limit=1)
    if not nearest:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No zones found.")

    best = nearest[0]
    try:
        updated = update_driver_status(db, driver_id=driver_id, current_zone_id=best.zone_id)
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc

    result = {
        "driver_id": updated.id,
        "zone": best.zone_id,
        "zone_name": best.zone_name,
        "distance_km": best.distance_km,
        "lat": lat,
        "lng": lon,
    }
    await ws_manager.broadcast("driver_location_updated", result)
    return result


@app.patch("/drivers/{driver_id}/status", tags=["Drivers"])
async def patch_driver_status(
    driver_id: str,
    payload: DriverStatusUpdatePayload,
    db: Session | None = Depends(get_optional_db),
) -> dict:
    """Persist driver status, willingness, or zone updates and broadcast over WebSocket."""
    if db is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database backend is required to update driver status.",
        )

    normalized_status = (
        FRONTEND_TO_DRIVER_STATUS.get(payload.status.lower(), payload.status)
        if payload.status is not None
        else None
    )
    try:
        updated = update_driver_status(
            db,
            driver_id=driver_id,
            status=normalized_status,
            willing_to_reposition=payload.willing_to_reposition,
            current_zone_id=payload.current_zone,
        )
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    result = {
        "id": updated.id,
        "driver_id": updated.id,
        "zone": updated.current_zone_id,
        "status": DRIVER_STATUS_TO_FRONTEND.get(updated.status, "available"),
        "willing_to_reposition": updated.willing_to_reposition,
        "updated_at": updated.updated_at.isoformat() if updated.updated_at else None,
    }
    await ws_manager.broadcast("driver_status_updated", result)
    return result


@app.get("/model-performance", tags=["Predictions"])
def get_model_performance(
    db: Session | None = Depends(get_optional_db),
) -> dict:
    """Return ML model evaluation metrics and actual vs. predicted hourly curve."""
    return ml_service.get_model_performance(db)
