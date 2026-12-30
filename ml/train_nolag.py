"""Train the separate NO-LAG demand model used for planning ahead.

Why: when a plan is made at time t for demand that starts 15 or 30 minutes later, the demand
of the last 15 to 60 minutes before that window is not known yet. The normal model reads
lag_1, lag_4, rolling means and so on, so using it would leak data from after the planning
time. This model drops every lag and rolling feature. What is left is the clock (hour, day of
week), the zone and the event schedule (known in advance).

Same data, same chronological split and the same hyper-parameters as the shipped
HistGradientBoostingPoisson model. Nothing is tuned and no model is selected on the test set.
The normal model files are not touched.

Run from the repository root:  python ml/train_nolag.py
Writes ml/demand_model_nolag.pkl and ml/model_metrics_nolag.csv.
"""

from __future__ import annotations

import sys
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor

sys.path.insert(0, str(Path(__file__).resolve().parent))
import train as T  # noqa: E402

LAG_FEATURES = ["lag_1", "lag_4", "lag_96", "rolling_mean_4", "rolling_mean_16", "lag_96_mean_3"]
NOLAG_COLUMNS = [c for c in T.FEATURE_COLUMNS if c not in LAG_FEATURES]
MODEL_PATH = T.MODEL_PATH.with_name("demand_model_nolag.pkl")
METRICS_PATH = T.METRICS_PATH.with_name("model_metrics_nolag.csv")
NAME = "HistGradientBoostingPoisson (no lag features)"


def main() -> None:
    zones_df, zone_to_code = T.load_zones_and_encoding(T.ZONES_PATH)
    events = T.prepare_events(T.EVENTS_PATH, zones_df)
    feat_df = T.build_feature_dataframe(pd.read_csv(T.DEMAND_PATH), zones_df, zone_to_code, events)

    split = pd.Timestamp(T.TEST_SPLIT_TIMESTAMP)
    train_df, test_df = feat_df[feat_df["timestamp"] < split], feat_df[feat_df["timestamp"] >= split]
    y_train, y_test = train_df["pickup_count"].to_numpy(), test_df["pickup_count"].to_numpy()
    event_mask = test_df["event_nearby"].to_numpy() == 1

    model = HistGradientBoostingRegressor(
        loss="poisson", max_iter=600, learning_rate=0.04, max_depth=10, max_leaf_nodes=31,
        min_samples_leaf=50, l2_regularization=1.5, random_state=42,
    )
    model.fit(train_df[NOLAG_COLUMNS], y_train)
    pred = np.clip(model.predict(test_df[NOLAG_COLUMNS]), 0.0, None)

    rows = [
        T.evaluate_predictions(y_test, pred, NAME, "all"),
        T.evaluate_predictions(y_test[event_mask], pred[event_mask], NAME, "event_nearby"),
        T.evaluate_predictions(y_test[~event_mask], pred[~event_mask], NAME, "normal"),
    ]
    # For comparison on the same rows: the "same time yesterday" baseline (lag_96 is a day old, so it is a fair no-recent-data baseline).
    rows.append(T.evaluate_predictions(y_test, test_df["lag_96"].to_numpy(), "Baseline_lag_96 (reference)", "all"))
    out = pd.DataFrame(rows)
    out.to_csv(METRICS_PATH, index=False)
    print(out.to_string(index=False))

    joblib.dump({
        "model": model, "model_name": NAME, "feature_columns": NOLAG_COLUMNS, "zone_to_code": zone_to_code,
        "event_type_to_code": T.EVENT_TYPE_TO_CODE, "event_influence_radius_km": T.EVENT_INFLUENCE_RADIUS_KM,
        "event_window_before_min": T.EVENT_WINDOW_BEFORE_MIN, "event_window_after_min": T.EVENT_WINDOW_AFTER_MIN,
        "train_end": str(train_df["timestamp"].max()), "test_start": str(test_df["timestamp"].min()),
    }, MODEL_PATH)
    print(f"saved {MODEL_PATH} with {len(NOLAG_COLUMNS)} features: {NOLAG_COLUMNS}")


if __name__ == "__main__":
    main()
