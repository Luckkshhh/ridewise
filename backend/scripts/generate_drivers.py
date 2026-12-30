"""Regenerate backend/data/drivers.csv so every zone has drivers (seeded, reproducible).

Assumptions (all simulated, none measured):
- Fleet: 250 drivers, ids KA-D001..KA-D250. Same size and ids as the old file, so existing
  driver accounts and any ids created later (KA-D251 and up) are not touched.
- Zone mix: zones are shuffled with the seed, then 6 are "surplus" (drivers pile up at 2.0x
  their share of demand), 6 "balanced" (1.0x) and 6 "shortage" (0.4x). A zone's share is its
  mean 15-minute demand in historical_demand.csv times that factor.
- Status per driver: 65% Available, 20% Busy, 10% Offline, 5% Repositioning (close to the old file).
- Willingness: each driver is willing to reposition with probability 0.70 (old file: 68%).

Run from backend/:  python scripts/generate_drivers.py
The old 10-zone file is kept as data/drivers_legacy_10zones.csv.
"""

from __future__ import annotations

import csv
import random
import shutil
from pathlib import Path

DATA = Path(__file__).resolve().parent.parent / "data"
SEED = 42
FLEET = 250
ROLE_COUNTS = (("surplus", 2.0, 6), ("balanced", 1.0, 6), ("shortage", 0.4, 6))
STATUSES = ["Available", "Busy", "Offline", "Repositioning"]
STATUS_WEIGHTS = [0.65, 0.20, 0.10, 0.05]
P_WILLING = 0.70


def main() -> None:
    rng = random.Random(SEED)
    zone_ids = [row["zone_id"] for row in csv.DictReader((DATA / "zones.csv").open(encoding="utf-8"))]

    totals: dict[str, float] = {z: 0.0 for z in zone_ids}
    counts: dict[str, int] = {z: 0 for z in zone_ids}
    for row in csv.DictReader((DATA / "historical_demand.csv").open(encoding="utf-8")):
        totals[row["zone_id"]] += float(row["pickup_count"])
        counts[row["zone_id"]] += 1
    mean_demand = {z: totals[z] / counts[z] for z in zone_ids}

    shuffled = zone_ids[:]
    rng.shuffle(shuffled)
    factor: dict[str, float] = {}
    role: dict[str, str] = {}
    start = 0
    for name, mult, n in ROLE_COUNTS:
        for z in shuffled[start : start + n]:
            factor[z], role[z] = mult, name
        start += n

    weight = {z: mean_demand[z] * factor[z] for z in zone_ids}
    scale = FLEET / sum(weight.values())
    size = {z: int(weight[z] * scale) for z in zone_ids}
    by_remainder = sorted(zone_ids, key=lambda z: (-(weight[z] * scale - size[z]), z))
    for z in by_remainder[: FLEET - sum(size.values())]:
        size[z] += 1

    legacy = DATA / "drivers_legacy_10zones.csv"
    if not legacy.exists():
        shutil.copyfile(DATA / "drivers.csv", legacy)

    rows = []
    n = 0
    for z in zone_ids:
        for _ in range(size[z]):
            n += 1
            rows.append(
                {
                    "driver_id": f"KA-D{n:03d}",
                    "current_zone": z,
                    "status": rng.choices(STATUSES, STATUS_WEIGHTS)[0],
                    "willing_to_reposition": "true" if rng.random() < P_WILLING else "false",
                }
            )
    with (DATA / "drivers.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)

    print(f"wrote {len(rows)} drivers (seed {SEED})")
    for z in zone_ids:
        mine = [r for r in rows if r["current_zone"] == z]
        avail = sum(r["status"] == "Available" for r in mine)
        print(f"{z} {role[z]:8} mean demand {mean_demand[z]:5.1f}  drivers {len(mine):3}  available {avail:3}")


if __name__ == "__main__":
    main()
