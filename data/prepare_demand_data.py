"""
Member 1 - Historical Demand Simulation Generator for RideWise (Bengaluru).

Because no open Bengaluru ride-hailing dataset currently provides continuous
15-minute zone-level pickup counts paired with local events across all 18 zones,
this script generates a transparent, non-deterministic simulated baseline
dataset at:
    data/processed/historical_demand.csv

All rows are explicitly labeled `data_status = simulated`.
"""

from __future__ import annotations

import math
from pathlib import Path
import numpy as np
import pandas as pd
from geopy.distance import geodesic


BASE_DIR = Path(__file__).resolve().parent.parent
ZONES_PATH = BASE_DIR / "data" / "zones.csv"
EVENTS_PATH = BASE_DIR / "data" / "events" / "events.csv"
OUTPUT_PATH = BASE_DIR / "data" / "processed" / "historical_demand.csv"

START_DATE = "2026-11-23 00:00:00"
END_DATE = "2026-12-20 23:45:00"
EVENT_INFLUENCE_RADIUS_KM = 4.0
RANDOM_SEED = 42

# Zone archetypes control weekday/weekend & intraday baseline shapes.
ZONE_PROFILES = {
    "Z01": {"archetype": "cbd_nightlife", "base_scale": 1.15},   # MG Road
    "Z02": {"archetype": "cbd_nightlife", "base_scale": 1.25},   # Koramangala
    "Z03": {"archetype": "cbd_nightlife", "base_scale": 1.15},   # Indiranagar
    "Z04": {"archetype": "it_corridor", "base_scale": 1.20},     # Whitefield
    "Z05": {"archetype": "it_corridor", "base_scale": 0.95},     # Electronic City
    "Z06": {"archetype": "it_corridor", "base_scale": 1.05},     # Marathahalli
    "Z07": {"archetype": "residential_tech", "base_scale": 0.95},# HSR Layout
    "Z08": {"archetype": "residential_mix", "base_scale": 0.90}, # Jayanagar
    "Z09": {"archetype": "transit_suburb", "base_scale": 0.85},  # Hebbal
    "Z10": {"archetype": "residential_mix", "base_scale": 0.65}, # Yelahanka
    "Z11": {"archetype": "transit_hub", "base_scale": 1.20},     # Majestic
    "Z12": {"archetype": "residential_mix", "base_scale": 0.80}, # Rajajinagar
    "Z13": {"archetype": "residential_mix", "base_scale": 0.75}, # Banashankari
    "Z14": {"archetype": "it_corridor", "base_scale": 1.05},     # Bellandur
    "Z15": {"archetype": "venue_park", "base_scale": 0.45},      # Palace Grounds
    "Z16": {"archetype": "venue_cbd", "base_scale": 0.75},       # Chinnaswamy Stadium
    "Z17": {"archetype": "it_corridor", "base_scale": 0.95},     # Manyata Tech Park
    "Z18": {"archetype": "venue_outer", "base_scale": 0.35},     # BIEC
}

# Fallback typical turnout scale when real event attendance is "unknown".
EVENT_TYPE_DEFAULT_ATTENDANCE = {
    "sports": 25000,
    "concert": 8000,
    "festival": 7000,
    "exhibition": 6000,
    "conference": 4000,
    "corporate": 2500,
    "other": 2000,
}

# Relative ride-hailing demand multiplier by event category.
EVENT_TYPE_SURGE_FACTOR = {
    "sports": 1.15,
    "concert": 1.25,
    "festival": 1.10,
    "conference": 0.95,
    "exhibition": 0.85,
    "corporate": 0.80,
    "other": 0.75,
}


def gaussian(x: float, mu: float, sigma: float) -> float:
    return math.exp(-0.5 * ((x - mu) / sigma) ** 2)


def intraday_rate(hour_float: float, archetype: str, is_weekend: bool, day_of_week: int) -> float:
    """Return expected 15-minute baseline pickup rate (lambda) before noise."""
    night_owl = 4.0 * (gaussian(hour_float, 1.0, 1.2) + gaussian(hour_float, 23.2, 1.2))

    if archetype == "it_corridor":
        if not is_weekend:
            morning = 24.0 * gaussian(hour_float, 9.25, 1.35)
            midday = 7.0 * gaussian(hour_float, 13.5, 2.5)
            evening = 28.0 * gaussian(hour_float, 18.75, 1.6)
            base = 3.0 + morning + midday + evening
        else:
            base = 2.5 + 8.0 * gaussian(hour_float, 13.0, 3.0) + 10.0 * gaussian(hour_float, 19.0, 2.5)
    elif archetype == "cbd_nightlife":
        fri_sat_boost = 1.28 if day_of_week in (4, 5) else (1.15 if day_of_week == 6 else 1.0)
        morning = (15.0 if not is_weekend else 7.0) * gaussian(hour_float, 9.75, 1.5)
        afternoon = 13.0 * gaussian(hour_float, 14.0, 2.5)
        evening = 25.0 * fri_sat_boost * gaussian(hour_float, 20.0, 2.2)
        base = 4.0 + morning + afternoon + evening + (night_owl * fri_sat_boost * 0.7)
    elif archetype == "residential_tech":
        if not is_weekend:
            base = 3.0 + 21.0 * gaussian(hour_float, 9.0, 1.4) + 10.0 * gaussian(hour_float, 14.0, 2.5) + 20.0 * gaussian(hour_float, 19.25, 1.8)
        else:
            base = 3.0 + 11.0 * gaussian(hour_float, 11.5, 2.2) + 16.0 * gaussian(hour_float, 19.5, 2.3)
    elif archetype == "residential_mix":
        wd = 1.0 if not is_weekend else 0.85
        base = 2.5 + (16.0 * wd) * gaussian(hour_float, 9.25, 1.5) + 10.0 * gaussian(hour_float, 13.0, 2.5) + 17.0 * gaussian(hour_float, 18.75, 2.0)
    elif archetype == "transit_hub":
        # Majestic: early morning arrivals & evening departures stay high all week.
        early = 15.0 * gaussian(hour_float, 6.75, 1.5)
        morning = 20.0 * gaussian(hour_float, 9.75, 1.8)
        evening = 24.0 * gaussian(hour_float, 18.5, 2.2)
        base = 5.5 + early + morning + evening
    elif archetype == "transit_suburb":
        wd = 1.0 if not is_weekend else 0.82
        base = 3.0 + 15.0 * wd * gaussian(hour_float, 9.0, 1.5) + 16.0 * gaussian(hour_float, 18.5, 2.0)
    elif archetype == "venue_cbd":
        # Chinnaswamy area sits adjacent to Cubbon Park & MG Road.
        base = 3.0 + (12.0 if not is_weekend else 9.0) * gaussian(hour_float, 10.0, 1.8) + 15.0 * gaussian(hour_float, 18.75, 2.1)
    elif archetype == "venue_park":
        base = 1.8 + 6.5 * gaussian(hour_float, 10.0, 2.2) + 8.5 * gaussian(hour_float, 18.5, 2.2)
    else:  # venue_outer (BIEC)
        base = 1.2 + 5.0 * gaussian(hour_float, 10.0, 2.2) + 5.5 * gaussian(hour_float, 17.75, 2.0)

    return max(1.0, base)


def load_events_with_zone_distances(zones_df: pd.DataFrame) -> list[dict]:
    events_df = pd.read_csv(EVENTS_PATH)
    rng = np.random.default_rng(RANDOM_SEED + 101)
    prepared = []

    for _, ev in events_df.iterrows():
        start_dt = pd.Timestamp(f"{ev['event_date']} {ev['start_time']}:00")
        end_dt = pd.Timestamp(f"{ev['event_date']} {ev['end_time']}:00")
        if end_dt <= start_dt:
            end_dt = end_dt + pd.Timedelta(days=1)

        raw_att = str(ev["estimated_attendance"]).strip().lower()
        if raw_att in ("", "unknown", "nan", "none"):
            att = EVENT_TYPE_DEFAULT_ATTENDANCE.get(ev["event_type"], 3000)
        else:
            att = float(raw_att)

        # Realistic event-to-event turnout variation (not deterministic).
        turnout_jitter = float(rng.uniform(0.82, 1.22))
        surge_factor = EVENT_TYPE_SURGE_FACTOR.get(ev["event_type"], 0.85)
        peak_surge = (3.5 + 6.8 * math.log1p(att / 1000.0)) * surge_factor * turnout_jitter

        zone_weights = {}
        for _, z in zones_df.iterrows():
            dist_km = geodesic((ev["latitude"], ev["longitude"]), (z["latitude"], z["longitude"])).km
            if dist_km <= EVENT_INFLUENCE_RADIUS_KM:
                zone_weights[z["zone_id"]] = math.exp(-dist_km / 1.8)

        if zone_weights:
            prepared.append(
                {
                    "event_id": ev["event_id"],
                    "start_dt": start_dt,
                    "end_dt": end_dt,
                    "peak_surge": peak_surge,
                    "zone_weights": zone_weights,
                }
            )
    return prepared


def event_temporal_multiplier(ts: pd.Timestamp, start_dt: pd.Timestamp, end_dt: pd.Timestamp) -> float:
    """
    Compute smooth pre-event arrival and post-event dispersal surge multiplier.
    - Arrival surge builds up from ~90 min before start_time and peaks ~30 min before start.
    - During mid-event, extra demand stays modest (~0.25 of peak).
    - Post-event dispersal peaks ~15-30 min after end_time (usually strongest pickup surge).
    """
    mins_to_start = (start_dt - ts).total_seconds() / 60.0
    mins_from_end = (ts - end_dt).total_seconds() / 60.0

    # Quick bound check (outside [-120 min before start, +120 min after end])
    if mins_to_start > 120.0 or mins_from_end > 120.0:
        return 0.0

    pre_surge = 0.65 * gaussian(mins_to_start, 35.0, 30.0)
    post_surge = 1.00 * gaussian(mins_from_end, 20.0, 28.0)

    during = 0.0
    if ts >= start_dt and ts <= end_dt:
        during = 0.25

    return max(pre_surge, post_surge, during)


def generate_historical_demand() -> pd.DataFrame:
    zones_df = pd.read_csv(ZONES_PATH)
    events = load_events_with_zone_distances(zones_df)
    timestamps = pd.date_range(start=START_DATE, end=END_DATE, freq="15min")

    rng = np.random.default_rng(RANDOM_SEED)
    records = []

    # Daily citywide weather/macro demand factor (e.g., rain or busy Friday).
    unique_days = sorted({ts.date() for ts in timestamps})
    day_factor_map = {d: float(rng.normal(1.0, 0.08)) for d in unique_days}

    # Pre-index events by date +/- 1 day for fast lookup.
    events_by_date: dict = {}
    for ev in events:
        for offset in (-1, 0, 1):
            d = (ev["start_dt"] + pd.Timedelta(days=offset)).date()
            events_by_date.setdefault(d, []).append(ev)

    for _, z in zones_df.iterrows():
        zid = z["zone_id"]
        prof = ZONE_PROFILES[zid]
        archetype = prof["archetype"]
        base_scale = prof["base_scale"]

        # Zone-specific AR(1) autocorrelated disturbance so lag_1 carries signal.
        ar_state = 0.0

        for ts in timestamps:
            hour_float = ts.hour + ts.minute / 60.0
            dow = ts.dayofweek
            is_weekend = dow >= 5

            base_rate = intraday_rate(hour_float, archetype, is_weekend, dow) * base_scale
            day_mult = max(0.75, min(1.30, day_factor_map[ts.date()]))

            # Update AR(1) stochastic fluctuation (mean 0, std ~0.12)
            ar_state = 0.55 * ar_state + float(rng.normal(0.0, 0.09))
            ar_mult = max(0.70, min(1.40, 1.0 + ar_state))

            event_add = 0.0
            for ev in events_by_date.get(ts.date(), []):
                spatial_w = ev["zone_weights"].get(zid, 0.0)
                if spatial_w > 0.0:
                    temp_w = event_temporal_multiplier(ts, ev["start_dt"], ev["end_dt"])
                    if temp_w > 0.0:
                        event_add += ev["peak_surge"] * spatial_w * temp_w

            expected_lambda = max(0.5, base_rate * day_mult * ar_mult + event_add)
            pickup_count = int(rng.poisson(expected_lambda))

            records.append(
                {
                    "timestamp": ts.strftime("%Y-%m-%d %H:%M:%S"),
                    "zone_id": zid,
                    "pickup_count": pickup_count,
                    "data_status": "simulated",
                }
            )

    df = pd.DataFrame(records)
    df.sort_values(["timestamp", "zone_id"], inplace=True)
    df.reset_index(drop=True, inplace=True)
    return df


def main() -> None:
    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    df = generate_historical_demand()
    df.to_csv(OUTPUT_PATH, index=False)
    print(f"Saved {len(df)} rows to {OUTPUT_PATH}")
    print("Date range:", df["timestamp"].min(), "->", df["timestamp"].max())
    print("Unique zones:", df["zone_id"].nunique())
    print("Pickup summary:\n", df["pickup_count"].describe())


if __name__ == "__main__":
    main()
