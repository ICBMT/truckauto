"""
Background automation.

Runs a lightweight maintenance loop while the server is up:

  * re-verifies phone numbers that haven't been checked in N days
  * flags numbers that keep failing / are never answered
  * keeps the answerability scores honest as real call data accumulates

There is no magic step that "fetches live active truckers" — carriers enter the
system through your own CSV imports, the API, or manual entry. This module keeps
that data fresh automatically once it's there.

Disable with AUTOMATION_ENABLED=false.
"""
import os
import asyncio
import logging
from datetime import datetime, timedelta

from app.database import SessionLocal
from app.models import Carrier, CallLog
from app.services.phone_verification import verify_phone, apply_verification

log = logging.getLogger("truckauto.automation")

VERIFY_INTERVAL_HOURS = int(os.getenv("VERIFY_INTERVAL_HOURS", "24"))
STALE_AFTER_DAYS = int(os.getenv("STALE_VERIFY_DAYS", "30"))


def _recalculate_scores(db) -> int:
    """Blend real call history into each carrier's answerability score.

    Real outcomes are ground truth and outrank any heuristic. We take the last 20
    calls per carrier and blend the observed answer rate with the static score.
    """
    changed = 0
    carriers = db.query(Carrier).all()
    for c in carriers:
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
        observed = answered / len(logs)  # 0..1
        base = c.answerability_score or 0
        blended = round(0.45 * observed * 100 + 0.55 * base)
        blended = max(0, min(100, blended))
        if blended != c.answerability_score:
            c.answerability_score = blended
            changed += 1
        # A number that is never answered is effectively a bad number
        if len(logs) >= 5 and observed == 0 and c.phone_status == "verified":
            c.phone_status = "voicemail_risk"
    db.commit()
    return changed


async def run_cycle() -> dict:
    db = SessionLocal()
    try:
        cutoff = datetime.utcnow() - timedelta(days=STALE_AFTER_DAYS)
        stale = (
            db.query(Carrier)
            .filter(Carrier.phone != "", Carrier.phone.isnot(None))
            .filter((Carrier.last_verified_at.is_(None)) | (Carrier.last_verified_at < cutoff))
            .limit(25)
            .all()
        )
        reverified = 0
        for c in stale:
            v = await verify_phone(c.phone)
            apply_verification(c, v)
            db.commit()
            reverified += 1
        rescored = _recalculate_scores(db)
        return {"reverified": reverified, "rescored": rescored}
    finally:
        db.close()


async def scheduler_loop():
    if os.getenv("AUTOMATION_ENABLED", "true").lower() not in ("1", "true", "yes"):
        log.info("automation disabled")
        return
    log.info("automation loop started (every %sh)", VERIFY_INTERVAL_HOURS)
    while True:
        try:
            result = await run_cycle()
            log.info("automation cycle: %s", result)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("automation cycle failed")
        await asyncio.sleep(VERIFY_INTERVAL_HOURS * 3600)
