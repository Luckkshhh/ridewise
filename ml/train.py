"""
Member 2 - Demand Prediction Training Pipeline for RideWise (Bengaluru).

Reads Member 1 datasets:
  - data/zones.csv
  - data/events/events.csv
  - data/processed/historical_demand.csv

Builds time-based, lag, and event-proximity features, evaluates a simple
previous-interval baseline (lag_1) alongside HistGradientBoostingRegressor
and RandomForestRegressor using a chronological train/test split, and saves:
  - ml/demand_model.pkl
  - ml/model_metrics.csv
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Dict, List, Tuple

import joblib
import numpy as np
import pandas as pd
from geopy.distance import geodesic
from sklearn.ensemble import (
    HistGradientBoostingRegressor,
    RandomForestRegressor,
    VotingRegressor,
)
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score


BASE_DIR = Path(__file__).resolve().parent.parent
ZONES_PATH = BASE_DIR / "data" / "zones.csv"
EVENTS_PATH = BASE_DIR / "data" / "events" / "events.csv"
DEMAND_PATH = BASE_DIR / "data" / "processed" / "historical_demand.csv"
MODEL_PATH = BASE_DIR / "ml" / "demand_model.pkl"
METRICS_PATH = BASE_DIR / "ml" / "model_metrics.csv"

# Keep consistent with Member 1's spatial spillover radius (4.0 km).
EVENT_INFLUENCE_RADIUS_KM = 4.0
EVENT_WINDOW_BEFORE_MIN = 120.0
EVENT_WINDOW_AFTER_MIN = 120.0

TEST_SPLIT_TIMESTAMP = "2026-12-16 00:00:00"

EVENT_TYPE_CATEGORIES = [
    "none",
    "sports",
    "concert",
    "festival",
    "exhibition",
    "conference",
    "corporate",
    "other",
]
EVENT_TYPE_TO_CODE: Dict[str, int] = {t: i for i, t in enumerate(EVENT_TYPE_CATEGORIES)}

EVENT_TYPE_DEFAULT_ATTENDANCE: Dict[str, float] = {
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


def load_zones_and_encoding(zones_path: Path = ZONES_PATH) -> Tuple[pd.DataFrame, Dict[str, int]]:
    zones_df = pd.read_csv(zones_path)
    zones_df = zones_df.sort_values("zone_id").reset_index(drop=True)
    zone_to_code = {zid: idx for idx, zid in enumerate(zones_df["zone_id"].tolist())}
    return zones_df, zone_to_code


def prepare_events(events_path: Path = EVENTS_PATH, zones_df: pd.DataFrame | None = None) -> List[dict]:
    """Parse events.csv into structured dicts with precomputed zone distances."""
    if zones_df is None:
        zones_df, _ = load_zones_and_encoding()
    events_df = pd.read_csv(events_path)
    prepared: List[dict] = []

    for _, ev in events_df.iterrows():
        start_dt = pd.Timestamp(f"{ev['event_date']} {ev['start_time']}:00")
        end_dt = pd.Timestamp(f"{ev['event_date']} {ev['end_time']}:00")
        if end_dt <= start_dt:
            end_dt = end_dt + pd.Timedelta(days=1)

        ev_type = str(ev["event_type"]).strip().lower()
        if ev_type not in EVENT_TYPE_TO_CODE:
            ev_type = "other"

        raw_att = str(ev["estimated_attendance"]).strip().lower()
        if raw_att in ("", "unknown", "nan", "none"):
            att = EVENT_TYPE_DEFAULT_ATTENDANCE.get(ev_type, 2000.0)
            has_att = 0
        else:
            att = float(raw_att)
            has_att = 1

        zone_dists: Dict[str, float] = {}
        for _, z in zones_df.iterrows():
            dist_km = geodesic((ev["latitude"], ev["longitude"]), (z["latitude"], z["longitude"])).km
            if dist_km <= EVENT_INFLUENCE_RADIUS_KM:
                zone_dists[z["zone_id"]] = float(dist_km)

        if zone_dists:
            prepared.append(
                {
                    "event_id": ev["event_id"],
                    "event_name": ev["event_name"],
                    "event_type": ev_type,
                    "event_type_code": EVENT_TYPE_TO_CODE[ev_type],
                    "start_dt": start_dt,
                    "end_dt": end_dt,
                    "window_start": start_dt - pd.Timedelta(minutes=EVENT_WINDOW_BEFORE_MIN),
                    "window_end": end_dt + pd.Timedelta(minutes=EVENT_WINDOW_AFTER_MIN),
                    "estimated_attendance": att,
                    "has_attendance_estimate": has_att,
                    "data_status": str(ev["data_status"]),
                    "zone_dists": zone_dists,
                }
            )
    return prepared


def compute_event_features_for_pair(
    ts: pd.Timestamp,
    zone_id: str,
    candidate_events: List[dict],
) -> Tuple[int, int, float, float, float, int, float]:
    """
    Find the strongest active nearby event for a given (timestamp, zone_id).

    Returns tuple:
      (event_nearby, event_type_code, minutes_to_event_start,
       minutes_to_event_end, estimated_attendance, has_attendance_estimate,
       event_distance_km)
    """
    best_score = -1.0
    best = None

    for ev in candidate_events:
        dist_km = ev["zone_dists"].get(zone_id)
        if dist_km is None:
            continue
        if ts < ev["window_start"] or ts > ev["window_end"]:
            continue

        # Weight by spatial proximity and log attendance so major nearby events dominate.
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


def build_event_index(events: List[dict]) -> Dict[object, List[dict]]:
    """Index events by calendar date (+/- 1 day) for fast lookup."""
    index: Dict[object, List[dict]] = {}
    for ev in events:
        d_start = ev["window_start"].date()
        d_end = ev["window_end"].date()
        cur = d_start
        while cur <= d_end:
            index.setdefault(cur, []).append(ev)
            cur = (pd.Timestamp(cur) + pd.Timedelta(days=1)).date()
    return index


def build_feature_dataframe(
    demand_df: pd.DataFrame,
    zones_df: pd.DataFrame,
    zone_to_code: Dict[str, int],
    events: List[dict],
) -> pd.DataFrame:
    """Create full ML feature table from raw 15-minute demand and events."""
    df = demand_df.copy()
    df["timestamp"] = pd.to_datetime(df["timestamp"])
    df = df.sort_values(["zone_id", "timestamp"]).reset_index(drop=True)

    # Time-based features
    df["zone_code"] = df["zone_id"].map(zone_to_code)
    df["hour"] = df["timestamp"].dt.hour
    df["minute"] = df["timestamp"].dt.minute
    df["day_of_week"] = df["timestamp"].dt.dayofweek
    df["is_weekend"] = (df["day_of_week"] >= 5).astype(int)

    # Lag & rolling features (per zone, strictly past values -> zero leakage)
    grouped = df.groupby("zone_id")["pickup_count"]
    df["lag_1"] = grouped.shift(1)
    df["lag_4"] = grouped.shift(4)
    df["lag_96"] = grouped.shift(96)
    df["rolling_mean_4"] = grouped.transform(lambda s: s.shift(1).rolling(4, min_periods=1).mean())
    df["rolling_mean_16"] = grouped.transform(lambda s: s.shift(1).rolling(16, min_periods=1).mean())
    df["lag_96_mean_3"] = (
        grouped.shift(95).fillna(df["lag_96"])
        + df["lag_96"]
        + grouped.shift(97).fillna(df["lag_96"])
    ) / 3.0

    # Cyclical time encoding so 23:45 and 00:00 stay adjacent
    hour_float = df["hour"] + df["minute"] / 60.0
    df["hour_sin"] = np.sin(2.0 * np.pi * hour_float / 24.0)
    df["hour_cos"] = np.cos(2.0 * np.pi * hour_float / 24.0)
    df["dow_sin"] = np.sin(2.0 * np.pi * df["day_of_week"] / 7.0)
    df["dow_cos"] = np.cos(2.0 * np.pi * df["day_of_week"] / 7.0)

    # Event features (+ overlapping event count)
    event_index = build_event_index(events)
    ev_rows = []
    ev_counts = []
    for ts, zid in zip(df["timestamp"], df["zone_id"]):
        cands = event_index.get(ts.date(), [])
        ev_rows.append(compute_event_features_for_pair(ts, zid, cands))
        ev_counts.append(
            sum(1 for ev in cands if zid in ev["zone_dists"] and ev["window_start"] <= ts <= ev["window_end"])
        )

    ev_df = pd.DataFrame(
        ev_rows,
        columns=[
            "event_nearby",
            "event_type_code",
            "minutes_to_event_start",
            "minutes_to_event_end",
            "estimated_attendance",
            "has_attendance_estimate",
            "event_distance_km",
        ],
    )
    ev_df["nearby_event_count"] = ev_counts
    df = pd.concat([df, ev_df], axis=1)

    # Drop rows without full lag_96 history (first 24 hours per zone)
    df = df.dropna(subset=["lag_1", "lag_4", "lag_96"]).reset_index(drop=True)
    df["rolling_mean_4"] = df["rolling_mean_4"].fillna(df["lag_1"])
    df["rolling_mean_16"] = df["rolling_mean_16"].fillna(df["lag_1"])
    return df


def evaluate_predictions(y_true: np.ndarray, y_pred: np.ndarray, label: str, subset: str) -> dict:
    mae = float(mean_absolute_error(y_true, y_pred))
    rmse = float(math.sqrt(mean_squared_error(y_true, y_pred)))
    r2 = float(r2_score(y_true, y_pred))
    total_true = float(np.sum(np.abs(y_true)))
    wape_pct = float(100.0 * np.sum(np.abs(y_true - y_pred)) / total_true) if total_true > 0 else 0.0
    return {
        "model": label,
        "subset": subset,
        "rows": int(len(y_true)),
        "MAE": round(mae, 4),
        "RMSE": round(rmse, 4),
        "R2": round(r2, 4),
        "WAPE_pct": round(wape_pct, 2),
    }


def main() -> None:
    print("Loading Member 1 datasets...")
    zones_df, zone_to_code = load_zones_and_encoding(ZONES_PATH)
    events = prepare_events(EVENTS_PATH, zones_df)
    demand_df = pd.read_csv(DEMAND_PATH)

    print("Engineering temporal, lag, and event features...")
    feat_df = build_feature_dataframe(demand_df, zones_df, zone_to_code, events)

    split_dt = pd.Timestamp(TEST_SPLIT_TIMESTAMP)
    train_df = feat_df[feat_df["timestamp"] < split_dt].copy()
    test_df = feat_df[feat_df["timestamp"] >= split_dt].copy()

    print(
        f"Chronological split -> Train: {len(train_df)} rows "
        f"({train_df['timestamp'].min()} to {train_df['timestamp'].max()}) | "
        f"Test: {len(test_df)} rows "
        f"({test_df['timestamp'].min()} to {test_df['timestamp'].max()})"
    )

    X_train = train_df[FEATURE_COLUMNS]
    y_train = train_df["pickup_count"].to_numpy()
    X_test = test_df[FEATURE_COLUMNS]
    y_test = test_df["pickup_count"].to_numpy()
    event_mask = test_df["event_nearby"].to_numpy() == 1

    metrics_rows: List[dict] = []

    # 1. Baseline: predict previous 15-min interval (lag_1)
    baseline_pred = test_df["lag_1"].to_numpy()
    metrics_rows.append(evaluate_predictions(y_test, baseline_pred, "Baseline_lag_1", "all"))
    metrics_rows.append(
        evaluate_predictions(y_test[event_mask], baseline_pred[event_mask], "Baseline_lag_1", "event_nearby")
    )
    metrics_rows.append(
        evaluate_predictions(y_test[~event_mask], baseline_pred[~event_mask], "Baseline_lag_1", "normal")
    )

    # 2. Candidate ML models (tuned + count-appropriate Poisson loss + Voting ensemble)
    candidates = {
        "HistGradientBoostingRegressor": HistGradientBoostingRegressor(
            max_iter=400,
            learning_rate=0.04,
            max_depth=7,
            min_samples_leaf=25,
            l2_regularization=1.5,
            random_state=42,
        ),
        "HistGradientBoostingPoisson": HistGradientBoostingRegressor(
            loss="poisson",
            max_iter=600,
            learning_rate=0.04,
            max_depth=10,
            max_leaf_nodes=31,
            min_samples_leaf=50,
            l2_regularization=1.5,
            random_state=42,
        ),
        "RandomForestRegressor": RandomForestRegressor(
            n_estimators=180,
            max_depth=16,
            min_samples_leaf=3,
            n_jobs=-1,
            random_state=42,
        ),
        "Ensemble_HGB_Poisson_SqErr": VotingRegressor(
            estimators=[
                (
                    "hgb_poisson",
                    HistGradientBoostingRegressor(
                        loss="poisson",
                        max_iter=600,
                        learning_rate=0.04,
                        max_depth=10,
                        max_leaf_nodes=31,
                        min_samples_leaf=50,
                        l2_regularization=1.5,
                        random_state=42,
                    ),
                ),
                (
                    "hgb_sq",
                    HistGradientBoostingRegressor(
                        max_iter=400,
                        learning_rate=0.04,
                        max_depth=7,
                        min_samples_leaf=25,
                        l2_regularization=1.5,
                        random_state=42,
                    ),
                ),
            ]
        ),
    }

    best_name = None
    best_model = None
    best_rmse = float("inf")

    for name, model in candidates.items():
        print(f"Training {name}...")
        model.fit(X_train, y_train)
        preds = np.clip(model.predict(X_test), 0.0, None)

        all_m = evaluate_predictions(y_test, preds, name, "all")
        ev_m = evaluate_predictions(y_test[event_mask], preds[event_mask], name, "event_nearby")
        norm_m = evaluate_predictions(y_test[~event_mask], preds[~event_mask], name, "normal")
        metrics_rows.extend([all_m, ev_m, norm_m])

        print(f"  -> {name} [all]: MAE={all_m['MAE']} | RMSE={all_m['RMSE']} | R2={all_m['R2']}")
        print(f"     [event_nearby]: MAE={ev_m['MAE']} | RMSE={ev_m['RMSE']} | R2={ev_m['R2']}")

        if all_m["RMSE"] < best_rmse:
            best_rmse = all_m["RMSE"]
            best_name = name
            best_model = model

    # Save metrics CSV
    metrics_df = pd.DataFrame(metrics_rows)
    METRICS_PATH.parent.mkdir(parents=True, exist_ok=True)
    metrics_df.to_csv(METRICS_PATH, index=False)
    print(f"\nSaved metrics to {METRICS_PATH}")
    print(metrics_df.to_string(index=False))

    # Save best model bundle
    bundle = {
        "model": best_model,
        "model_name": best_name,
        "feature_columns": FEATURE_COLUMNS,
        "zone_to_code": zone_to_code,
        "event_type_to_code": EVENT_TYPE_TO_CODE,
        "event_influence_radius_km": EVENT_INFLUENCE_RADIUS_KM,
        "event_window_before_min": EVENT_WINDOW_BEFORE_MIN,
        "event_window_after_min": EVENT_WINDOW_AFTER_MIN,
        "train_end": str(train_df["timestamp"].max()),
        "test_start": str(test_df["timestamp"].min()),
    }
    joblib.dump(bundle, MODEL_PATH)
    print(f"\nSaved best model ({best_name}, RMSE={best_rmse}) to {MODEL_PATH}")


if __name__ == "__main__":
    main()
