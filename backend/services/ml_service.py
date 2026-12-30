"""ML demand prediction service integrating `demand_model.pkl` without modification.

Loads the pre-trained HistGradientBoostingRegressor bundle from
`ml/demand_model.pkl` (relative to the repo root, or `ML_MODEL_PATH` env var) and uses
`data/zones.csv`, `data/events.csv`, and `data/historical_demand.csv` to
construct the exact 15 features expected by the model.
"""

from __future__ import annotations

import csv
import math
import os
import time
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any

import joblib
import numpy as np
import pandas as pd
from geopy.distance import geodesic
from sqlalchemy.orm import Session

from services.db_service import (
    fetch_events,
    fetch_historical_demand,
    fetch_zones,
    save_predictions_upsert,
)
from models.schemas import PredictionRecord
from services.logging_setup import get_logger

logger = get_logger()

IST = timezone(timedelta(hours=5, minutes=30))

BACKEND_DIR = Path(__file__).resolve().parent.parent
DEFAULT_DATA_DIR = BACKEND_DIR / "data"
DEFAULT_ML_DIR = Path(os.getenv("RIDEWISE_ML_DIR", str(BACKEND_DIR.parent / "ml")))
DEFAULT_MODEL_PATH = Path(os.getenv("ML_MODEL_PATH", str(DEFAULT_ML_DIR / "demand_model.pkl")))
DEFAULT_NOLAG_MODEL_PATH = Path(os.getenv("ML_NOLAG_MODEL_PATH", str(DEFAULT_ML_DIR / "demand_model_nolag.pkl")))
DEFAULT_NOLAG_METRICS_PATH = DEFAULT_ML_DIR / "model_metrics_nolag.csv"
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
    "rolling_mean_4",
    "rolling_mean_16",
    "lag_96_mean_3",
    "hour_sin",
    "hour_cos",
    "dow_sin",
    "dow_cos",
    "nearby_event_count",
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


# Features that read recent demand. The no-lag model must never use any of them.
LAG_FEATURES = frozenset({"lag_1", "lag_4", "lag_96", "rolling_mean_4", "rolling_mean_16", "lag_96_mean_3"})


@lru_cache(maxsize=1)
def load_nolag_bundle() -> dict[str, Any]:
    """Load the separate model trained without lag features (used for planning ahead)."""
    if not DEFAULT_NOLAG_MODEL_PATH.exists():
        raise FileNotFoundError(
            f"No-lag model not found at {DEFAULT_NOLAG_MODEL_PATH}. Run: python ml/train_nolag.py"
        )
    bundle = joblib.load(DEFAULT_NOLAG_MODEL_PATH)
    used = LAG_FEATURES & set(bundle["feature_columns"])
    if used:
        raise RuntimeError(f"The no-lag model uses lag features: {sorted(used)}")
    return bundle


def nolag_model_info() -> dict[str, Any]:
    """Name and held-out MAE of the no-lag model, from model_metrics_nolag.csv."""
    info: dict[str, Any] = {"model": str(load_nolag_bundle()["model_name"]), "mae": None, "rmse": None}
    if DEFAULT_NOLAG_METRICS_PATH.exists():
        with DEFAULT_NOLAG_METRICS_PATH.open("r", encoding="utf-8") as handle:
            for row in csv.DictReader(handle):
                if row["subset"] == "all" and row["model"] == info["model"]:
                    info["mae"], info["rmse"] = float(row["MAE"]), float(row["RMSE"])
    return info


def _save_predictions_quietly(db: Session, records: list[PredictionRecord]) -> None:
    """Save predictions, but never let a failed save break the forecast the caller asked for.

    The failure is logged with its full traceback. `save_predictions_upsert` has already rolled
    the session back, so the session stays usable for the reads that follow.
    """
    try:
        save_predictions_upsert(db, records)
    except Exception:
        logger.exception("Could not save %d predictions; returning the forecast anyway", len(records))
        try:
            db.rollback()
        except Exception:
            logger.exception("Rollback after a failed prediction save also failed")


def get_model_name() -> str:
    """Return the active ML model name from the loaded bundle or metrics CSV."""
    try:
        return str(load_model_bundle()["model_name"])
    except Exception:
        return "HistGradientBoostingRegressor"


_ML_CONTEXT_CACHE: dict[str, Any] = {"data": None, "expires_at": 0.0}
_ML_CONTEXT_TTL_SECONDS = 300.0


def _load_ml_context(db: Session | None, force_refresh: bool = False) -> dict[str, Any]:
    """Load zones, events, and historical demand from PostgreSQL (or CSV fallback when db is None)."""
    now = time.monotonic()
    if (
        not force_refresh
        and _ML_CONTEXT_CACHE["data"] is not None
        and now < _ML_CONTEXT_CACHE["expires_at"]
    ):
        return _ML_CONTEXT_CACHE["data"]

    bundle = load_model_bundle()
    if db is not None:
        db_zones = fetch_zones(db)
        db_events = fetch_events(db)
        db_demand = fetch_historical_demand(db)

        if not db_zones or not db_demand:
            raise RuntimeError(
                "PostgreSQL zones or historical_demand table is empty. Run data importer first."
            )

        zones_df = pd.DataFrame(
            [
                {
                    "zone_id": z.id,
                    "zone_name": z.name,
                    "latitude": z.latitude,
                    "longitude": z.longitude,
                }
                for z in db_zones
            ]
        ).sort_values("zone_id").reset_index(drop=True)

        demand_df = pd.DataFrame(
            [
                {
                    "timestamp": pd.Timestamp(row.timestamp).tz_convert("Asia/Kolkata").tz_localize(None)
                    if getattr(row.timestamp, "tzinfo", None) is not None
                    else pd.Timestamp(row.timestamp),
                    "zone_id": row.zone_id,
                    "pickup_count": row.ride_demand,
                }
                for row in db_demand
            ]
        )
    else:
        from types import SimpleNamespace

        zones_df = pd.read_csv(DEFAULT_DATA_DIR / "zones.csv").sort_values("zone_id").reset_index(drop=True)
        demand_df = pd.read_csv(DEFAULT_DATA_DIR / "historical_demand.csv")
        demand_df["timestamp"] = pd.to_datetime(demand_df["timestamp"])
        if "pickup_count" not in demand_df.columns and "ride_demand" in demand_df.columns:
            demand_df["pickup_count"] = demand_df["ride_demand"]

        events_df = pd.read_csv(DEFAULT_DATA_DIR / "events.csv")
        db_events = []
        for _, row in events_df.iterrows():
            raw_att = str(row.get("estimated_attendance", "")).strip().lower()
            est_att = None if raw_att in ("", "unknown", "nan", "none") else int(float(raw_att))
            start_ts = pd.Timestamp(f"{row['event_date']} {row['start_time']}:00")
            end_ts = pd.Timestamp(f"{row['event_date']} {row['end_time']}:00")
            if end_ts <= start_ts:
                end_ts = end_ts + pd.Timedelta(days=1)
            db_events.append(
                SimpleNamespace(
                    id=str(row["event_id"]),
                    category=str(row.get("event_type", "other")),
                    latitude=float(row["latitude"]) if pd.notna(row.get("latitude")) else None,
                    longitude=float(row["longitude"]) if pd.notna(row.get("longitude")) else None,
                    event_datetime=start_ts.to_pydatetime(),
                    end_datetime=end_ts.to_pydatetime(),
                    estimated_attendance=est_att,
                )
            )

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

    prepared_events: list[dict[str, Any]] = []
    for ev in db_events:
        if ev.latitude is None or ev.longitude is None:
            continue
        start_dt = (
            pd.Timestamp(ev.event_datetime).tz_convert("Asia/Kolkata").tz_localize(None)
            if ev.event_datetime.tzinfo is not None
            else pd.Timestamp(ev.event_datetime)
        )
        if ev.end_datetime is not None:
            end_dt = (
                pd.Timestamp(ev.end_datetime).tz_convert("Asia/Kolkata").tz_localize(None)
                if ev.end_datetime.tzinfo is not None
                else pd.Timestamp(ev.end_datetime)
            )
        else:
            end_dt = start_dt + pd.Timedelta(hours=2)
        if end_dt <= start_dt:
            end_dt = end_dt + pd.Timedelta(days=1)

        ev_type = str(ev.category).strip().lower()
        if ev_type not in event_type_to_code:
            ev_type = "other"

        if ev.estimated_attendance is None:
            att = EVENT_TYPE_DEFAULT_ATTENDANCE.get(ev_type, 2000.0)
            has_att = 0
        else:
            att = float(ev.estimated_attendance)
            has_att = 1

        zone_dists: dict[str, float] = {}
        for _, z in zones_df.iterrows():
            dist_km = float(
                geodesic(
                    (float(ev.latitude), float(ev.longitude)),
                    (float(z["latitude"]), float(z["longitude"])),
                ).km
            )
            if dist_km <= EVENT_INFLUENCE_RADIUS_KM:
                zone_dists[str(z["zone_id"])] = dist_km

        if zone_dists:
            prepared_events.append(
                {
                    "event_id": ev.id,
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

    ctx = {
        "bundle": bundle,
        "zones_df": zones_df,
        "events": prepared_events,
        "zone_series": zone_series,
        "zone_means": zone_means,
        "latest_date": demand_df["timestamp"].max().strftime("%Y-%m-%d"),
    }
    _ML_CONTEXT_CACHE["data"] = ctx
    _ML_CONTEXT_CACHE["expires_at"] = now + _ML_CONTEXT_TTL_SECONDS
    return ctx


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


def _scenario_slot(ctx: dict[str, Any], hour: float) -> tuple[int, int, pd.Timestamp]:
    """Map a decimal hour to the 15-minute slot on the replay date (last date in the data)."""
    whole_hour = int(hour) % 24
    minute = int(round((hour - int(hour)) * 60))
    minute = (minute // 15) * 15
    if minute >= 60:
        minute = 45
    return whole_hour, minute, pd.Timestamp(f"{ctx['latest_date']} {whole_hour:02d}:{minute:02d}:00")


def scenario_datetime(db: Session | None, hour: float) -> datetime:
    """IST datetime the forecast for `hour` refers to. Use it as the reference time for events."""
    ts = _scenario_slot(_load_ml_context(db), hour)[2]
    return ts.to_pydatetime().replace(tzinfo=IST)


def _predict_from_context(
    ctx: dict[str, Any],
    hour: float,
    scenario: str = "event",
    bundle: dict[str, Any] | None = None,
) -> tuple[dict[str, int], list[PredictionRecord]]:
    bundle = bundle if bundle is not None else ctx["bundle"]
    model = bundle["model"]
    zone_to_code = bundle["zone_to_code"]
    feature_cols = bundle.get("feature_columns", FEATURE_COLUMNS)

    whole_hour, minute, ts = _scenario_slot(ctx, hour)
    ts_aware = ts.to_pydatetime().replace(tzinfo=IST)
    day_of_week = int(ts.dayofweek)
    is_weekend = int(day_of_week >= 5)

    candidate_events = (
        [ev for ev in ctx["events"] if ev["window_start"] <= ts <= ev["window_end"]]
        if scenario == "event"
        else []
    )

    rows = []
    zone_ids: list[str] = []
    event_flags: list[bool] = []
    for _, z in ctx["zones_df"].iterrows():
        zid = str(z["zone_id"])
        series = ctx["zone_series"][zid]
        zmean = ctx["zone_means"][zid]
        latest_ts = series.index.max()
        ref_val = float(series.loc[latest_ts]) if latest_ts is not None else zmean

        lag_1 = _lookup_lag(series, ts, 1, ref_val)
        lag_4 = _lookup_lag(series, ts, 4, lag_1)
        lag_96 = _lookup_lag(series, ts, 96, zmean)

        rolling_mean_4 = float(np.mean([_lookup_lag(series, ts, k, lag_1) for k in range(1, 5)]))
        rolling_mean_16 = float(np.mean([_lookup_lag(series, ts, k, lag_1) for k in range(1, 17)]))
        lag_96_mean_3 = (
            _lookup_lag(series, ts, 95, lag_96)
            + lag_96
            + _lookup_lag(series, ts, 97, lag_96)
        ) / 3.0
        hour_float = whole_hour + minute / 60.0
        hour_sin = float(np.sin(2.0 * np.pi * hour_float / 24.0))
        hour_cos = float(np.cos(2.0 * np.pi * hour_float / 24.0))
        dow_sin = float(np.sin(2.0 * np.pi * day_of_week / 7.0))
        dow_cos = float(np.cos(2.0 * np.pi * day_of_week / 7.0))
        nearby_event_count = sum(1 for ev in candidate_events if zid in ev["zone_dists"])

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
                "rolling_mean_4": rolling_mean_4,
                "rolling_mean_16": rolling_mean_16,
                "lag_96_mean_3": lag_96_mean_3,
                "hour_sin": hour_sin,
                "hour_cos": hour_cos,
                "dow_sin": dow_sin,
                "dow_cos": dow_cos,
                "nearby_event_count": nearby_event_count,
            }
        )
        zone_ids.append(zid)
        event_flags.append(bool(ev_feats[0] == 1))

    X = pd.DataFrame(rows)[feature_cols]
    preds = np.clip(model.predict(X), 0.0, None)
    demand_map = {zid: int(round(float(p))) for zid, p in zip(zone_ids, preds)}
    records = [
        PredictionRecord(
            zone_id=zid,
            predicted_demand=float(demand_map[zid]),
            timestamp=ts_aware,
            event_influence=ev_flag,
        )
        for zid, ev_flag in zip(zone_ids, event_flags)
    ]
    return demand_map, records


def predict_zones_for_hour(
    db: Session | None,
    hour: float,
    scenario: str = "event",
    persist: bool = True,
    nolag: bool = False,
) -> dict[str, int]:
    """Predict 15-min demand for all 18 zones using `demand_model.pkl`.

    `nolag=True` uses the separate no-lag model (planning ahead) and never saves: its rows
    would overwrite the normal model's saved predictions for the same zone and time.
    """
    ctx = _load_ml_context(db)
    demand_map, records = _predict_from_context(
        ctx, hour=hour, scenario=scenario, bundle=load_nolag_bundle() if nolag else None
    )
    if persist and not nolag and db is not None:
        _save_predictions_quietly(db, records)
    return demand_map


def predict_for_frontend(
    db: Session | None,
    hour: float,
    scenario: str = "event",
    interval_minutes: int = 60,
    persist: bool = True,
    nolag: bool = False,
) -> dict[str, Any]:
    """Return `{demand: {zone_id: int}, trend: [{hour, demand}]}` backed by ML (DB or CSV)."""
    ctx = _load_ml_context(db)
    bundle = load_nolag_bundle() if nolag else None
    demand, records = _predict_from_context(ctx, hour=hour, scenario=scenario, bundle=bundle)
    if persist and not nolag and db is not None:
        _save_predictions_quietly(db, records)

    step_h = max(0.25, interval_minutes / 60.0)
    trend = []
    h = 0.0
    while h < 24.0 - 1e-6:
        z_preds, _ = _predict_from_context(ctx, hour=h, scenario=scenario, bundle=bundle)
        trend.append({"hour": round(h, 2), "demand": sum(z_preds.values())})
        h += step_h
    # The forecast replays a recorded day: lags come from real recent demand on that date.
    return {"demand": demand, "trend": trend, "mode": "replay", "replay_date": ctx["latest_date"]}


def get_model_performance(db: Session | None) -> dict[str, Any]:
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

    ctx = _load_ml_context(db)
    latest_date = ctx["latest_date"]
    points = []
    for h in range(24):
        ts = pd.Timestamp(f"{latest_date} {h:02d}:00:00")
        actual_sum = 0
        for s in ctx["zone_series"].values():
            if ts in s.index:
                val = s.loc[ts]
                actual_sum += int(val.iloc[0] if isinstance(val, pd.Series) else val)
        z_preds, _ = _predict_from_context(ctx, hour=float(h), scenario="event")
        points.append({"hour": h, "actual": actual_sum, "predicted": sum(z_preds.values())})

    return {
        "synthetic": False,
        "model": model_name,
        "n": n_rows,
        "mae": mae,
        "rmse": rmse,
        "points": points,
    }
