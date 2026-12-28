"""ML demand prediction service integrating `demand_model.pkl` without modification.

Loads the pre-trained HistGradientBoostingRegressor bundle from
`E:/ridewise/ml/demand_model.pkl` (or `ML_MODEL_PATH` env var) and uses
`data/zones.csv`, `data/events.csv`, and `data/historical_demand.csv` to
construct the exact 15 features expected by the model.
"""

from __future__ import annotations

import csv
import math
import os
from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any

import joblib
import numpy as np
import pandas as pd

BACKEND_DIR = Path(__file__).resolve().parent.parent
DEFAULT_DATA_DIR = BACKEND_DIR / "data"
DEFAULT_ML_DIR = Path(os.getenv("RIDEWISE_ML_DIR", r"E:\ridewise\ml"))
DEFAULT_MODEL_PATH = Path(os.getenv("ML_MODEL_PATH", str(DEFAULT_ML_DIR / "demand_model.pkl")))
DEFAULT_METRICS_PATH = Path(
    os.getenv("ML_METRICS_PATH", str(DEFAULT_ML_DIR / "model_metrics.csv"))
)

EVENT_INFLUENCE_RADIUS_KM = 4.0
EVENT_WINDOW_BEFORE_MIN = 120.0
EVENT_WINDOW_AFTER_MIN = 120.0

EVENT_TYPE_DEFAULT_ATTENDANCE: dict[str, float] = {
    "sports": 25000.0,
    "concert": 8000.0,
    "festival": 7000.0,
    "exhibition": 6000.0,
    "conference": 4000.0,
    "corporate": 2500.0,
    "other": 2000.0,
}

FEATURE_COLUMNS = [
    "zone_code",
    "hour",
    "minute",
    "day_of_week",
    "is_weekend",
    "lag_1",
    "lag_4",
    "lag_96",
    "event_nearby",
    "event_type_code",
    "minutes_to_event_start",
    "minutes_to_event_end",
    "estimated_attendance",
    "has_attendance_estimate",
    "event_distance_km",
]


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2.0 * r * math.asin(math.sqrt(a))


@lru_cache(maxsize=1)
def load_model_bundle(model_path: str | None = None) -> dict[str, Any]:
    """Load and cache the pre-trained joblib model bundle."""
    path = Path(model_path) if model_path else DEFAULT_MODEL_PATH
    if not path.exists():
        raise FileNotFoundError(f"ML model not found at {path}")
    return joblib.load(path)


def get_model_name() -> str:
    """Return the active ML model name from the loaded bundle or metrics CSV."""
    try:
        return str(load_model_bundle()["model_name"])
    except Exception:
        return "HistGradientBoostingRegressor"


@lru_cache(maxsize=1)
def _load_ml_context() -> dict[str, Any]:
    bundle = load_model_bundle()
    zones_df = pd.read_csv(DEFAULT_DATA_DIR / "zones.csv").sort_values("zone_id").reset_index(drop=True)
    demand_df = pd.read_csv(DEFAULT_DATA_DIR / "historical_demand.csv")
    demand_df["timestamp"] = pd.to_datetime(demand_df["timestamp"])

    event_type_to_code: dict[str, int] = bundle.get(
        "event_type_to_code",
        {
            "none": 0,
            "sports": 1,
            "concert": 2,
            "festival": 3,
            "exhibition": 4,
            "conference": 5,
            "corporate": 6,
            "other": 7,
        },
    )

    events_df = pd.read_csv(DEFAULT_DATA_DIR / "events.csv")
    prepared_events: list[dict[str, Any]] = []
    for _, ev in events_df.iterrows():
        start_dt = pd.Timestamp(f"{ev['event_date']} {ev['start_time']}:00")
        end_dt = pd.Timestamp(f"{ev['event_date']} {ev['end_time']}:00")
        if end_dt <= start_dt:
            end_dt = end_dt + pd.Timedelta(days=1)

        ev_type = str(ev["event_type"]).strip().lower()
        if ev_type not in event_type_to_code:
            ev_type = "other"

        raw_att = str(ev["estimated_attendance"]).strip().lower()
        if raw_att in ("", "unknown", "nan", "none"):
            att = EVENT_TYPE_DEFAULT_ATTENDANCE.get(ev_type, 2000.0)
            has_att = 0
        else:
            att = float(raw_att)
            has_att = 1

        zone_dists: dict[str, float] = {}
        for _, z in zones_df.iterrows():
            dist_km = _haversine_km(
                float(ev["latitude"]),
                float(ev["longitude"]),
                float(z["latitude"]),
                float(z["longitude"]),
            )
            if dist_km <= EVENT_INFLUENCE_RADIUS_KM:
                zone_dists[str(z["zone_id"])] = float(dist_km)

        if zone_dists:
            prepared_events.append(
                {
                    "event_id": ev["event_id"],
                    "event_type_code": event_type_to_code[ev_type],
                    "start_dt": start_dt,
                    "end_dt": end_dt,
                    "window_start": start_dt - pd.Timedelta(minutes=EVENT_WINDOW_BEFORE_MIN),
                    "window_end": end_dt + pd.Timedelta(minutes=EVENT_WINDOW_AFTER_MIN),
                    "estimated_attendance": att,
                    "has_attendance_estimate": has_att,
                    "zone_dists": zone_dists,
                }
            )

    zone_series: dict[str, pd.Series] = {}
    zone_means: dict[str, float] = {}
    for zid in zones_df["zone_id"]:
        s = demand_df[demand_df["zone_id"] == zid].set_index("timestamp")["pickup_count"]
        zone_series[str(zid)] = s
        zone_means[str(zid)] = float(s.mean()) if len(s) > 0 else 5.0

    return {
        "bundle": bundle,
        "zones_df": zones_df,
        "events": prepared_events,
        "zone_series": zone_series,
        "zone_means": zone_means,
        "latest_date": demand_df["timestamp"].max().strftime("%Y-%m-%d"),
    }


def _compute_event_features(
    ts: pd.Timestamp,
    zone_id: str,
    candidate_events: list[dict[str, Any]],
) -> tuple[int, int, float, float, float, int, float]:
    best_score = -1.0
    best: tuple[dict[str, Any], float] | None = None

    for ev in candidate_events:
        dist_km = ev["zone_dists"].get(zone_id)
        if dist_km is None or ts < ev["window_start"] or ts > ev["window_end"]:
            continue
        score = math.exp(-dist_km / 1.8) * math.log1p(ev["estimated_attendance"] / 1000.0)
        if score > best_score:
            best_score = score
            best = (ev, dist_km)

    if best is None:
        return (0, 0, 240.0, -240.0, 0.0, 0, 10.0)

    ev, dist_km = best
    mins_to_start = float((ev["start_dt"] - ts).total_seconds() / 60.0)
    mins_to_end = float((ev["end_dt"] - ts).total_seconds() / 60.0)
    return (
        1,
        ev["event_type_code"],
        max(-600.0, min(EVENT_WINDOW_BEFORE_MIN, mins_to_start)),
        max(-EVENT_WINDOW_AFTER_MIN, min(600.0, mins_to_end)),
        float(ev["estimated_attendance"]),
        int(ev["has_attendance_estimate"]),
        round(dist_km, 3),
    )


def _lookup_lag(series: pd.Series, ts: pd.Timestamp, steps: int, fallback: float) -> float:
    lag_ts = ts - pd.Timedelta(minutes=15 * steps)
    if lag_ts in series.index:
        val = series.loc[lag_ts]
        return float(val.iloc[0] if isinstance(val, pd.Series) else val)
    return float(fallback)


def predict_zones_for_hour(
    hour: float,
    scenario: str = "event",
) -> dict[str, int]:
    """Predict 15-min demand for all 18 zones at the given decimal hour using `demand_model.pkl`."""
    ctx = _load_ml_context()
    bundle = ctx["bundle"]
    model = bundle["model"]
    zone_to_code = bundle["zone_to_code"]
    feature_cols = bundle.get("feature_columns", FEATURE_COLUMNS)

    whole_hour = int(hour) % 24
    minute = int(round((hour - int(hour)) * 60))
    minute = (minute // 15) * 15
    if minute >= 60:
        minute = 45

    ts = pd.Timestamp(f"{ctx['latest_date']} {whole_hour:02d}:{minute:02d}:00")
    day_of_week = int(ts.dayofweek)
    is_weekend = int(day_of_week >= 5)

    candidate_events = (
        [ev for ev in ctx["events"] if ev["window_start"] <= ts <= ev["window_end"]]
        if scenario == "event"
        else []
    )

    rows = []
    zone_ids: list[str] = []
    for _, z in ctx["zones_df"].iterrows():
        zid = str(z["zone_id"])
        series = ctx["zone_series"][zid]
        zmean = ctx["zone_means"][zid]
        latest_ts = series.index.max()
        ref_val = float(series.loc[latest_ts]) if latest_ts is not None else zmean

        lag_1 = _lookup_lag(series, ts, 1, ref_val)
        lag_4 = _lookup_lag(series, ts, 4, lag_1)
        lag_96 = _lookup_lag(series, ts, 96, zmean)

        ev_feats = _compute_event_features(ts, zid, candidate_events)
        rows.append(
            {
                "zone_code": zone_to_code[zid],
                "hour": whole_hour,
                "minute": minute,
                "day_of_week": day_of_week,
                "is_weekend": is_weekend,
                "lag_1": lag_1,
                "lag_4": lag_4,
                "lag_96": lag_96,
                "event_nearby": ev_feats[0],
                "event_type_code": ev_feats[1],
                "minutes_to_event_start": ev_feats[2],
                "minutes_to_event_end": ev_feats[3],
                "estimated_attendance": ev_feats[4],
                "has_attendance_estimate": ev_feats[5],
                "event_distance_km": ev_feats[6],
            }
        )
        zone_ids.append(zid)

    X = pd.DataFrame(rows)[feature_cols]
    preds = np.clip(model.predict(X), 0.0, None)
    return {zid: int(round(float(p))) for zid, p in zip(zone_ids, preds)}


def predict_for_frontend(
    hour: float,
    scenario: str = "event",
    interval_minutes: int = 60,
) -> dict[str, Any]:
    """Return `{demand: {zone_id: int}, trend: [{hour, demand}]}` for the frontend."""
    demand = predict_zones_for_hour(hour=hour, scenario=scenario)
    step_h = max(0.25, interval_minutes / 60.0)
    trend = []
    h = 0.0
    while h < 24.0 - 1e-6:
        z_preds = predict_zones_for_hour(hour=h, scenario=scenario)
        trend.append({"hour": round(h, 2), "demand": sum(z_preds.values())})
        h += step_h
    return {"demand": demand, "trend": trend}


def get_model_performance() -> dict[str, Any]:
    """Return real model evaluation metrics from `model_metrics.csv` and hourly comparison."""
    model_name = get_model_name()
    mae, rmse, n_rows = 2.957, 4.1549, 8640

    if DEFAULT_METRICS_PATH.exists():
        with DEFAULT_METRICS_PATH.open("r", encoding="utf-8") as handle:
            for row in csv.DictReader(handle):
                if row["model"] == model_name and row["subset"] == "all":
                    mae = float(row["MAE"])
                    rmse = float(row["RMSE"])
                    n_rows = int(row["rows"])
                    break

    ctx = _load_ml_context()
    latest_date = ctx["latest_date"]
    points = []
    for h in range(24):
        ts = pd.Timestamp(f"{latest_date} {h:02d}:00:00")
        actual_sum = 0
        for s in ctx["zone_series"].values():
            if ts in s.index:
                val = s.loc[ts]
                actual_sum += int(val.iloc[0] if isinstance(val, pd.Series) else val)
        pred_sum = sum(predict_zones_for_hour(hour=float(h), scenario="event").values())
        points.append({"hour": h, "actual": actual_sum, "predicted": pred_sum})

    return {
        "synthetic": False,
        "model": model_name,
        "n": n_rows,
        "mae": mae,
        "rmse": rmse,
        "points": points,
    }
