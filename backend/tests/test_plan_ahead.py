"""Plan ahead (no-lag forecast, arrival-time limit) and the seeded Demo scenario."""

from __future__ import annotations

import copy
import sys
from dataclasses import replace
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np
import pytest

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from fastapi.testclient import TestClient

import main
from main import SPEED_KMPH, app
from services import ml_service
from services.demo_fleet import DEMO_PREFIX, make_demo_fleet

client = TestClient(app)


@pytest.fixture(autouse=True)
def _csv_mode():
    original = app.state.db_settings
    app.state.db_settings = replace(original, use_database_backend=False)
    try:
        yield
    finally:
        app.state.db_settings = original


def plan(**params):
    r = client.get("/reposition/plan", params=params)
    assert r.status_code == 200, r.text
    return r.json()


def test_nolag_model_has_no_lag_feature_and_reports_mae() -> None:
    bundle = ml_service.load_nolag_bundle()
    assert not (ml_service.LAG_FEATURES & set(bundle["feature_columns"]))
    info = ml_service.nolag_model_info()
    assert info["mae"] and 0 < info["mae"] < 10
    print(f"no-lag model MAE {info['mae']}, RMSE {info['rmse']}")


def test_nolag_forecast_ignores_recorded_demand_but_the_normal_model_does_not() -> None:
    """Strongest leak check: change every recorded demand value; the no-lag forecast must not move."""
    ctx = ml_service._load_ml_context(None)
    altered = dict(ctx)
    altered["zone_series"] = {z: s * 0 + 500 for z, s in ctx["zone_series"].items()}
    altered["zone_means"] = {z: 500.0 for z in ctx["zone_means"]}
    nolag = ml_service.load_nolag_bundle()
    for hour in (10.0, 18.5):
        for scenario in ("normal", "event"):
            a, _ = ml_service._predict_from_context(ctx, hour, scenario, bundle=nolag)
            b, _ = ml_service._predict_from_context(altered, hour, scenario, bundle=nolag)
            assert a == b, (hour, scenario)
    n1, _ = ml_service._predict_from_context(ctx, 10.0, "normal")
    n2, _ = ml_service._predict_from_context(altered, 10.0, "normal")
    assert n1 != n2, "control: the normal model does read recorded demand"


@pytest.mark.parametrize("ahead", [15, 30])
@pytest.mark.parametrize("hour", [10.0, 18.0])
@pytest.mark.parametrize("demo", [False, True])
def test_every_move_arrives_before_the_window_and_within_10_km(ahead, hour, demo) -> None:
    p = plan(hour=hour, scenario="event", ahead_minutes=ahead, demo=demo)
    assert p["ahead_minutes"] == ahead and p["demo"] is demo
    assert p["max_distance_km"] == pytest.approx(min(10.0, SPEED_KMPH * ahead / 60))
    for m in p["moves"]:
        assert m["km"] <= 10.0
        assert m["km"] / SPEED_KMPH * 60 <= ahead, m
        assert m["travelMin"] <= ahead
    assert p["unmet_after"] <= p["unmet_before"]
    # a driver who would arrive late is never counted: after = before + moves in - moves out, nothing else
    rows = {z["zone_id"]: z for z in p["zones"]}
    for z in rows.values():
        assert z["available_after"] == z["available_before"] + z["drivers_in"] - z["drivers_out"]
    assert sum(z["drivers_in"] for z in rows.values()) == len(p["moves"])


def test_default_request_is_unchanged() -> None:
    base, explicit = plan(hour=18.0, scenario="event"), plan(hour=18.0, scenario="event", ahead_minutes=0, demo=False)
    assert base["moves"] == explicit["moves"] and base["zones"] == explicit["zones"]
    assert base["max_distance_km"] == 10.0 and base["ahead_minutes"] == 0 and base["demo"] is False and "drivers" not in base
    assert client.get("/reposition", params={"hour": 18.0, "scenario": "event"}).json() == base["moves"]


def test_bad_ahead_is_rejected() -> None:
    assert client.get("/reposition/plan", params={"hour": 10, "ahead_minutes": 20}).status_code == 422
    assert client.get("/predict", params={"hour": 10, "ahead_minutes": 45}).status_code == 422


def test_predict_ahead_uses_no_lag_model_and_default_does_not() -> None:
    a = client.get("/predict", params={"hour": 18.5, "scenario": "event", "ahead_minutes": 30}).json()
    b = client.get("/predict", params={"hour": 18.5, "scenario": "event"}).json()
    nolag = ml_service.load_nolag_bundle()
    ctx = ml_service._load_ml_context(None)
    assert a["demand"] == ml_service._predict_from_context(ctx, 18.5, "event", bundle=nolag)[0]
    assert b["demand"] == ml_service._predict_from_context(ctx, 18.5, "event")[0]


def test_demo_fleet_is_seeded_sized_to_demand_and_uneven() -> None:
    p = plan(hour=18.0, scenario="event", demo=True)
    fleet = p["drivers"]
    assert fleet == plan(hour=18.0, scenario="event", demo=True)["drivers"], "same seed, same fleet"
    assert all(d["id"].startswith(DEMO_PREFIX) for d in fleet)
    assert len(fleet) == sum(z["required_drivers"] for z in p["zones"])
    assert sum(z["available_before"] for z in p["zones"]) == len(fleet)
    counts = [z["available_before"] for z in p["zones"]]
    assert max(counts) >= 3 * max(1, min(counts)), counts
    assert make_demo_fleet(["a", "b"], 10) == make_demo_fleet(["a", "b"], 10)


def test_demo_and_plan_ahead_save_nothing_but_the_normal_view_still_does() -> None:
    """With a database session, demo and plan-ahead must not save predictions; the normal call still does."""
    csv = main._load_validated_data(None)
    calls = []
    real = ml_service.predict_zones_for_hour

    def spy(db, hour, scenario="event", persist=True, nolag=False):
        calls.append({"persist": persist, "nolag": nolag})
        return real(db=None, hour=hour, scenario=scenario, persist=False, nolag=nolag)

    db = MagicMock()
    with patch.object(main, "_load_validated_data", return_value=csv), patch.object(ml_service, "predict_zones_for_hour", spy), \
            patch.object(main, "save_reposition_recommendations") as save_recs, patch.object(ml_service, "save_predictions_upsert") as save_preds:
        main._build_plan(db, 18.0, "event", 10.0)
        main._build_plan(db, 18.0, "event", 10.0, 0, True)
        main._build_plan(db, 18.0, "event", 10.0, 30, False)
        main._build_plan(db, 18.0, "event", 10.0, 30, True)
    assert calls == [{"persist": True, "nolag": False}, {"persist": False, "nolag": False}, {"persist": True, "nolag": True}, {"persist": False, "nolag": True}]
    save_recs.assert_not_called()
    # the persist flag is only honoured by the normal model; the no-lag path never calls the saver
    with patch.object(ml_service, "_load_ml_context", return_value=ml_service._load_ml_context(None)), patch.object(ml_service, "save_predictions_upsert") as saver:
        ml_service.predict_zones_for_hour(db, 18.0, "event", persist=True, nolag=True)
        ml_service.predict_for_frontend(db, 18.0, "event", 60, persist=True, nolag=True)
        saver.assert_not_called()
        ml_service.predict_zones_for_hour(db, 18.0, "event", persist=True)
        saver.assert_called_once()


def test_demo_drivers_cannot_be_stored() -> None:
    r = client.post("/responses/DEMO-001", json={"status": "accepted", "to": "Z01"})
    assert r.status_code == 400


def test_report_unmet_demand_with_and_without_repositioning(capsys) -> None:
    rows = []
    for planned_at in (10.0, 18.0):  # the time the plan is made; the demand window starts `ahead` minutes later
        for scenario in ("normal", "event"):
            for ahead in (0, 15, 30):
                p = plan(hour=planned_at + ahead / 60, scenario=scenario, ahead_minutes=ahead, demo=True)
                assert p["unmet_after"] <= p["unmet_before"]
                rows.append(f"planned {planned_at:05.2f} {scenario:6} ahead {ahead:2}: fleet {len(p['drivers']):3} unmet {p['unmet_before']:3} -> {p['unmet_after']:3} moves {len(p['moves']):2}")
    with capsys.disabled():
        print("\n" + "\n".join(rows))
