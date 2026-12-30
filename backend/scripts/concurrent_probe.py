"""Send the frontend's requests concurrently to a running API and count the failures.

Usage (from backend/):  python scripts/concurrent_probe.py [readonly|normal] [rounds]

readonly  only requests that never write: demo and plan-ahead forecasts do not save predictions.
normal    the requests the normal view sends. With USE_DATABASE_BACKEND=true these SAVE predictions,
          i.e. they write to the database the API is connected to.
"""

from __future__ import annotations

import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

import httpx

BASE = "http://127.0.0.1:8000"
READONLY = [
    "/zones", "/events", "/drivers", "/dashboard", "/responses",
    "/predict?hour=18.5&scenario=normal&interval=60&ahead_minutes=30&demo=true",
    "/predict?hour=18.5&scenario=event&interval=60&ahead_minutes=30&demo=true",
    "/reposition/plan?hour=18.5&scenario=event&ahead_minutes=30&demo=true",
]
NORMAL = [
    "/zones", "/events", "/drivers", "/dashboard", "/responses",
    "/predict?hour=18&scenario=normal&interval=60",
    "/predict?hour=18&scenario=event&interval=60",
    "/reposition/plan?hour=18&scenario=event",
]


def main() -> None:
    mode = sys.argv[1] if len(sys.argv) > 1 else "readonly"
    rounds = int(sys.argv[2]) if len(sys.argv) > 2 else 10
    paths = READONLY if mode == "readonly" else NORMAL
    outcome: Counter[tuple[str, int]] = Counter()
    detail: Counter[str] = Counter()
    with httpx.Client(base_url=BASE, timeout=120) as client, ThreadPoolExecutor(max_workers=len(paths)) as pool:
        for _ in range(rounds):
            for path, r in zip(paths, pool.map(client.get, paths)):
                outcome[(path.split("?")[0] + ("?demo" if "demo" in path else ""), r.status_code)] += 1
                if r.status_code != 200:
                    detail[r.text[:300]] += 1
    for (path, code), n in sorted(outcome.items()):
        print(f"{code} x{n:3} {path}")
    for text, n in detail.items():
        print(f"x{n} {text}")


if __name__ == "__main__":
    main()
