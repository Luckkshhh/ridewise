"""Core RideWise repositioning algorithms.

This module is intentionally independent of FastAPI and any specific data source
so it can be reused by API layers, batch pipelines, simulations, or real-time
prediction modules.

Implements:
- Weighted event-aware priority scoring
- Dijkstra-backed shortest road distance lookups (via services.distance)
- Deterministic greedy driver-to-zone allocation
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Mapping, Sequence

from models.schemas import (
    DriverRecord,
    EventRecord,
    PredictionRecord,
    PriorityWeights,
    ZoneInput,
)
from services.distance import RoadGraph, build_default_road_graph, haversine_km

IST = timezone(timedelta(hours=5, minutes=30))

EVENT_CATEGORY_WEIGHTS: dict[str, float] = {
    "cricket": 1.0,
    "sports": 1.0,
    "concert": 0.9,
    "festival": 0.85,
    "exhibition": 0.75,
    "conference": 0.7,
    "other": 0.5,
}

DEFAULT_ATTENDANCE_CAP = 40000.0
DEFAULT_EVENT_PROXIMITY_RADIUS_KM = 10.0
DEFAULT_EVENT_TIME_HORIZON_MINUTES = 360.0
DEFAULT_DISTANCE_NORMALIZATION_KM = 30.0


@dataclass(frozen=True)
class ZoneSupplyDemand:
    """Normalized supply-demand snapshot for a single zone."""

    zone_id: str
    name: str
    latitude: float
    longitude: float
    predicted_demand: float
    available_drivers: int
    required_drivers: int
    max_capacity: int

    @property
    def net_balance(self) -> int:
        return self.available_drivers - self.required_drivers

    @property
    def status(self) -> str:
        if self.available_drivers < self.required_drivers:
            return "shortage"
        if self.available_drivers > self.required_drivers:
            return "surplus"
        return "balanced"


def calculate_required_drivers(
    predicted_demand: float,
    max_capacity: int | None = None,
    buffer_ratio: float = 0.0,
) -> int:
    """Compute required drivers from 15-minute predicted demand without double-counting events.

    Event-driven demand is assumed to already be embedded in `predicted_demand` when
    the prediction provider flags `event_influence=True`. Event priority scores only
    rank existing shortages rather than inflating required counts.
    """
    if predicted_demand < 0:
        raise ValueError(f"predicted_demand must be non-negative, got {predicted_demand}")
    if buffer_ratio < 0:
        raise ValueError(f"buffer_ratio must be non-negative, got {buffer_ratio}")
    if max_capacity is not None and max_capacity < 0:
        raise ValueError(f"max_capacity must be non-negative, got {max_capacity}")

    required = math.ceil(predicted_demand * (1.0 + buffer_ratio))
    if max_capacity is not None:
        required = min(required, max_capacity)
    return required


def identify_surplus_zones(
    zone_states: Mapping[str, ZoneSupplyDemand] | Sequence[ZoneSupplyDemand],
) -> dict[str, int]:
    """Return mapping of zone_id -> surplus driver count for zones above requirement."""
    items = zone_states.values() if isinstance(zone_states, Mapping) else zone_states
    return {
        zone.zone_id: zone.available_drivers - zone.required_drivers
        for zone in items
        if zone.available_drivers > zone.required_drivers
    }


def identify_shortage_zones(
    zone_states: Mapping[str, ZoneSupplyDemand] | Sequence[ZoneSupplyDemand],
) -> dict[str, int]:
    """Return mapping of zone_id -> missing driver count for zones below requirement."""
    items = zone_states.values() if isinstance(zone_states, Mapping) else zone_states
    return {
        zone.zone_id: zone.required_drivers - zone.available_drivers
        for zone in items
        if zone.available_drivers < zone.required_drivers
    }


def _parse_event_datetime(date_str: str, time_str: str) -> datetime:
    """Parse event YYYY-MM-DD and HH:MM strings in IST."""
    dt = datetime.strptime(f"{date_str} {time_str}", "%Y-%m-%d %H:%M")
    return dt.replace(tzinfo=IST)


def _normalize_timestamp(ts: datetime) -> datetime:
    """Ensure a datetime is timezone-aware (defaults naive values to IST)."""
    return ts if ts.tzinfo is not None else ts.replace(tzinfo=IST)


def _event_proximity_factor(
    event: EventRecord,
    target_zone: ZoneSupplyDemand,
    road_graph: RoadGraph | None,
    proximity_radius_km: float,
) -> float:
    """Return normalized [0, 1] proximity factor between an event and a target zone."""
    if event.zone_id == target_zone.zone_id:
        return 1.0

    distance_km: float | None = None
    if road_graph is not None and event.zone_id is not None:
        distance_km = road_graph.shortest_distance_km(event.zone_id, target_zone.zone_id)
    if distance_km is None:
        if event.latitude is None or event.longitude is None:
            return 0.0
        # Fallback strictly for event-to-venue proximity (never used for driver routing).
        distance_km = haversine_km(
            event.latitude,
            event.longitude,
            target_zone.latitude,
            target_zone.longitude,
        )

    if distance_km >= proximity_radius_km:
        return 0.0
    return max(0.0, 1.0 - (distance_km / proximity_radius_km))


def _single_event_score(
    event: EventRecord,
    target_zone: ZoneSupplyDemand,
    reference_time: datetime,
    road_graph: RoadGraph | None = None,
    proximity_radius_km: float = DEFAULT_EVENT_PROXIMITY_RADIUS_KM,
) -> float:
    """Compute normalized [0, 1] impact score for a single event on a destination zone."""
    if event.status == "completed":
        return 0.0

    category_weight = EVENT_CATEGORY_WEIGHTS.get(event.category, 0.5)
    attendance_val = event.estimated_attendance if event.estimated_attendance is not None else 0
    attendance_factor = min(1.0, max(0.0, attendance_val / DEFAULT_ATTENDANCE_CAP))

    if event.status == "ongoing":
        time_factor = 1.0
    else:
        start_dt = _parse_event_datetime(event.date, event.start_time)
        ref_dt = _normalize_timestamp(reference_time)
        minutes_until_start = (start_dt - ref_dt).total_seconds() / 60.0
        if minutes_until_start <= 15.0:
            time_factor = 1.0
        elif minutes_until_start >= DEFAULT_EVENT_TIME_HORIZON_MINUTES:
            time_factor = 0.15
        else:
            time_factor = max(
                0.15,
                1.0 - (minutes_until_start - 15.0) / (DEFAULT_EVENT_TIME_HORIZON_MINUTES - 15.0),
            )

    proximity_factor = _event_proximity_factor(
        event=event,
        target_zone=target_zone,
        road_graph=road_graph,
        proximity_radius_km=proximity_radius_km,
    )
    if proximity_factor <= 0.0:
        return 0.0

    raw_score = (0.30 * category_weight + 0.30 * attendance_factor + 0.40 * time_factor) * (
        proximity_factor
    )
    return round(min(1.0, max(0.0, raw_score)), 4)


def calculate_event_priority(
    zone: ZoneSupplyDemand,
    events: Sequence[EventRecord],
    reference_time: datetime | None = None,
    road_graph: RoadGraph | None = None,
    demand_includes_event: bool = True,
    prediction_event_influence: bool = False,
) -> tuple[float, EventRecord | None]:
    """Calculate normalized [0, 1] event priority score for a destination zone.

    Uses the strongest active/upcoming event affecting the zone to avoid inflating
    scores across overlapping events. When `demand_includes_event` and
    `prediction_event_influence` are both True, a modest dampening factor (0.85)
    is applied so event demand already reflected in the forecast is not double-counted,
    while upcoming events still clearly elevate destination priority.
    """
    ref_time = reference_time if reference_time is not None else datetime.now(IST)

    best_score = 0.0
    best_event: EventRecord | None = None

    for event in sorted(events, key=lambda item: item.event_id):
        score = _single_event_score(
            event=event,
            target_zone=zone,
            reference_time=ref_time,
            road_graph=road_graph,
        )
        if score > best_score:
            best_score = score
            best_event = event

    if best_event is not None and demand_includes_event and prediction_event_influence:
        best_score = round(best_score * 0.85, 4)

    return min(1.0, max(0.0, best_score)), best_event


def calculate_zone_priority(
    shortage: int,
    required_drivers: int,
    max_shortage: int,
    event_score: float,
    distance_km: float,
    weights: PriorityWeights | None = None,
    max_distance_km: float = DEFAULT_DISTANCE_NORMALIZATION_KM,
) -> float:
    """Compute weighted event-aware priority score for a (driver, destination) pair.

    Formula:
        Priority Score = (Ws * Shortage Score) + (We * Event Score) - (Wd * Distance Score)
    where all three component scores are normalized to [0, 1].
    """
    if weights is None:
        weights = PriorityWeights()

    if shortage <= 0 or required_drivers <= 0 or max_shortage <= 0:
        shortage_score = 0.0
    else:
        magnitude_ratio = min(1.0, shortage / max_shortage)
        severity_ratio = min(1.0, shortage / required_drivers)
        shortage_score = 0.5 * magnitude_ratio + 0.5 * severity_ratio

    clamped_event_score = min(1.0, max(0.0, event_score))

    norm_horizon = max(max_distance_km, 1.0)
    distance_score = min(1.0, max(0.0, distance_km / norm_horizon))

    score = (
        (weights.shortage_weight * shortage_score)
        + (weights.event_weight * clamped_event_score)
        - (weights.distance_weight * distance_score)
    )
    return round(score, 4)


def _validate_inputs(
    zones: Sequence[ZoneInput],
    predictions: Sequence[PredictionRecord],
    drivers: Sequence[DriverRecord],
    events: Sequence[EventRecord],
) -> tuple[dict[str, ZoneInput], dict[str, PredictionRecord]]:
    """Validate uniqueness and referential integrity across input datasets."""
    zone_map: dict[str, ZoneInput] = {}
    for zone in zones:
        if zone.zone_id in zone_map:
            raise ValueError(f"Duplicate zone_id: {zone.zone_id}")
        zone_map[zone.zone_id] = zone

    prediction_map: dict[str, PredictionRecord] = {}
    for pred in predictions:
        if pred.zone_id not in zone_map:
            raise ValueError(f"Prediction references unknown zone_id: '{pred.zone_id}'")
        prediction_map[pred.zone_id] = pred

    seen_drivers: set[str] = set()
    for driver in drivers:
        if driver.driver_id in seen_drivers:
            raise ValueError(f"Duplicate driver_id: {driver.driver_id}")
        seen_drivers.add(driver.driver_id)
        if driver.current_zone not in zone_map:
            raise ValueError(
                f"Driver {driver.driver_id} references unknown zone_id: '{driver.current_zone}'"
            )

    for event in events:
        if event.zone_id not in zone_map:
            raise ValueError(
                f"Event {event.event_id} references unknown zone_id: '{event.zone_id}'"
            )

    return zone_map, prediction_map


def build_zone_states(
    zones: Sequence[ZoneInput],
    predictions: Sequence[PredictionRecord],
    drivers: Sequence[DriverRecord] | None = None,
) -> dict[str, ZoneSupplyDemand]:
    """Combine static zone definitions, predictions, and optional driver counts.

    If `drivers` is provided, available driver counts are taken directly from
    drivers with status == 'Available' so recommendations stay consistent with
    the live driver pool. Otherwise `zone.available_drivers` is used.
    """
    zone_map: dict[str, ZoneInput] = {zone.zone_id: zone for zone in zones}
    prediction_map: dict[str, PredictionRecord] = {}
    for pred in predictions:
        if pred.zone_id not in zone_map:
            raise ValueError(f"Prediction references unknown zone_id: '{pred.zone_id}'")
        prediction_map[pred.zone_id] = pred

    driver_available_counts: dict[str, int] | None = None
    if drivers is not None:
        driver_available_counts = {zone_id: 0 for zone_id in zone_map}
        for driver in drivers:
            if driver.current_zone not in zone_map:
                raise ValueError(
                    f"Driver {driver.driver_id} references unknown zone_id: '{driver.current_zone}'"
                )
            if driver.status == "Available":
                driver_available_counts[driver.current_zone] += 1

    states: dict[str, ZoneSupplyDemand] = {}
    for zone in zones:
        prediction = prediction_map.get(zone.zone_id)
        if prediction is not None:
            predicted_demand = prediction.predicted_demand
            required = calculate_required_drivers(
                predicted_demand=predicted_demand,
                max_capacity=zone.max_capacity,
            )
        else:
            predicted_demand = float(zone.required_drivers)
            required = min(zone.required_drivers, zone.max_capacity)

        available = (
            driver_available_counts[zone.zone_id]
            if driver_available_counts is not None
            else zone.available_drivers
        )

        states[zone.zone_id] = ZoneSupplyDemand(
            zone_id=zone.zone_id,
            name=zone.name,
            latitude=zone.latitude,
            longitude=zone.longitude,
            predicted_demand=predicted_demand,
            available_drivers=available,
            required_drivers=required,
            max_capacity=zone.max_capacity,
        )
    return states


def _build_reason(
    zone_id: str,
    zone_name: str,
    best_event: EventRecord | None,
    event_score: float,
) -> str:
    """Generate a concise human-readable explanation for a recommendation."""
    if best_event is not None and event_score > 0.0:
        status_word = "ongoing" if best_event.status == "ongoing" else "upcoming"
        if best_event.zone_id == zone_id:
            return (
                f"High predicted demand due to {status_word} {best_event.category}: "
                f"{best_event.name}"
            )
        return (
            f"High predicted demand driven by nearby {status_word} "
            f"{best_event.category} ({best_event.name})"
        )
    return f"Predicted driver shortage in {zone_name}"


def generate_recommendations(
    zones: Sequence[ZoneInput],
    predictions: Sequence[PredictionRecord],
    drivers: Sequence[DriverRecord],
    events: Sequence[EventRecord],
    road_graph: RoadGraph | None = None,
    weights: PriorityWeights | None = None,
    reference_time: datetime | None = None,
    max_travel_distance_km: float | None = None,
    demand_includes_event: bool = True,
) -> dict[str, object]:
    """Run the full event-aware greedy driver repositioning workflow.

    Pure function: never mutates the passed driver records or their statuses.
    """
    zone_map, prediction_map = _validate_inputs(zones, predictions, drivers, events)
    graph = road_graph if road_graph is not None else build_default_road_graph(zone_map.keys())
    active_weights = weights if weights is not None else PriorityWeights()

    if reference_time is None and predictions:
        ref_time = max(_normalize_timestamp(pred.timestamp) for pred in predictions)
    elif reference_time is not None:
        ref_time = _normalize_timestamp(reference_time)
    else:
        ref_time = datetime.now(IST)

    zone_states = build_zone_states(zones=zones, predictions=predictions, drivers=drivers)
    surplus_remaining = identify_surplus_zones(zone_states)
    shortage_remaining = identify_shortage_zones(zone_states)

    if not shortage_remaining or not surplus_remaining:
        remaining = [
            {
                "zone_id": zone_id,
                "zone_name": zone_states[zone_id].name,
                "missing_drivers": missing,
            }
            for zone_id, missing in sorted(shortage_remaining.items())
        ]
        return {
            "total_recommendations": 0,
            "recommendations": [],
            "remaining_shortages": remaining,
            "unfulfilled_driver_requirements": sum(shortage_remaining.values()),
        }

    # Collect strictly eligible drivers: Available, willing, and currently in a surplus zone.
    eligible_drivers = sorted(
        (
            driver
            for driver in drivers
            if driver.status == "Available"
            and driver.willing_to_reposition
            and driver.current_zone in surplus_remaining
        ),
        key=lambda item: (item.current_zone, item.driver_id),
    )

    if not eligible_drivers:
        remaining = [
            {
                "zone_id": zone_id,
                "zone_name": zone_states[zone_id].name,
                "missing_drivers": missing,
            }
            for zone_id, missing in sorted(shortage_remaining.items())
        ]
        return {
            "total_recommendations": 0,
            "recommendations": [],
            "remaining_shortages": remaining,
            "unfulfilled_driver_requirements": sum(shortage_remaining.values()),
        }

    # Precompute Dijkstra shortest distances from each active surplus zone once.
    distance_cache: dict[str, dict[str, float]] = {
        src_zone: graph.all_shortest_distances_from(src_zone)
        for src_zone in surplus_remaining
    }

    # Precompute event priority scores per shortage zone.
    event_scores: dict[str, tuple[float, EventRecord | None]] = {}
    for dest_zone_id in shortage_remaining:
        pred = prediction_map.get(dest_zone_id)
        pred_event_flag = pred.event_influence if pred is not None else False
        event_scores[dest_zone_id] = calculate_event_priority(
            zone=zone_states[dest_zone_id],
            events=events,
            reference_time=ref_time,
            road_graph=graph,
            demand_includes_event=demand_includes_event,
            prediction_event_influence=pred_event_flag,
        )

    # Determine distance normalization horizon (at least default 30 km for stable scoring).
    max_observed_distance = DEFAULT_DISTANCE_NORMALIZATION_KM
    for dest_distances in distance_cache.values():
        for dest_zone_id in shortage_remaining:
            if dest_zone_id in dest_distances:
                max_observed_distance = max(max_observed_distance, dest_distances[dest_zone_id])

    max_shortage = max(shortage_remaining.values())

    assigned_drivers: set[str] = set()
    recommendations: list[dict[str, object]] = []

    # Deterministic greedy allocation loop:
    # At each iteration select the single highest-priority valid (driver, destination) pair,
    # recomputing shortage scores as destinations fill so remaining needs stay balanced.
    while shortage_remaining and surplus_remaining:
        best_candidate: tuple[float, float, str, str, DriverRecord] | None = None

        for driver in eligible_drivers:
            if driver.driver_id in assigned_drivers:
                continue
            src_zone = driver.current_zone
            if surplus_remaining.get(src_zone, 0) <= 0:
                continue

            src_distances = distance_cache.get(src_zone, {})
            for dest_zone_id, missing_count in shortage_remaining.items():
                if missing_count <= 0 or dest_zone_id == src_zone:
                    continue
                if dest_zone_id not in src_distances:
                    # Unreachable via road graph — never substitute straight-line distance.
                    continue

                distance_km = src_distances[dest_zone_id]
                if max_travel_distance_km is not None and distance_km > max_travel_distance_km:
                    continue

                dest_state = zone_states[dest_zone_id]
                event_score, _ = event_scores[dest_zone_id]
                priority = calculate_zone_priority(
                    shortage=missing_count,
                    required_drivers=dest_state.required_drivers,
                    max_shortage=max_shortage,
                    event_score=event_score,
                    distance_km=distance_km,
                    weights=active_weights,
                    max_distance_km=max_observed_distance,
                )

                # Deterministic ordering:
                # 1. Higher priority_score wins
                # 2. Shorter road distance wins on tie
                # 3. Lexicographically smaller destination zone_id
                # 4. Lexicographically smaller driver_id
                candidate_key = (priority, -distance_km, dest_zone_id, driver.driver_id)
                if best_candidate is None:
                    best_candidate = (priority, distance_km, dest_zone_id, driver.driver_id, driver)
                else:
                    best_key = (
                        best_candidate[0],
                        -best_candidate[1],
                        best_candidate[2],
                        best_candidate[3],
                    )
                    if (
                        candidate_key[0] > best_key[0]
                        or (candidate_key[0] == best_key[0] and candidate_key[1] > best_key[1])
                        or (
                            candidate_key[0] == best_key[0]
                            and candidate_key[1] == best_key[1]
                            and candidate_key[2] < best_key[2]
                        )
                        or (
                            candidate_key[0] == best_key[0]
                            and candidate_key[1] == best_key[1]
                            and candidate_key[2] == best_key[2]
                            and candidate_key[3] < best_key[3]
                        )
                    ):
                        best_candidate = (
                            priority,
                            distance_km,
                            dest_zone_id,
                            driver.driver_id,
                            driver,
                        )

        if best_candidate is None:
            break

        priority_score, distance_km, dest_zone_id, driver_id, driver = best_candidate
        src_zone_id = driver.current_zone
        event_score, best_event = event_scores[dest_zone_id]

        assigned_drivers.add(driver_id)
        surplus_remaining[src_zone_id] -= 1
        if surplus_remaining[src_zone_id] <= 0:
            del surplus_remaining[src_zone_id]

        shortage_remaining[dest_zone_id] -= 1
        if shortage_remaining[dest_zone_id] <= 0:
            del shortage_remaining[dest_zone_id]

        recommendations.append(
            {
                "driver_id": driver_id,
                "from_zone": zone_states[src_zone_id].name,
                "to_zone": zone_states[dest_zone_id].name,
                "reason": _build_reason(
                    zone_id=dest_zone_id,
                    zone_name=zone_states[dest_zone_id].name,
                    best_event=best_event,
                    event_score=event_score,
                ),
                "estimated_distance_km": round(distance_km, 2),
                "priority_score": priority_score,
            }
        )

    remaining_shortages = [
        {
            "zone_id": zone_id,
            "zone_name": zone_states[zone_id].name,
            "missing_drivers": missing,
        }
        for zone_id, missing in sorted(shortage_remaining.items())
    ]

    return {
        "total_recommendations": len(recommendations),
        "recommendations": recommendations,
        "remaining_shortages": remaining_shortages,
        "unfulfilled_driver_requirements": sum(shortage_remaining.values()),
    }
