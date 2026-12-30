"""
Member 2 - Reusable Demand Prediction Module for RideWise (Bengaluru).

Exposes `predict_demand()` for Member 4's FastAPI backend (`GET /predict`)
and conforms to the shared JSON data contract:
{
  "interval": "2026-12-20T17:45:00+05:30",
  "model_name": "...",
  "data_status": "simulated",
  "predictions": [
    {
      "zone_id": "Z16",
      "predicted_demand": 85,
      "event_influence": true
    }
  ]
}
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Dict, List, Optional

import joblib
import numpy as np
import pandas as pd

try:
    from ml.train import (
        DEMAND_PATH,
        EVENTS_PATH,
        FEATURE_COLUMNS,
        MODEL_PATH,
        ZONES_PATH,
        compute_event_features_for_pair,
        prepare_events,
    )
except ImportError:
    from train import (
        DEMAND_PATH,
        EVENTS_PATH,
        FEATURE_COLUMNS,
        MODEL_PATH,
        ZONES_PATH,
        compute_event_features_for_pair,
        prepare_events,
    )


_CACHE: Dict[str, object] = {}


def _load_artifacts(
    model_path: Path = MODEL_PATH,
    zones_path: Path = ZONES_PATH,
    events_path: Path = EVENTS_PATH,
    demand_path: Path = DEMAND_PATH,
) -> dict:
    """Load and cache model bundle, zones, events, and demand history."""
    cache_key = f"{model_path}|{zones_path}|{events_path}|{demand_path}"
    if cache_key in _CACHE:
        return _CACHE[cache_key]

    if not model_path.exists():
        raise FileNotFoundError(
            f"Trained model not found at {model_path}. Run `python ml/train.py` first."
        )

    bundle = joblib.load(model_path)
    zones_df = pd.read_csv(zones_path).sort_values("zone_id").reset_index(drop=True)
    events = prepare_events(events_path, zones_df)
    demand_df = pd.read_csv(demand_path)
    demand_df["timestamp"] = pd.to_datetime(demand_df["timestamp"])

    data = {
        "bundle": bundle,
        "zones_df": zones_df,
        "events": events,
        "demand_df": demand_df,
    }
    _CACHE[cache_key] = data
    return data


def _parse_target_timestamp(target_interval: Optional[str], demand_df: pd.DataFrame) -> pd.Timestamp:
    """Parse target interval string (Asia/Kolkata naive) or default to next 15-min slot."""
    if not target_interval:
        return demand_df["timestamp"].max() + pd.Timedelta(minutes=15)

    ts = pd.Timestamp(target_interval)
    if ts.tzinfo is not None:
        ts = ts.tz_convert("Asia/Kolkata").tz_localize(None)
    return ts


def _lookup_lag(
    zone_series: pd.Series,
    target_ts: pd.Timestamp,
    lag_steps: int,
    fallback_value: float,
) -> float:
    lag_ts = target_ts - pd.Timedelta(minutes=15 * lag_steps)
    if lag_ts in zone_series.index:
        return float(zone_series.loc[lag_ts])
    return float(fallback_value)


def get_available_intervals(demand_path: Path = DEMAND_PATH, limit: int = 96) -> List[str]:
    """Return recent 15-minute intervals formatted as ISO-8601 +05:30 strings."""
    df = pd.read_csv(demand_path, usecols=["timestamp"])
    unique_ts = sorted(df["timestamp"].unique())[-limit:]
    return [pd.Timestamp(t).strftime("%Y-%m-%dT%H:%M:%S+05:30") for t in unique_ts]


def predict_demand(
    target_interval: Optional[str] = None,
    model_path: Path = MODEL_PATH,
    zones_path: Path = ZONES_PATH,
    events_path: Path = EVENTS_PATH,
    demand_path: Path = DEMAND_PATH,
) -> dict:
    """
    Predict 15-minute ride demand for all 18 Bengaluru zones.

    Args:
        target_interval: Optional timestamp string (e.g. "2026-12-20T18:30:00+05:30"
                         or "2026-12-20 18:30:00"). Defaults to the next 15-minute
                         interval after the latest row in historical_demand.csv.

    Returns:
        Dictionary matching the agreed RideWise JSON contract.
    """
    artifacts = _load_artifacts(model_path, zones_path, events_path, demand_path)
    bundle = artifacts["bundle"]
    zones_df = artifacts["zones_df"]
    events = artifacts["events"]
    demand_df = artifacts["demand_df"]

    model = bundle["model"]
    zone_to_code = bundle["zone_to_code"]
    feature_cols = bundle.get("feature_columns", FEATURE_COLUMNS)

    ts = _parse_target_timestamp(target_interval, demand_df)
    hour = int(ts.hour)
    minute = int(ts.minute)
    day_of_week = int(ts.dayofweek)
    is_weekend = int(day_of_week >= 5)

    # Filter candidate events overlapping target timestamp window.
    candidate_events = [ev for ev in events if ev["window_start"] <= ts <= ev["window_end"]]

    feature_rows = []
    meta_rows = []

    for _, z in zones_df.iterrows():
        zid = z["zone_id"]
        z_df = demand_df[demand_df["zone_id"] == zid].set_index("timestamp")["pickup_count"]
        zone_mean = float(z_df.mean()) if len(z_df) > 0 else 5.0

        # If predicting past the end of historical data, fall back to most recent available value.
        latest_ts = z_df.index.max()
        ref_val = float(z_df.loc[latest_ts]) if latest_ts is not None else zone_mean

        lag_1 = _lookup_lag(z_df, ts, 1, ref_val)
        lag_4 = _lookup_lag(z_df, ts, 4, lag_1)
        lag_96 = _lookup_lag(z_df, ts, 96, zone_mean)

        rolling_4_vals = [_lookup_lag(z_df, ts, k, lag_1) for k in range(1, 5)]
        rolling_16_vals = [_lookup_lag(z_df, ts, k, lag_1) for k in range(1, 17)]
        rolling_mean_4 = float(np.mean(rolling_4_vals))
        rolling_mean_16 = float(np.mean(rolling_16_vals))
        lag_96_mean_3 = (
            _lookup_lag(z_df, ts, 95, lag_96)
            + lag_96
            + _lookup_lag(z_df, ts, 97, lag_96)
        ) / 3.0

        hour_float = hour + minute / 60.0
        hour_sin = float(np.sin(2.0 * np.pi * hour_float / 24.0))
        hour_cos = float(np.cos(2.0 * np.pi * hour_float / 24.0))
        dow_sin = float(np.sin(2.0 * np.pi * day_of_week / 7.0))
        dow_cos = float(np.cos(2.0 * np.pi * day_of_week / 7.0))
        nearby_event_count = sum(1 for ev in candidate_events if zid in ev["zone_dists"])

        (
            event_nearby,
            event_type_code,
            mins_to_start,
            mins_to_end,
            est_att,
            has_att,
            ev_dist_km,
        ) = compute_event_features_for_pair(ts, zid, candidate_events)

        feature_rows.append(
            {
                "zone_code": zone_to_code[zid],
                "hour": hour,
                "minute": minute,
                "day_of_week": day_of_week,
                "is_weekend": is_weekend,
                "lag_1": lag_1,
                "lag_4": lag_4,
                "lag_96": lag_96,
                "event_nearby": event_nearby,
                "event_type_code": event_type_code,
                "minutes_to_event_start": mins_to_start,
                "minutes_to_event_end": mins_to_end,
                "estimated_attendance": est_att,
                "has_attendance_estimate": has_att,
                "event_distance_km": ev_dist_km,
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
        meta_rows.append(
            {
                "zone_id": zid,
                "zone_name": z["zone_name"],
                "event_influence": bool(event_nearby == 1),
            }
        )

    X = pd.DataFrame(feature_rows)[feature_cols]
    raw_preds = np.clip(model.predict(X), 0.0, None)

    predictions = []
    for meta, pred in zip(meta_rows, raw_preds):
        predictions.append(
            {
                "zone_id": meta["zone_id"],
                "predicted_demand": int(round(float(pred))),
                "event_influence": meta["event_influence"],
            }
        )

    return {
        "interval": ts.strftime("%Y-%m-%dT%H:%M:%S+05:30"),
        "model_name": bundle["model_name"],
        "data_status": "simulated",
        "predictions": predictions,
    }


if __name__ == "__main__":
    result = predict_demand("2026-12-20T22:15:00+05:30")
    print(json.dumps(result, indent=2))
