"""Unit tests for RideWise repositioning, priority scoring, and Dijkstra algorithms."""

from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from models.schemas import (
    DriverRecord,
    EventRecord,
    PredictionRecord,
    PriorityWeights,
    ZoneInput,
)
from reposition import (
    build_zone_states,
    calculate_event_priority,
    calculate_required_drivers,
    calculate_zone_priority,
    generate_recommendations,
    identify_shortage_zones,
    identify_surplus_zones,
)
from services.data_service import DataService
from services.distance import RoadGraph

IST = timezone(timedelta(hours=5, minutes=30))
REF_TIME = datetime(2026, 12, 27, 18, 15, tzinfo=IST)


def _make_zone(
    zone_id: str,
    name: str,
    lat: float,
    lon: float,
    available: int,
    required: int,
    capacity: int = 50,
) -> ZoneInput:
    return ZoneInput(
        zone_id=zone_id,
        name=name,
        latitude=lat,
        longitude=lon,
        available_drivers=available,
        required_drivers=required,
        max_capacity=capacity,
    )


def _make_prediction(
    zone_id: str, demand: float, event_influence: bool = False
) -> PredictionRecord:
    return PredictionRecord(
        zone_id=zone_id,
        predicted_demand=demand,
        timestamp=REF_TIME,
        event_influence=event_influence,
        event_influence_factor=0.8 if event_influence else 0.0,
    )


def _make_driver(
    driver_id: str,
    zone_id: str,
    status: str = "Available",
    willing: bool = True,
) -> DriverRecord:
    return DriverRecord(
        driver_id=driver_id,
        current_zone=zone_id,
        status=status,
        willing_to_reposition=willing,
    )


def _make_event(
    event_id: str,
    zone_id: str,
    status: str = "upcoming",
    category: str = "cricket",
    attendance: int = 35000,
    start_time: str = "18:45",
    end_time: str = "22:00",
    lat: float = 12.98,
    lon: float = 77.60,
) -> EventRecord:
    return EventRecord(
        event_id=event_id,
        name=f"Event {event_id}",
        category=category,
        venue=f"Venue {zone_id}",
        zone_id=zone_id,
        latitude=lat,
        longitude=lon,
        date="2026-12-27",
        start_time=start_time,
        end_time=end_time,
        estimated_attendance=attendance,
        status=status,
    )


class TestDijkstraRoadGraph:
    def test_multi_hop_shortest_path(self) -> None:
        graph = RoadGraph.from_edges(
            [
                ("A", "B", 3.0),
                ("B", "C", 4.0),
                ("A", "C", 10.0),
            ]
        )
        result = graph.dijkstra("A", "C")
        assert result.reachable is True
        assert result.distance_km == 7.0
        assert result.path == ["A", "B", "C"]

    def test_same_zone_zero_distance(self) -> None:
        graph = RoadGraph.from_edges([("A", "B", 2.5)])
        result = graph.dijkstra("A", "A")
        assert result.reachable is True
        assert result.distance_km == 0.0
        assert result.path == ["A"]

    def test_unreachable_destination(self) -> None:
        graph = RoadGraph.from_edges([("A", "B", 2.0)], nodes=["A", "B", "ISLAND"])
        result = graph.dijkstra("A", "ISLAND")
        assert result.reachable is False
        assert result.distance_km is None
        assert result.path == []

    def test_missing_node_returns_unreachable(self) -> None:
        graph = RoadGraph.from_edges([("A", "B", 2.0)])
        result = graph.dijkstra("A", "UNKNOWN")
        assert result.reachable is False
        assert result.distance_km is None


class TestSupplyDemandAndAllocation:
    def test_one_shortage_and_one_surplus_zone(self) -> None:
        zones = [
            _make_zone("Z1", "Stadium", 12.98, 77.60, available=1, required=3),
            _make_zone("Z2", "Koramangala", 12.93, 77.62, available=4, required=2),
        ]
        preds = [_make_prediction("Z1", 3.0), _make_prediction("Z2", 2.0)]
        drivers = [
            _make_driver("D1", "Z1"),
            _make_driver("D2", "Z2"),
            _make_driver("D3", "Z2"),
            _make_driver("D4", "Z2"),
            _make_driver("D5", "Z2"),
        ]
        graph = RoadGraph.from_edges([("Z1", "Z2", 5.5)])

        result = generate_recommendations(zones, preds, drivers, [], road_graph=graph)
        assert result["total_recommendations"] == 2
        assert result["unfulfilled_driver_requirements"] == 0
        assert result["remaining_shortages"] == []
        for rec in result["recommendations"]:
            assert rec["from_zone"] == "Koramangala"
            assert rec["to_zone"] == "Stadium"
            assert rec["estimated_distance_km"] == 5.5

    def test_multiple_shortage_and_surplus_zones(self) -> None:
        zones = [
            _make_zone("S1", "ShortOne", 12.98, 77.60, available=0, required=2),
            _make_zone("S2", "ShortTwo", 13.00, 77.59, available=0, required=2),
            _make_zone("P1", "PlusOne", 12.93, 77.62, available=3, required=1),
            _make_zone("P2", "PlusTwo", 12.97, 77.64, available=3, required=1),
        ]
        preds = [
            _make_prediction("S1", 2.0),
            _make_prediction("S2", 2.0),
            _make_prediction("P1", 1.0),
            _make_prediction("P2", 1.0),
        ]
        drivers = [
            _make_driver("D1", "P1"),
            _make_driver("D2", "P1"),
            _make_driver("D3", "P1"),
            _make_driver("D4", "P2"),
            _make_driver("D5", "P2"),
            _make_driver("D6", "P2"),
        ]
        graph = RoadGraph.from_edges(
            [
                ("P1", "S1", 4.0),
                ("P1", "S2", 9.0),
                ("P2", "S1", 8.0),
                ("P2", "S2", 3.5),
            ]
        )

        result = generate_recommendations(zones, preds, drivers, [], road_graph=graph)
        assert result["total_recommendations"] == 4
        assert result["unfulfilled_driver_requirements"] == 0
        # Source caps honored (at most 2 from each surplus zone)
        from_counts: dict[str, int] = {}
        to_counts: dict[str, int] = {}
        for rec in result["recommendations"]:
            from_counts[rec["from_zone"]] = from_counts.get(rec["from_zone"], 0) + 1
            to_counts[rec["to_zone"]] = to_counts.get(rec["to_zone"], 0) + 1
        assert from_counts["PlusOne"] == 2
        assert from_counts["PlusTwo"] == 2
        assert to_counts["ShortOne"] == 2
        assert to_counts["ShortTwo"] == 2

    def test_no_shortage_returns_empty_list(self) -> None:
        zones = [
            _make_zone("Z1", "ZoneOne", 12.98, 77.60, available=3, required=2),
            _make_zone("Z2", "ZoneTwo", 12.93, 77.62, available=2, required=2),
        ]
        preds = [_make_prediction("Z1", 2.0), _make_prediction("Z2", 2.0)]
        drivers = [
            _make_driver("D1", "Z1"),
            _make_driver("D2", "Z1"),
            _make_driver("D3", "Z1"),
            _make_driver("D4", "Z2"),
            _make_driver("D5", "Z2"),
        ]
        graph = RoadGraph.from_edges([("Z1", "Z2", 4.0)])

        result = generate_recommendations(zones, preds, drivers, [], road_graph=graph)
        assert result["total_recommendations"] == 0
        assert result["recommendations"] == []
        assert result["unfulfilled_driver_requirements"] == 0

    def test_no_surplus_returns_empty_and_reports_shortages(self) -> None:
        zones = [
            _make_zone("Z1", "ZoneOne", 12.98, 77.60, available=1, required=3),
            _make_zone("Z2", "ZoneTwo", 12.93, 77.62, available=2, required=2),
        ]
        preds = [_make_prediction("Z1", 3.0), _make_prediction("Z2", 2.0)]
        drivers = [
            _make_driver("D1", "Z1"),
            _make_driver("D2", "Z2"),
            _make_driver("D3", "Z2"),
        ]
        graph = RoadGraph.from_edges([("Z1", "Z2", 4.0)])

        result = generate_recommendations(zones, preds, drivers, [], road_graph=graph)
        assert result["total_recommendations"] == 0
        assert result["recommendations"] == []
        assert result["unfulfilled_driver_requirements"] == 2
        assert result["remaining_shortages"] == [
            {"zone_id": "Z1", "zone_name": "ZoneOne", "missing_drivers": 2, "reason": "no zone has spare drivers"}
        ]

    def test_no_available_drivers(self) -> None:
        zones = [
            _make_zone("Z1", "Short", 12.98, 77.60, available=0, required=2),
            _make_zone("Z2", "Other", 12.93, 77.62, available=0, required=0),
        ]
        preds = [_make_prediction("Z1", 2.0), _make_prediction("Z2", 0.0)]
        drivers = [
            _make_driver("D1", "Z2", status="Busy"),
            _make_driver("D2", "Z2", status="Offline"),
            _make_driver("D3", "Z2", status="Repositioning"),
        ]
        graph = RoadGraph.from_edges([("Z1", "Z2", 3.0)])

        result = generate_recommendations(zones, preds, drivers, [], road_graph=graph)
        assert result["total_recommendations"] == 0
        assert result["unfulfilled_driver_requirements"] == 2

    def test_unwilling_drivers_excluded(self) -> None:
        zones = [
            _make_zone("Z1", "Short", 12.98, 77.60, available=0, required=2),
            _make_zone("Z2", "Surplus", 12.93, 77.62, available=3, required=1),
        ]
        preds = [_make_prediction("Z1", 2.0), _make_prediction("Z2", 1.0)]
        drivers = [
            _make_driver("D1", "Z2", status="Available", willing=False),
            _make_driver("D2", "Z2", status="Available", willing=False),
            _make_driver("D3", "Z2", status="Available", willing=True),
        ]
        graph = RoadGraph.from_edges([("Z1", "Z2", 3.0)])

        result = generate_recommendations(zones, preds, drivers, [], road_graph=graph)
        assert result["total_recommendations"] == 1
        assert result["recommendations"][0]["driver_id"] == "D3"
        assert result["unfulfilled_driver_requirements"] == 1

    def test_busy_offline_repositioning_drivers_excluded(self) -> None:
        zones = [
            _make_zone("Z1", "Short", 12.98, 77.60, available=0, required=3),
            _make_zone("Z2", "Surplus", 12.93, 77.62, available=2, required=0),
        ]
        preds = [_make_prediction("Z1", 3.0), _make_prediction("Z2", 0.0)]
        drivers = [
            _make_driver("D_AVAIL", "Z2", status="Available", willing=True),
            _make_driver("D_BUSY", "Z2", status="Busy", willing=True),
            _make_driver("D_OFF", "Z2", status="Offline", willing=True),
            _make_driver("D_REPO", "Z2", status="Repositioning", willing=True),
        ]
        graph = RoadGraph.from_edges([("Z1", "Z2", 3.0)])

        result = generate_recommendations(zones, preds, drivers, [], road_graph=graph)
        assigned_ids = [rec["driver_id"] for rec in result["recommendations"]]
        assert assigned_ids == ["D_AVAIL"]

    def test_destination_reaches_required_and_never_exceeds(self) -> None:
        zones = [
            _make_zone("Z1", "Short", 12.98, 77.60, available=1, required=2),
            _make_zone("Z2", "Surplus", 12.93, 77.62, available=10, required=2),
        ]
        preds = [_make_prediction("Z1", 2.0), _make_prediction("Z2", 2.0)]
        drivers = [_make_driver("D0", "Z1")] + [
            _make_driver(f"D{i}", "Z2") for i in range(1, 11)
        ]
        graph = RoadGraph.from_edges([("Z1", "Z2", 4.0)])

        result = generate_recommendations(zones, preds, drivers, [], road_graph=graph)
        assert result["total_recommendations"] == 1
        assert result["unfulfilled_driver_requirements"] == 0

    def test_source_never_falls_below_required_supply(self) -> None:
        zones = [
            _make_zone("Z1", "Short", 12.98, 77.60, available=0, required=5),
            _make_zone("Z2", "Surplus", 12.93, 77.62, available=4, required=3),
        ]
        preds = [_make_prediction("Z1", 5.0), _make_prediction("Z2", 3.0)]
        drivers = [_make_driver(f"D{i}", "Z2") for i in range(1, 5)]
        graph = RoadGraph.from_edges([("Z1", "Z2", 4.0)])

        result = generate_recommendations(zones, preds, drivers, [], road_graph=graph)
        assert result["total_recommendations"] == 1
        assert result["unfulfilled_driver_requirements"] == 4

    def test_unreachable_destinations_ignored(self) -> None:
        zones = [
            _make_zone("Z1", "DisconnectedShort", 12.98, 77.60, available=0, required=2),
            _make_zone("Z2", "Surplus", 12.981, 77.601, available=3, required=1),
        ]
        preds = [_make_prediction("Z1", 2.0), _make_prediction("Z2", 1.0)]
        drivers = [_make_driver(f"D{i}", "Z2") for i in range(1, 4)]
        # No edge between Z1 and Z2 even though coordinates are very close
        graph = RoadGraph.from_edges([], nodes=["Z1", "Z2"])

        result = generate_recommendations(zones, preds, drivers, [], road_graph=graph)
        assert result["total_recommendations"] == 0
        assert result["recommendations"] == []
        assert result["unfulfilled_driver_requirements"] == 2

    def test_each_driver_assigned_at_most_once_and_status_unchanged(self) -> None:
        zones = [
            _make_zone("Z1", "S1", 12.98, 77.60, available=0, required=3),
            _make_zone("Z2", "S2", 13.00, 77.59, available=0, required=3),
            _make_zone("Z3", "Surplus", 12.93, 77.62, available=4, required=0),
        ]
        preds = [
            _make_prediction("Z1", 3.0),
            _make_prediction("Z2", 3.0),
            _make_prediction("Z3", 0.0),
        ]
        drivers = [_make_driver(f"D{i}", "Z3") for i in range(1, 5)]
        graph = RoadGraph.from_edges([("Z3", "Z1", 3.0), ("Z3", "Z2", 3.5)])

        result = generate_recommendations(zones, preds, drivers, [], road_graph=graph)
        assigned_ids = [rec["driver_id"] for rec in result["recommendations"]]
        assert len(assigned_ids) == len(set(assigned_ids))
        assert all(driver.status == "Available" for driver in drivers)

    def test_invalid_zone_id_raises_value_error(self) -> None:
        zones = [_make_zone("Z1", "OnlyZone", 12.98, 77.60, available=1, required=1)]
        preds = [_make_prediction("Z1", 1.0)]
        drivers = [_make_driver("D1", "INVALID_ZONE")]

        with pytest.raises(ValueError, match="INVALID_ZONE"):
            generate_recommendations(zones, preds, drivers, [])

    def test_duplicate_driver_id_raises_value_error(self) -> None:
        zones = [_make_zone("Z1", "OnlyZone", 12.98, 77.60, available=2, required=1)]
        preds = [_make_prediction("Z1", 1.0)]
        drivers = [_make_driver("D1", "Z1"), _make_driver("D1", "Z1")]

        with pytest.raises(ValueError, match="Duplicate driver_id"):
            generate_recommendations(zones, preds, drivers, [])


class TestEventAwarePriorityScoring:
    def test_upcoming_event_raises_destination_priority(self) -> None:
        zones = [
            _make_zone("Z1", "NoEventShort", 12.98, 77.60, available=0, required=2),
            _make_zone("Z2", "EventShort", 13.00, 77.59, available=0, required=2),
            _make_zone("Z3", "Surplus", 12.93, 77.62, available=2, required=1),
        ]
        preds = [
            _make_prediction("Z1", 2.0, event_influence=False),
            _make_prediction("Z2", 2.0, event_influence=True),
            _make_prediction("Z3", 1.0),
        ]
        drivers = [_make_driver("D1", "Z3"), _make_driver("D2", "Z3")]
        events = [
            _make_event("E1", "Z2", status="upcoming", category="cricket", attendance=35000)
        ]
        graph = RoadGraph.from_edges([("Z3", "Z1", 5.0), ("Z3", "Z2", 5.0)])

        result = generate_recommendations(
            zones, preds, drivers, events, road_graph=graph, reference_time=REF_TIME
        )
        assert result["total_recommendations"] == 1
        assert result["recommendations"][0]["to_zone"] == "EventShort"
        assert "cricket" in result["recommendations"][0]["reason"].lower()

    def test_nearby_driver_preferred_when_priorities_comparable(self) -> None:
        zones = [
            _make_zone("DEST", "Target", 12.98, 77.60, available=0, required=1),
            _make_zone("NEAR", "NearSurplus", 12.97, 77.62, available=2, required=1),
            _make_zone("FAR", "FarSurplus", 12.84, 77.68, available=2, required=1),
        ]
        preds = [
            _make_prediction("DEST", 1.0),
            _make_prediction("NEAR", 1.0),
            _make_prediction("FAR", 1.0),
        ]
        drivers = [
            _make_driver("D_NEAR", "NEAR"),
            _make_driver("D_NEAR_2", "NEAR"),
            _make_driver("D_FAR", "FAR"),
            _make_driver("D_FAR_2", "FAR"),
        ]
        graph = RoadGraph.from_edges([("NEAR", "DEST", 3.0), ("FAR", "DEST", 20.0)])

        result = generate_recommendations(zones, preds, drivers, [], road_graph=graph)
        assert result["total_recommendations"] == 1
        assert result["recommendations"][0]["from_zone"] == "NearSurplus"
        assert result["recommendations"][0]["estimated_distance_km"] == 3.0

    def test_completed_event_scores_zero_and_no_double_counting(self) -> None:
        zones = [_make_zone("Z1", "Stadium", 12.98, 77.60, available=2, required=5)]
        preds = [_make_prediction("Z1", 5.0, event_influence=True)]
        states = build_zone_states(zones, preds)
        completed_event = _make_event("E_DONE", "Z1", status="completed")

        score, matched = calculate_event_priority(
            zone=states["Z1"], events=[completed_event], reference_time=REF_TIME
        )
        assert score == 0.0
        assert matched is None

        # Required drivers come purely from predicted_demand (never +event attendance)
        assert calculate_required_drivers(5.2, max_capacity=10) == 6
        assert calculate_required_drivers(15.0, max_capacity=10) == 10

    def test_priority_weights_configurable(self) -> None:
        high_dist_penalty = PriorityWeights(
            shortage_weight=0.4, event_weight=0.1, distance_weight=0.5
        )
        low_dist_penalty = PriorityWeights(
            shortage_weight=0.4, event_weight=0.5, distance_weight=0.1
        )
        p1 = calculate_zone_priority(
            shortage=5,
            required_drivers=10,
            max_shortage=10,
            event_score=0.9,
            distance_km=20.0,
            weights=high_dist_penalty,
        )
        p2 = calculate_zone_priority(
            shortage=5,
            required_drivers=10,
            max_shortage=10,
            event_score=0.9,
            distance_km=20.0,
            weights=low_dist_penalty,
        )
        assert p2 > p1

    def test_identify_helpers_and_default_dataset_is_deterministic(self) -> None:
        zones, preds, drivers, events, graph = DataService().load_all()
        states = build_zone_states(zones, preds, drivers)
        assert len(identify_shortage_zones(states)) == 8
        assert len(identify_surplus_zones(states)) == 10

        run_a = generate_recommendations(zones, preds, drivers, events, road_graph=graph)
        run_b = generate_recommendations(zones, preds, drivers, events, road_graph=graph)
        assert run_a == run_b
        assert run_a["total_recommendations"] > 0
        assert run_a["unfulfilled_driver_requirements"] > 0
