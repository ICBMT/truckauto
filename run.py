#!/usr/bin/env python3
"""TruckAuto launcher.

    python run.py                 # single process (default)
    python run.py --workers 4     # multi-process for production
"""
from __future__ import annotations

import argparse
import sys

import uvicorn

from app.config import settings


def main() -> int:
    parser = argparse.ArgumentParser(description="Run the TruckAuto server")
    parser.add_argument("--host", default=settings.host)
    parser.add_argument("--port", type=int, default=settings.port)
    parser.add_argument("--workers", type=int, default=settings.workers)
    parser.add_argument("--reload", action="store_true", help="auto-reload (development)")
    parser.add_argument("--no-access-log", action="store_true")
    args = parser.parse_args()

    workers = args.workers
    if settings.is_sqlite and workers > 1:
        print(
            "warning: SQLite struggles with multiple worker processes; "
            "use PostgreSQL for --workers > 1, or keep workers=1.",
            file=sys.stderr,
        )

    uvicorn.run(
        "app.main:app",
        host=args.host,
        port=args.port,
        workers=workers if not args.reload else 1,
        reload=args.reload,
        access_log=not args.no_access_log,
        proxy_headers=True,
        forwarded_allow_ips="*",
        log_config=None,  # our own logging is already configured
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
