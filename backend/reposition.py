"""Core RideWise repositioning algorithms.

This module is intentionally independent of FastAPI and any specific data source
so it can be reused by API layers, batch pipelines, simulations, or real-time
prediction modules.

Implements:
- Weighted event-aware priority scoring
- Dijkstra-backed shortest road distance lookups (via services.distance)
- Min-cost-flow driver-to-zone allocation (max fill, then priority, then distance)
"""

from __future__ import annotations

import math
from dataclasses import dataclass
import logging
import os
from datetime import datetime, timedelta, timezone
from typing import Mapping, Sequence

from models.schemas import (
    DriverRecord,
    EventRecord,
    PredictionRecord,
    PriorityWeights,
    ZoneInput,
)
from services.distance import RoadGraph, build_zone_road_graph, haversine_km

logger = logging.getLogger(__name__)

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

# Single definition of demand per driver: the model predicts requests per 15 minutes,
# and one driver serves this many requests in that time. Everything else derives from it.
REQUESTS_PER_DRIVER_PER_15_MIN = 1.0

# Longest allowed single reposition move. Override with RIDEWISE_MAX_REPOSITION_KM.
DEFAULT_MAX_REPOSITION_KM = float(os.getenv("RIDEWISE_MAX_REPOSITION_KM", "10"))

# Integer scales for the min-cost flow (km -> 0.01 km, priority -> 0.001 steps).
DISTANCE_SCALE = 100
PRIORITY_UNIT = 10**9
COUNT_REWARD = 10**18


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

    required = math.ceil(predicted_demand * (1.0 + buffer_ratio) / REQUESTS_PER_DRIVER_PER_15_MIN)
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


def event_status_at(event: EventRecord, when: datetime) -> str:
    """Return 'upcoming', 'ongoing' or 'completed' for an event at the given time."""
    start = _parse_event_datetime(event.date, event.start_time)
    end = _parse_event_datetime(event.date, event.end_time)
    if end < start:
        end += timedelta(days=1)
    when = _normalize_timestamp(when)
    if when < start:
        return "upcoming"
    return "ongoing" if when <= end else "completed"


def active_events_at(events: Sequence[EventRecord], when: datetime) -> list[EventRecord]:
    """Events that are on now or start within the priority time horizon, status set for `when`."""
    stamped = [event.model_copy(update={"status": event_status_at(event, when)}) for event in events]
    horizon = timedelta(minutes=DEFAULT_EVENT_TIME_HORIZON_MINUTES)
    return [
        event
        for event in stamped
        if event.status == "ongoing"
        or (
            event.status == "upcoming"
            and _parse_event_datetime(event.date, event.start_time) - _normalize_timestamp(when) < horizon
        )
    ]


def unreachable_zones(graph: RoadGraph, zone_ids: Sequence[str]) -> list[str]:
    """Zones outside the largest connected part of the road graph (they can never be routed)."""
    parts = {z: frozenset(graph.all_shortest_distances_from(z)) | {z} for z in zone_ids}
    if not parts:
        return []
    main_part = max(parts.values(), key=lambda p: (len(p), sorted(p)))
    return sorted(z for z in zone_ids if z not in main_part)


def _min_cost_flow(
    supply: Mapping[str, int],
    need: Mapping[str, int],
    edge_cost: Mapping[tuple[str, str], int],
    reward: Mapping[str, int],
) -> dict[tuple[str, str], int]:
    """Integer min-cost flow from supply zones to shortage zones.

    Every unit delivered earns COUNT_REWARD plus the destination's `reward`, and costs the
    edge cost. COUNT_REWARD is larger than any combined reward and cost difference, so the
    result fills as many units as possible first, then favours high-reward destinations, then
    minimises distance. Ties resolve in sorted zone order, so results are deterministic.
    """
    names = ["S", "T", *[("s", z) for z in sorted(supply)], *[("d", z) for z in sorted(need)]]
    idx = {n: i for i, n in enumerate(names)}
    adj: list[list[list[int]]] = [[] for _ in names]  # edge = [to, capacity, cost, reverse index]

    def add(u: int, v: int, cap: int, cost: int) -> list[int]:
        adj[u].append([v, cap, cost, len(adj[v])])
        adj[v].append([u, 0, -cost, len(adj[u]) - 1])
        return adj[u][-1]

    for z, cap in sorted(supply.items()):
        add(idx["S"], idx[("s", z)], cap, 0)
    for z, cap in sorted(need.items()):
        add(idx[("d", z)], idx["T"], cap, -(COUNT_REWARD + reward.get(z, 0)))
    pair_edges = {
        (s, d): add(idx[("s", s)], idx[("d", d)], min(supply[s], need[d]), cost)
        for (s, d), cost in sorted(edge_cost.items())
    }

    inf = float("inf")
    while True:
        dist = [inf] * len(names)
        dist[idx["S"]] = 0
        came: list[tuple[int, int] | None] = [None] * len(names)
        queue, queued = [idx["S"]], {idx["S"]}
        while queue:
            u = queue.pop(0)
            queued.discard(u)
            for k, (v, cap, cost, _) in enumerate(adj[u]):
                if cap > 0 and dist[u] + cost < dist[v]:
                    dist[v] = dist[u] + cost
                    came[v] = (u, k)
                    if v not in queued:
                        queue.append(v)
                        queued.add(v)
        if dist[idx["T"]] >= 0:
            break
        push, v = inf, idx["T"]
        while v != idx["S"]:
            u, k = came[v]  # type: ignore[misc]
            push = min(push, adj[u][k][1])
            v = u
        v = idx["T"]
        while v != idx["S"]:
            u, k = came[v]  # type: ignore[misc]
            adj[u][k][1] -= int(push)
            adj[v][adj[u][k][3]][1] += int(push)
            v = u

    return {
        pair: min(supply[pair[0]], need[pair[1]]) - edge[1]
        for pair, edge in pair_edges.items()
        if min(supply[pair[0]], need[pair[1]]) - edge[1] > 0
    }


def _zone_status(available: int, required: int) -> str:
    return "shortage" if available < required else "surplus" if available > required else "balanced"


def _unfilled_reason(
    zone_id: str,
    surplus: Mapping[str, int],
    movable: Mapping[str, int],
    dist_from: Mapping[str, Mapping[str, float]],
    names: Mapping[str, str],
    max_km: float | None,
) -> str:
    """Explain why a shortage zone still has missing drivers after allocation."""
    if not surplus:
        return "no zone has spare drivers"
    reachable = {s: dist_from[s][zone_id] for s in surplus if s != zone_id and zone_id in dist_from[s]}
    if not reachable:
        return "no road connection to any zone with spare drivers"
    in_range = {s: d for s, d in reachable.items() if max_km is None or d <= max_km}
    if not in_range:
        s, d = min(reachable.items(), key=lambda kv: (kv[1], kv[0]))
        return f"no spare driver within {max_km:g} km (nearest spare is in {names[s]}, {d:.1f} km)"
    movers = sum(movable.get(s, 0) for s in in_range)
    if movers == 0:
        spare = sum(surplus[s] for s in in_range)
        return f"{spare} spare driver(s) in range, but none is willing to reposition"
    limit = "" if max_km is None else f" within {max_km:g} km"
    return f"all {movers} movable spare drivers{limit} were used for other shortage zones"


def generate_recommendations(
    zones: Sequence[ZoneInput],
    predictions: Sequence[PredictionRecord],
    drivers: Sequence[DriverRecord],
    events: Sequence[EventRecord],
    road_graph: RoadGraph | None = None,
    weights: PriorityWeights | None = None,
    reference_time: datetime | None = None,
    max_travel_distance_km: float | None = DEFAULT_MAX_REPOSITION_KM,
    demand_includes_event: bool = True,
) -> dict[str, object]:
    """Plan driver moves from surplus zones to shortage zones.

    Rules: only Available and willing drivers move; a zone never gives more than its
    surplus; each driver is used once; no move is longer than `max_travel_distance_km`
    (None means no limit). Among all plans, it fills as many missing drivers as possible,
    then favours higher-priority zones (shortage size and event score), then minimises total
    distance. Pure function: never mutates the passed driver records.
    """
    zone_map, prediction_map = _validate_inputs(zones, predictions, drivers, events)
    graph = road_graph if road_graph is not None else build_zone_road_graph(zones)
    lost = unreachable_zones(graph, sorted(zone_map))
    if lost:
        logger.warning("Zones not connected to the road graph, they cannot get drivers: %s", lost)
    active_weights = weights if weights is not None else PriorityWeights()

    if reference_time is None and predictions:
        ref_time = max(_normalize_timestamp(pred.timestamp) for pred in predictions)
    elif reference_time is not None:
        ref_time = _normalize_timestamp(reference_time)
    else:
        ref_time = datetime.now(IST)

    zone_states = build_zone_states(zones=zones, predictions=predictions, drivers=drivers)
    names = {zone_id: state.name for zone_id, state in zone_states.items()}
    surplus = identify_surplus_zones(zone_states)
    shortage = identify_shortage_zones(zone_states)

    willing: dict[str, list[DriverRecord]] = {}
    for driver in sorted(drivers, key=lambda item: item.driver_id):
        if driver.status == "Available" and driver.willing_to_reposition and driver.current_zone in surplus:
            willing.setdefault(driver.current_zone, []).append(driver)
    movable = {z: min(surplus[z], len(willing.get(z, []))) for z in surplus}
    dist_from = {s: graph.all_shortest_distances_from(s) for s in surplus}

    event_scores: dict[str, tuple[float, EventRecord | None]] = {}
    for dest_zone_id in shortage:
        pred = prediction_map.get(dest_zone_id)
        event_scores[dest_zone_id] = calculate_event_priority(
            zone=zone_states[dest_zone_id],
            events=events,
            reference_time=ref_time,
            road_graph=graph,
            demand_includes_event=demand_includes_event,
            prediction_event_influence=pred.event_influence if pred is not None else False,
        )
    max_shortage = max(shortage.values(), default=0)

    def zone_priority(dest: str, distance_km: float) -> float:
        return calculate_zone_priority(
            shortage=shortage[dest],
            required_drivers=zone_states[dest].required_drivers,
            max_shortage=max_shortage,
            event_score=event_scores[dest][0],
            distance_km=distance_km,
            weights=active_weights,
        )

    edge_cost: dict[tuple[str, str], int] = {}
    for src in [s for s, n in movable.items() if n > 0]:
        for dest in shortage:
            km = dist_from[src].get(dest)
            if src == dest or km is None:
                continue
            if max_travel_distance_km is not None and km > max_travel_distance_km:
                continue
            edge_cost[(src, dest)] = int(round(km * DISTANCE_SCALE))
    reward = {dest: int(max(0.0, zone_priority(dest, 0.0)) * 1000) * PRIORITY_UNIT for dest in shortage}
    flows = _min_cost_flow({s: n for s, n in movable.items() if n > 0}, shortage, edge_cost, reward)

    recommendations: list[dict[str, object]] = []
    drivers_in = {z: 0 for z in zone_states}
    drivers_out = {z: 0 for z in zone_states}
    next_driver = {z: 0 for z in willing}
    for (src, dest), count in sorted(flows.items(), key=lambda kv: (kv[0][1], kv[0][0])):
        km = dist_from[src][dest]
        event_score, best_event = event_scores[dest]
        for _ in range(count):
            driver = willing[src][next_driver[src]]
            next_driver[src] += 1
            recommendations.append(
                {
                    "driver_id": driver.driver_id,
                    "from_zone": names[src],
                    "to_zone": names[dest],
                    "from_zone_id": src,
                    "to_zone_id": dest,
                    "reason": _build_reason(dest, names[dest], best_event, event_score),
                    "estimated_distance_km": round(km, 2),
                    "priority_score": zone_priority(dest, km),
                }
            )
            drivers_in[dest] += 1
            drivers_out[src] += 1

    remaining_shortages = []
    zone_rows = []
    for zone_id, state in zone_states.items():
        after = state.available_drivers + drivers_in[zone_id] - drivers_out[zone_id]
        missing = max(0, state.required_drivers - after)
        reason = (
            _unfilled_reason(zone_id, surplus, movable, dist_from, names, max_travel_distance_km)
            if missing
            else None
        )
        if missing:
            remaining_shortages.append(
                {"zone_id": zone_id, "zone_name": state.name, "missing_drivers": missing, "reason": reason}
            )
        zone_rows.append(
            {
                "zone_id": zone_id,
                "zone_name": state.name,
                "latitude": state.latitude,
                "longitude": state.longitude,
                "predicted_demand": state.predicted_demand,
                "required_drivers": state.required_drivers,
                "available_before": state.available_drivers,
                "drivers_in": drivers_in[zone_id],
                "drivers_out": drivers_out[zone_id],
                "available_after": after,
                "gap_before": state.available_drivers - state.required_drivers,
                "gap_after": after - state.required_drivers,
                "status_before": _zone_status(state.available_drivers, state.required_drivers),
                "status_after": _zone_status(after, state.required_drivers),
                "unwilling_spare": surplus.get(zone_id, 0) - movable.get(zone_id, 0),
                "unfilled_reason": reason,
            }
        )

    remaining_shortages.sort(key=lambda item: item["zone_id"])
    return {
        "total_recommendations": len(recommendations),
        "recommendations": recommendations,
        "remaining_shortages": remaining_shortages,
        "unfulfilled_driver_requirements": sum(r["missing_drivers"] for r in remaining_shortages),
        "zones": zone_rows,
    }
