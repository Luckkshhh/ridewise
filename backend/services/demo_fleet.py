"""Seeded demo fleet for the "Demo scenario".

The fleet exists only in memory for one request. It is never written to PostgreSQL / Supabase,
and the predictions made for it are not saved either (see `main._build_plan`).

Assumptions (all simulated):
- Size: as many Available drivers as the forecast says all zones need in total ("about enough").
- Placement: each zone gets a random weight 0.05 + u^2 (u uniform in [0, 1)), so some zones hold
  many drivers and others few. Each driver is then placed by those weights.
- Willingness: each driver is willing to reposition with probability 0.70, the same share as
  `scripts/generate_drivers.py`.
- The seed is fixed (42). It was never changed to improve a result.
"""

from __future__ import annotations

import random
from collections.abc import Sequence

from models.schemas import DriverRecord

DEMO_SEED = 42
DEMO_PREFIX = "DEMO-"
P_WILLING = 0.70


def make_demo_fleet(zone_ids: Sequence[str], size: int, seed: int = DEMO_SEED) -> list[DriverRecord]:
    rng = random.Random(seed)
    zones = sorted(zone_ids)
    weights = [0.05 + rng.random() ** 2 for _ in zones]
    fleet = []
    for i in range(size):
        zone = rng.choices(zones, weights)[0]
        fleet.append(
            DriverRecord(
                driver_id=f"{DEMO_PREFIX}{i + 1:03d}",
                current_zone=zone,
                status="Available",
                willing_to_reposition=rng.random() < P_WILLING,
            )
        )
    return fleet
