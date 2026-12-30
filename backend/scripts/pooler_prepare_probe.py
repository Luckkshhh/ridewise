"""Read-only check: do concurrent sessions collide on psycopg prepared statements through the pooler?

Runs the same SELECT many times from several threads, as concurrent API requests do. It never
writes. Prints the masked database URL, never the password.

Usage (from backend/):  python scripts/pooler_prepare_probe.py [prepared|unprepared]
  prepared    psycopg defaults (prepare after 5 uses), as before the fix
  unprepared  prepare_threshold=None, as the app now does
"""

from __future__ import annotations

import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

from sqlalchemy import create_engine, text

from database.config import get_database_settings

THREADS, ROUNDS = 8, 25


def main() -> None:
    mode = sys.argv[1] if len(sys.argv) > 1 else "prepared"
    settings = get_database_settings()
    print("database:", settings.masked_url(), "| mode:", mode)
    args = {} if mode == "prepared" else {"prepare_threshold": None}
    engine = create_engine(settings.sqlalchemy_url, pool_size=THREADS, max_overflow=0, pool_pre_ping=True, connect_args=args)

    def work(_: int) -> Counter[str]:
        seen: Counter[str] = Counter()
        for _ in range(ROUNDS):
            try:
                with engine.connect() as conn:  # a fresh checkout per "request", like a FastAPI session
                    for _ in range(6):  # past psycopg's prepare threshold of 5
                        conn.execute(text("SELECT count(*) FROM predictions WHERE zone_id = :z"), {"z": "Z01"}).scalar()
                seen["ok"] += 1
            except Exception as exc:  # noqa: BLE001 - we are counting error types
                seen[type(getattr(exc, "orig", exc)).__name__] += 1
        return seen

    with ThreadPoolExecutor(THREADS) as pool:
        total = sum(pool.map(work, range(THREADS)), Counter())
    print(dict(total))
    engine.dispose()


if __name__ == "__main__":
    main()
