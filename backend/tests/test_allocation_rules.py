"""Rules for driver repositioning on the real 18-zone data.

Covers: spare-only moves, one move per driver, max distance, fill-first / priority /
distance order, full road connectivity, the Chinnaswamy and Manyata shortages, reasons for
unfilled shortages, and that event status follows the forecast time, not the wall clock.
"""

from __future__ import annotations

import random
import sys
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from fastapi.testclient import TestClient

from main import app
from models.schemas import DriverRecord, EventRecord, PredictionRecord, ZoneInput
from reposition import (
    DEFAULT_MAX_REPOSITION_KM,
    active_events_at,
    calculate_required_drivers,
    event_status_at,
    generate_recommendations,
    unreachable_zones,
)
from services.data_service import DataService
from services.distance import RoadGraph, build_zone_road_graph

IST = timezone(timedelta(hours=5, minutes=30))
NOW = datetime(2026, 12, 20, 18, 0, tzinfo=IST)

SERVICE = DataService()
ZONES = SERVICE.load_zones()
GRAPH = build_zone_road_graph(ZONES)


def _preds(demand: dict[str, float]) -> list[PredictionRecord]:
    return [PredictionRecord(zone_id=z.zone_id, predicted_demand=float(demand.get(z.zone_id, 0)), timestamp=NOW, event_influence=False) for z in ZONES]


def _drivers(spec: dict[str, int], willing: bool = True) -> list[DriverRecord]:
    """spec: zone id -> number of Available drivers."""
    out, n = [], 0
    for zone_id, count in spec.items():
        for _ in range(count):
            n += 1
            out.append(DriverRecord(driver_id=f"T{n:03d}", current_zone=zone_id, status="Available", willing_to_reposition=willing))
    return out


def _plan(demand, drivers, **kw):
    return generate_recommendations(ZONES, _preds(demand), drivers, [], road_graph=GRAPH, reference_time=NOW, **kw)


def _check_rules(result, drivers, demand, max_km=DEFAULT_MAX_REPOSITION_KM):
    by_id = {d.driver_id: d for d in drivers}
    recs = result["recommendations"]
    ids = [r["driver_id"] for r in recs]
    assert len(ids) == len(set(ids)), "a driver was used twice"
    for r in recs:
        d = by_id[r["driver_id"]]
        assert d.status == "Available" and d.willing_to_reposition
        assert d.current_zone == r["from_zone_id"] and r["from_zone_id"] != r["to_zone_id"]
        if max_km is not None:
            assert r["estimated_distance_km"] <= max_km + 1e-9
    for row in result["zones"]:
        need = calculate_required_drivers(demand.get(row["zone_id"], 0))
        assert row["drivers_in"] <= max(0, need - row["available_before"]), "sent more than the zone missed"
        if row["drivers_out"]:
            assert row["available_after"] >= need, "a zone was left short to fill another"
        assert row["gap_after"] == row["gap_before"] + row["drivers_in"] - row["drivers_out"]
    assert sum(r["drivers_in"] for r in result["zones"]) == sum(r["drivers_out"] for r in result["zones"]) == len(recs)


def test_every_zone_is_connected_in_the_road_graph() -> None:
    assert len(ZONES) == 18
    assert unreachable_zones(GRAPH, [z.zone_id for z in ZONES]) == []
    assert GRAPH.shortest_distance_km("Z16", "Z01") is not None
    assert GRAPH.shortest_distance_km("Z17", "Z09") is not None


def test_disconnected_zone_is_detected() -> None:
    graph = RoadGraph.from_edges([("A", "B", 1.0)], nodes=["A", "B", "C"])
    assert unreachable_zones(graph, ["A", "B", "C"]) == ["C"]


@pytest.mark.parametrize("seed", range(8))
def test_rules_hold_on_real_zones_with_random_demand(seed: int) -> None:
    rng = random.Random(seed)
    demand = {z.zone_id: rng.randint(0, 30) for z in ZONES}
    drivers = SERVICE.load_drivers()
    for i, d in enumerate(drivers):  # make willingness vary so the willing-only rule is exercised
        drivers[i] = d.model_copy(update={"willing_to_reposition": rng.random() < 0.6})
    result = _plan(demand, drivers)
    _check_rules(result, drivers, demand)


def test_chinnaswamy_short_by_5_and_manyata_short_by_3_are_filled_from_nearby_spare() -> None:
    demand = {"Z16": 5, "Z17": 3}
    drivers = _drivers({"Z01": 8, "Z09": 8})  # MG Road and Hebbal have spare drivers
    result = _plan(demand, drivers)
    _check_rules(result, drivers, demand)
    rows = {r["zone_id"]: r for r in result["zones"]}
    assert rows["Z16"]["drivers_in"] == 5 and rows["Z16"]["gap_after"] == 0
    assert rows["Z17"]["drivers_in"] == 3 and rows["Z17"]["gap_after"] == 0
    assert result["remaining_shortages"] == []


def test_chinnaswamy_has_no_drivers_in_the_real_data_but_is_reachable() -> None:
    drivers = _drivers({"Z01": 10})
    result = _plan({"Z16": 4}, drivers)
    row = next(r for r in result["zones"] if r["zone_id"] == "Z16")
    assert row["available_before"] == 0 and row["drivers_in"] == 4
    _check_rules(result, drivers, {"Z16": 4})


def test_max_distance_blocks_far_drivers_and_the_reason_says_so() -> None:
    drivers = _drivers({"Z04": 6})  # Whitefield is far from the stadium
    demand = {"Z16": 3}
    blocked = _plan(demand, drivers)
    assert blocked["total_recommendations"] == 0
    reason = blocked["remaining_shortages"][0]["reason"]
    assert "no spare driver within 10 km" in reason and "Whitefield" in reason
    allowed = _plan(demand, drivers, max_travel_distance_km=None)
    assert allowed["total_recommendations"] == 3 and allowed["remaining_shortages"] == []
    tighter = _plan({"Z16": 3}, _drivers({"Z01": 6}), max_travel_distance_km=0.5)
    assert tighter["total_recommendations"] == 0


def test_unwilling_spare_drivers_never_move_and_are_reported() -> None:
    drivers = _drivers({"Z01": 6}, willing=False)
    result = _plan({"Z16": 3}, drivers)
    assert result["total_recommendations"] == 0
    assert "none is willing" in result["remaining_shortages"][0]["reason"]
    z01 = next(r for r in result["zones"] if r["zone_id"] == "Z01")
    assert z01["unwilling_spare"] == 6


def test_when_supply_is_short_the_larger_shortage_is_served_first() -> None:
    drivers = _drivers({"Z01": 4})
    result = _plan({"Z16": 2, "Z11": 8}, drivers)  # 4 spare, Majestic misses 8, Chinnaswamy misses 2
    rows = {r["zone_id"]: r for r in result["zones"]}
    assert rows["Z16"]["drivers_in"] + rows["Z11"]["drivers_in"] == 4
    assert rows["Z11"]["drivers_in"] > rows["Z16"]["drivers_in"]
    reasons = {r["zone_id"]: r["reason"] for r in result["remaining_shortages"]}
    assert any("used for other shortage zones" in r or "no spare driver" in r for r in reasons.values())


def test_fills_as_much_as_possible_then_minimises_total_distance() -> None:
    zones = [ZoneInput(zone_id=z, name=z, latitude=12.9 + i * 0.01, longitude=77.6, available_drivers=0, required_drivers=0, max_capacity=50)
             for i, z in enumerate(["S1", "S2", "D1", "D2"])]
    graph = RoadGraph.from_edges([("S1", "D1", 1.0), ("S1", "D2", 2.0), ("S2", "D1", 2.0), ("S2", "D2", 100.0)])
    preds = [PredictionRecord(zone_id=z.zone_id, predicted_demand=d, timestamp=NOW, event_influence=False) for z, d in zip(zones, [0, 0, 1, 1])]
    drivers = [DriverRecord(driver_id="a", current_zone="S1", status="Available", willing_to_reposition=True),
               DriverRecord(driver_id="b", current_zone="S2", status="Available", willing_to_reposition=True)]
    result = generate_recommendations(zones, preds, drivers, [], road_graph=graph, reference_time=NOW, max_travel_distance_km=None)
    assert result["total_recommendations"] == 2 and result["remaining_shortages"] == []
    # Taking the closest pair first (S1 to D1 = 1 km) would force S2 to D2 (5 km). The best plan is 4 km.
    assert sum(r["estimated_distance_km"] for r in result["recommendations"]) == pytest.approx(4.0)


def test_event_status_follows_the_forecast_time_not_the_wall_clock() -> None:
    def ev(event_id: str, date: str) -> EventRecord:
        return EventRecord(event_id=event_id, name=event_id, category="sports", venue="v", zone_id="Z16", latitude=12.9788, longitude=77.5995,
                           date=date, start_time="18:00", end_time="22:00", estimated_attendance=30000, status="completed")
    on_day, long_ago, next_week = ev("E1", "2026-12-20"), ev("E2", "2026-03-28"), ev("E3", "2026-12-27")
    assert event_status_at(on_day, NOW) == "ongoing"
    assert event_status_at(long_ago, NOW) == "completed"
    assert event_status_at(next_week, NOW) == "upcoming"
    assert [e.event_id for e in active_events_at([on_day, long_ago, next_week], NOW)] == ["E1"]


client = TestClient(app)


@pytest.fixture(autouse=True)
def _csv_mode():
    original = app.state.db_settings
    app.state.db_settings = replace(original, use_database_backend=False)
    try:
        yield
    finally:
        app.state.db_settings = original


@pytest.mark.parametrize("hour", [10.0, 18.0])
def test_plan_endpoint_returns_consistent_before_and_after(hour: float) -> None:
    plan = client.get("/reposition/plan", params={"hour": hour, "scenario": "event"}).json()
    moves, zones = plan["moves"], plan["zones"]
    assert len(zones) == 18 and plan["mode"] == "replay"
    assert sum(z["drivers_in"] for z in zones) == sum(z["drivers_out"] for z in zones) == len(moves)
    assert len({m["driverId"] for m in moves}) == len(moves)
    assert all(m["km"] <= DEFAULT_MAX_REPOSITION_KM for m in moves)
    assert all(z["gap_after"] == z["gap_before"] + z["drivers_in"] - z["drivers_out"] for z in zones)
    assert all(z["required_drivers"] == calculate_required_drivers(z["predicted_demand"]) for z in zones)
    assert all(m["willing"] is True and m["willingness"] is None for m in moves)
    for z in zones:
        assert (z["gap_after"] < 0) == (z["unfilled_reason"] is not None)
    assert client.get("/reposition", params={"hour": hour, "scenario": "event"}).json() == moves
    assert client.get("/predict", params={"hour": hour, "scenario": "event"}).json()["mode"] == "replay"
