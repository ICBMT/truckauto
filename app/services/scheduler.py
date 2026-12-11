"""
Background maintenance.

Re-runs the offline risk engine over the database so scores stay honest as records age,
and keeps the number-reassignment decay model current (a record that was `caution`
last month becomes `stale` this month without anyone touching it).

Disable with AUTOMATION_ENABLED=false.
"""
import os
import asyncio
import logging

from app.database import SessionLocal
from app.models import Carrier, CallLog
from app.services import jobs

log = logging.getLogger("truckauto.automation")

RESCORE_INTERVAL_HOURS = float(os.getenv("RESCORE_INTERVAL_HOURS", "6"))


def _recalculate_scores(db) -> int:
    """Blend observed call history into each carrier's answerability score."""
    changed = 0
    for c in db.query(Carrier).all():
        logs = (
            db.query(CallLog)
            .filter(CallLog.carrier_id == c.id)
            .order_by(CallLog.called_at.desc())
            .limit(20)
            .all()
        )
        if len(logs) < 2:
            continue
        answered = sum(1 for x in logs if x.outcome == "answered")
        answered += 0.35 * sum(1 for x in logs if x.outcome == "callback_requested")
        observed = answered / len(logs)
        base = c.answerability_score or 0
        blended = max(0, min(100, round(0.45 * observed * 100 + 0.55 * base)))
        if blended != c.answerability_score:
            c.answerability_score = blended
            changed += 1
    db.commit()
    return changed


async def run_cycle() -> dict:
    db = SessionLocal()
    try:
        result = jobs.score_all(db)
        rescored = _recalculate_scores(db)
        return {"rescored": result["scored"], "history_adjusted": rescored, "tiers": result["tiers"]}
    finally:
        db.close()


async def scheduler_loop():
    if os.getenv("AUTOMATION_ENABLED", "true").lower() not in ("1", "true", "yes"):
        log.info("automation disabled")
        return
    log.info("automation loop started (every %sh)", RESCORE_INTERVAL_HOURS)
    while True:
        try:
            result = await run_cycle()
            log.info("automation cycle: %s", result)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("automation cycle failed")
        await asyncio.sleep(RESCORE_INTERVAL_HOURS * 3600)
