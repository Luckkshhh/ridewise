"""Integration tests for all six RideWise FastAPI endpoints."""

from __future__ import annotations

import sys
from dataclasses import replace
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from fastapi.testclient import TestClient

from database.session import get_db
from main import app

client = TestClient(app)


@pytest.fixture(autouse=True)
def _force_csv_mode_for_offline_api_tests():
    """Ensure offline API tests do not require a live PostgreSQL connection."""
    original = app.state.db_settings
    app.state.db_settings = replace(original, use_database_backend=False)
    try:
        yield
    finally:
        app.state.db_settings = original
        app.dependency_overrides.clear()


def test_get_zones_returns_expected_structure() -> None:
    response = client.get("/zones")
    assert response.status_code == 200
    data = response.json()
    assert isinstance(data, list)
    assert len(data) == 18

    required_fields = {
        "zone_id",
        "name",
        "latitude",
        "longitude",
        "predicted_demand",
        "available_drivers",
        "required_drivers",
        "max_capacity",
        "status",
    }
    for zone in data:
        assert required_fields.issubset(zone.keys())
        assert zone["status"] in {"shortage", "balanced", "surplus"}

    names = {zone["name"] for zone in data}
    assert "MG Road" in names
    assert "Chinnaswamy Stadium" in names
    assert "BIEC" in names
    assert "Palace Grounds" in names
    assert "Manyata Tech Park" in names
    assert "Whitefield" in names
    assert "Koramangala" in names
    assert "Electronic City" in names
    assert "Indiranagar" in names
    assert "Jayanagar" in names
    assert "Marathahalli" in names


def test_get_zones_invalid_zone_id_returns_404() -> None:
    response = client.get("/zones?zone_id=Z999")
    assert response.status_code == 404
    assert "Z999" in response.json()["detail"]


def test_get_events_returns_expected_structure_and_filters() -> None:
    response = client.get("/events")
    assert response.status_code == 200
    data = response.json()
    assert isinstance(data, list)
    assert len(data) >= 3

    required_fields = {
        "event_id",
        "name",
        "category",
        "venue",
        "zone_id",
        "latitude",
        "longitude",
        "date",
        "start_time",
        "end_time",
        "estimated_attendance",
        "status",
    }
    categories = set()
    statuses = set()
    for event in data:
        assert required_fields.issubset(event.keys())
        categories.add(event["category"])
        statuses.add(event["status"])
    assert {"sports", "concert", "conference"}.issubset(categories)
    assert len(statuses) >= 1

    invalid_resp = client.get("/events?zone_id=BAD_ZONE")
    assert invalid_resp.status_code == 404


def test_get_predict_returns_expected_structure() -> None:
    response = client.get("/predict")
    assert response.status_code == 200
    data = response.json()
    assert isinstance(data, list)
    assert len(data) == 10

    required_fields = {
        "zone_id",
        "predicted_demand",
        "timestamp",
        "event_influence",
    }
    for item in data:
        assert required_fields.issubset(item.keys())
        assert item["predicted_demand"] >= 0
        assert isinstance(item["event_influence"], bool)

    invalid_resp = client.get("/predict?zone_id=NOPE")
    assert invalid_resp.status_code == 404


def test_get_drivers_returns_expected_structure() -> None:
    response = client.get("/drivers")
    assert response.status_code == 200
    data = response.json()
    assert isinstance(data, list)
    assert len(data) == 250

    required_fields = {
        "driver_id",
        "id",
        "current_zone",
        "zone",
        "lat",
        "lng",
        "status",
        "willing_to_reposition",
    }
    driver_ids = set()
    for driver in data:
        assert required_fields.issubset(driver.keys())
        assert driver["status"] in {"available", "on trip", "offline", "repositioning"}
        driver_ids.add(driver["driver_id"])
    assert len(driver_ids) == 250

    invalid_resp = client.get("/drivers?zone_id=Z_INVALID")
    assert invalid_resp.status_code == 404


def test_post_reposition_returns_valid_recommendations_without_mutating_drivers() -> None:
    before_drivers = client.get("/drivers").json()
    response = client.post("/reposition")
    assert response.status_code == 200
    data = response.json()

    assert set(data.keys()) == {
        "total_recommendations",
        "recommendations",
        "remaining_shortages",
        "unfulfilled_driver_requirements",
        "zones",
    }
    assert data["total_recommendations"] == len(data["recommendations"])
    assert data["total_recommendations"] > 0

    assigned_ids = set()
    for rec in data["recommendations"]:
        assert set(rec.keys()) == {
            "driver_id",
            "from_zone",
            "to_zone",
            "from_zone_id",
            "to_zone_id",
            "reason",
            "estimated_distance_km",
            "priority_score",
        }
        assert rec["estimated_distance_km"] > 0
        assert rec["driver_id"] not in assigned_ids
        assigned_ids.add(rec["driver_id"])

    after_drivers = client.get("/drivers").json()
    assert before_drivers == after_drivers


def test_post_reposition_with_custom_provider_payload_and_empty_case() -> None:
    payload = {
        "zones": [
            {
                "zone_id": "A",
                "name": "Alpha",
                "latitude": 12.97,
                "longitude": 77.59,
                "available_drivers": 2,
                "required_drivers": 2,
                "max_capacity": 10,
            }
        ],
        "predictions": [
            {
                "zone_id": "A",
                "predicted_demand": 2.0,
                "timestamp": "2026-12-27T18:15:00+05:30",
                "event_influence": False,
            }
        ],
        "drivers": [
            {
                "driver_id": "X1",
                "current_zone": "A",
                "status": "Available",
                "willing_to_reposition": True,
            },
            {
                "driver_id": "X2",
                "current_zone": "A",
                "status": "Available",
                "willing_to_reposition": True,
            },
        ],
        "events": [],
        "edges": [],
    }
    response = client.post("/reposition", json=payload)
    assert response.status_code == 200
    data = response.json()
    assert data["total_recommendations"] == 0
    assert data["recommendations"] == []
    assert data["unfulfilled_driver_requirements"] == 0


def test_post_reposition_rejects_invalid_zone_reference() -> None:
    payload = {
        "zones": [
            {
                "zone_id": "A",
                "name": "Alpha",
                "latitude": 12.97,
                "longitude": 77.59,
                "available_drivers": 1,
                "required_drivers": 1,
                "max_capacity": 10,
            }
        ],
        "predictions": [
            {
                "zone_id": "A",
                "predicted_demand": 1.0,
                "timestamp": "2026-12-27T18:15:00+05:30",
                "event_influence": False,
            }
        ],
        "drivers": [
            {
                "driver_id": "X1",
                "current_zone": "MISSING_ZONE",
                "status": "Available",
                "willing_to_reposition": True,
            }
        ],
        "events": [],
        "edges": [],
    }
    response = client.post("/reposition", json=payload)
    assert response.status_code == 400
    assert "MISSING_ZONE" in response.json()["detail"]


def test_post_reposition_rejects_duplicate_driver_ids() -> None:
    payload = {
        "drivers": [
            {
                "driver_id": "DUP1",
                "current_zone": "Z01",
                "status": "Available",
                "willing_to_reposition": True,
            },
            {
                "driver_id": "DUP1",
                "current_zone": "Z02",
                "status": "Available",
                "willing_to_reposition": True,
            },
        ]
    }
    response = client.post("/reposition", json=payload)
    assert response.status_code == 422


def test_get_dashboard_returns_aggregated_metrics() -> None:
    response = client.get("/dashboard")
    assert response.status_code == 200
    data = response.json()

    required_fields = {
        "total_zones",
        "total_drivers",
        "available_drivers",
        "busy_drivers",
        "offline_drivers",
        "repositioning_drivers",
        "shortage_zone_count",
        "surplus_zone_count",
        "balanced_zone_count",
        "upcoming_event_count",
        "total_predicted_demand",
        "total_recommendations",
        "zone_summaries",
    }
    assert required_fields.issubset(data.keys())
    assert data["total_zones"] == 18
    assert data["total_drivers"] == 250
    assert (
        data["available_drivers"]
        + data["busy_drivers"]
        + data["offline_drivers"]
        + data["repositioning_drivers"]
        == 250
    )
    assert (
        data["shortage_zone_count"]
        + data["surplus_zone_count"]
        + data["balanced_zone_count"]
        == 18
    )
    assert len(data["zone_summaries"]) == 18


def test_cors_and_swagger_enabled() -> None:
    docs_resp = client.get("/docs")
    assert docs_resp.status_code == 200

    cors_resp = client.options(
        "/zones",
        headers={
            "Origin": "http://localhost:3000",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert cors_resp.status_code == 200
    assert cors_resp.headers.get("access-control-allow-origin") in {
        "*",
        "http://localhost:3000",
    }


def test_database_backed_endpoints_use_db_service_and_close_session() -> None:
    from services.data_service import DataService

    csv_data = DataService()
    zones, predictions, drivers, events, _ = csv_data.load_all()
    mock_db = MagicMock()

    def _override_get_db():
        yield mock_db

    app.state.db_settings = replace(app.state.db_settings, use_database_backend=True)
    app.dependency_overrides[get_db] = _override_get_db

    with (
        patch(
            "main.load_api_inputs_from_db",
            return_value=(zones, predictions, drivers, events),
        ) as mock_load,
        patch("main.save_reposition_recommendations") as mock_save,
    ):
        assert client.get("/zones").status_code == 200
        assert client.get("/events").status_code == 200
        assert client.get("/predict").status_code == 200
        assert client.get("/drivers").status_code == 200
        assert client.get("/dashboard").status_code == 200
        repo_resp = client.post("/reposition")
        assert repo_resp.status_code == 200
        assert mock_load.call_count == 6
        if repo_resp.json()["total_recommendations"] > 0:
            mock_save.assert_called_once()


def test_frontend_compatible_endpoints_and_auth() -> None:
    zones = client.get("/zones").json()
    assert {"id", "lat", "lng", "fleet"}.issubset(zones[0].keys())
    assert zones[0]["fleet"] == zones[0]["available_drivers"] + zones[0]["required_drivers"]

    events = client.get("/events").json()
    assert {"id", "zone", "lat", "lng", "start", "end", "attendance"}.issubset(events[0].keys())

    dash = client.get("/dashboard").json()
    assert "model" in dash

    login_no_db = client.post("/login", json={"driverId": "KA-D001", "pin": "1234"})
    assert login_no_db.status_code == 503

    signup_no_db = client.post(
        "/signup",
        json={"loginName": "operator1", "password": "secret", "role": "operator"},
    )
    assert signup_no_db.status_code == 503

    fp_verify = client.post(
        "/forgot-password/verify",
        json={"loginName": "KA-D001", "driverId": "KA-D001"},
    )
    assert fp_verify.status_code == 200

    fp_reset = client.post(
        "/forgot-password/reset",
        json={"loginName": "KA-D001", "driverId": "KA-D001", "newPassword": "newpw"},
    )
    assert fp_reset.status_code == 200

    login_bad = client.post("/login", json={"driverId": "KA-D001", "pin": "9999"})
    assert login_bad.status_code == 503

    health = client.get("/health")
    assert health.status_code == 200
    assert "status" in health.json()
    assert "ml_model" in health.json()

    patch_no_db = client.patch("/drivers/KA-D001/status", json={"status": "available"})
    assert patch_no_db.status_code == 503
    assert client.get("/responses").status_code == 200
    resp_post = client.post("/responses/KA-D001", json={"status": "accepted", "to": "Z01"})
    assert resp_post.status_code == 200
    assert resp_post.json() == {"status": "accepted", "to": "Z01"}


def test_operator_signup_and_recovery_require_database_generated_account() -> None:
    signup = client.post(
        "/signup",
        json={"loginName": "operator2", "password": "secret", "role": "operator"},
    )
    assert signup.status_code == 503

    login = client.post(
        "/login",
        json={"loginName": "operator2", "password": "secret", "role": "operator"},
    )
    assert login.status_code == 503

    verify = client.post(
        "/forgot-password/verify",
        json={"loginName": "operator2", "role": "operator"},
    )
    assert verify.status_code == 503

    reset = client.post(
        "/forgot-password/reset",
        json={
            "loginName": "operator2",
            "newPassword": "new-secret",
            "role": "operator",
        },
    )
    assert reset.status_code == 503
