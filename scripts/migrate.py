#!/usr/bin/env python3
"""Apply schema upgrades and report what changed. Safe to run repeatedly."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.database import healthcheck, init_db  # noqa: E402
from app.logging_setup import configure_logging  # noqa: E402


def main() -> int:
    configure_logging()
    ok, detail = healthcheck()
    if not ok:
        print(f"database unreachable: {detail}")
        return 1
    result = init_db()
    if result["columns"]:
        print("added columns:")
        for column in result["columns"]:
            print(f"  + {column}")
    if result["indexes"]:
        print("added indexes:")
        for index in result["indexes"]:
            print(f"  + {index}")
    if not result["columns"] and not result["indexes"]:
        print("schema is already up to date")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
