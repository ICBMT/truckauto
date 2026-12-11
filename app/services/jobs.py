"""
Continuous harvest engine.

A "job" pulls carrier records from a provider and keeps going until it hits its target,
hits the end of the source, or the operator stops it. Progress is written to the
FetchJob row so the UI can poll it, and every ingested record is run through the risk
engine immediately — so by the time a row appears in the table it already has an
activation probability and a set of reasons.

Modes
-----
harvest : pull *new* carriers from a provider (US DOT census, or a census CSV).
refresh : re-score carriers already in your database, re-pulling their registry status
          when a provider is available. This is what keeps old records honest.
"""
from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime

from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app.database import SessionLocal
from app.models import Carrier, FetchJob, CallLog
from app.services.nanp import analyze
from app.services.email_verify import analyze as analyze_email
from app.services.risk import evaluate, apply as apply_risk
from app.services.providers import get_provider, normalize_record

log = logging.getLogger("truckauto.jobs")

MAX_LOG_LINES = 260
FLUSH_SECONDS = 0.8


class JobHandle:
    def __init__(self, job_id: int):
        self.job_id = job_id
        self.stop_requested = False
        self.task: asyncio.Task | None = None


_handles: dict[int, JobHandle] = {}


# --------------------------------------------------------------------------- utils
def running_ids() -> list[int]:
    return [jid for jid, h in _handles.items() if h.task and not h.task.done()]


def is_running(job_id: int) -> bool:
    h = _handles.get(job_id)
    return bool(h and h.task and not h.task.done())


def request_stop(job_id: int) -> bool:
    h = _handles.get(job_id)
    if not h:
        return False
    h.stop_requested = True
    db = SessionLocal()
    try:
        job = db.get(FetchJob, job_id)
        if job and job.status in ("queued", "running"):
            job.status = "stopping"
            job.progress_note = "Stopping after the current record…"
            db.commit()
    finally:
        db.close()
    return True


def cancel_all() -> None:
    for h in list(_handles.values()):
        if h.task and not h.task.done():
            h.stop_requested = True


class LogBuffer:
    def __init__(self):
        self.lines: list[str] = []

    def add(self, message: str) -> None:
        stamp = datetime.utcnow().strftime("%H:%M:%S")
        self.lines.append(f"[{stamp}] {message}")
        if len(self.lines) > MAX_LOG_LINES:
            del self.lines[: len(self.lines) - MAX_LOG_LINES]

    def text(self) -> str:
        return "\n".join(self.lines)


# ----------------------------------------------------------------------- ingestion
def _shared_phone_index(db: Session) -> dict[str, int]:
    rows = (
        db.query(Carrier.phone_e164, func.count(Carrier.id))
        .filter(Carrier.phone_e164 != "")
        .group_by(Carrier.phone_e164)
        .all()
    )
    return {e164: n for e164, n in rows if e164}


def _history_for(db: Session, carrier: Carrier, shared: dict[str, int]) -> dict:
    logs = (
        db.query(CallLog)
        .filter(CallLog.carrier_id == carrier.id)
        .all()
    )
    return {
        "calls": len(logs),
        "answered": sum(1 for x in logs if x.outcome == "answered"),
        "voicemail": sum(1 for x in logs if x.outcome == "voicemail"),
        "disconnected": sum(1 for x in logs if x.outcome == "disconnected"),
        "shared_number_count": shared.get(carrier.phone_e164 or "", 0),
    }


def score_carrier(db: Session, carrier: Carrier, shared: dict[str, int] | None = None) -> dict:
    """Analyse + risk-score one carrier in place across every contact channel."""
    if shared is None:
        shared = _shared_phone_index(db)

    analysis = analyze(carrier.phone) if carrier.phone else analyze("")
    email = analyze_email(carrier.email) if carrier.email else None
    history = _history_for(db, carrier, shared)

    result = evaluate(carrier, analysis, history, email=email)
    apply_risk(carrier, analysis, result)

    # Persist the email channel detail alongside the phone verdict.
    if email is not None:
        carrier.email_status = email.status
        carrier.email_score = email.score
        carrier.email_detail = json.dumps(email.to_dict())
    else:
        carrier.email_status = "none"
        carrier.email_score = 0
        carrier.email_detail = "[]"

    if not carrier.phone_e164:
        carrier.phone_status = "invalid" if not carrier.phone else carrier.phone_status
    return result.to_dict()


def score_all(db: Session, limit: int | None = None) -> dict:
    shared = _shared_phone_index(db)
    q = db.query(Carrier)
    if limit:
        q = q.limit(limit)
    tiers = {"callable": 0, "caution": 0, "stale": 0, "dead": 0}
    n = 0
    for carrier in q:
        score_carrier(db, carrier, shared)
        tiers[carrier.risk_tier or "dead"] = tiers.get(carrier.risk_tier or "dead", 0) + 1
        n += 1
    db.commit()
    return {"scored": n, "tiers": tiers}


def _find_existing(db: Session, rec: dict) -> Carrier | None:
    if rec.get("external_id"):
        found = db.query(Carrier).filter(Carrier.external_id == rec["external_id"]).first()
        if found:
            return found
    if rec.get("dot_number"):
        found = db.query(Carrier).filter(Carrier.dot_number == rec["dot_number"]).first()
        if found:
            return found
    if rec.get("phone_e164"):
        found = db.query(Carrier).filter(Carrier.phone_e164 == rec["phone_e164"]).first()
        if found:
            return found
    return None


def ingest(db: Session, raw: dict, shared: dict[str, int], params: dict) -> str:
    """Insert or refresh one carrier. Returns created|updated|skipped."""
    rec = normalize_record(raw)

    requires_contact = params.get("require_contact", params.get("require_phone", True))
    if requires_contact and not rec["phone"] and not rec["email"]:
        return "skipped"

    wanted_states = [s.upper() for s in (params.get("states") or []) if s]
    if wanted_states and rec["home_base_state"] not in wanted_states:
        return "skipped"

    analysis = analyze(rec["phone"]) if rec["phone"] else analyze("")
    email_analysis = analyze_email(rec["email"]) if rec["email"] else None
    rec["phone_e164"] = analysis.e164

    existing = _find_existing(db, rec)
    if existing:
        # Refresh registry fields but never overwrite operator-owned data
        for field in ("company_name", "mc_number", "dot_number", "home_base_city",
                      "home_base_state", "authority_status", "oos_date", "mcs150_date",
                      "power_units", "drivers", "external_id", "truck_type"):
            value = rec.get(field)
            if value not in (None, ""):
                setattr(existing, field, value)
        if rec["phone"] and not existing.phone:
            existing.phone = rec["phone"]
            existing.phone_e164 = rec["phone_e164"]
        existing.last_fetched_at = datetime.utcnow()
        result = evaluate(existing, analysis, _history_for(db, existing, shared), email=email_analysis)
        apply_risk(existing, analysis, result)
        if email_analysis is not None:
            existing.email_status = email_analysis.status
            existing.email_score = email_analysis.score
            existing.email_detail = json.dumps(email_analysis.to_dict())
        return "updated"

    carrier = Carrier(
        driver_name=rec["driver_name"],
        company_name=rec["company_name"],
        phone=rec["phone"],
        phone_e164=rec["phone_e164"],
        email=rec["email"],
        mc_number=rec["mc_number"],
        dot_number=rec["dot_number"],
        truck_type=rec["truck_type"] or "Dry Van",
        equipment=rec["equipment"],
        home_base_city=rec["home_base_city"],
        home_base_state=rec["home_base_state"],
        authority_status=rec["authority_status"],
        oos_date=rec["oos_date"],
        mcs150_date=rec["mcs150_date"],
        power_units=rec["power_units"],
        drivers=rec["drivers"],
        external_id=rec["external_id"],
        source=rec["source"],
        source_detail=rec["source_detail"],
        last_fetched_at=datetime.utcnow(),
        status="active" if str(rec["authority_status"]).upper() in ("Y", "ACTIVE", "") else "inactive",
        availability="available",
    )
    db.add(carrier)
    db.flush()

    result = evaluate(carrier, analysis, _history_for(db, carrier, shared), email=email_analysis)
    apply_risk(carrier, analysis, result)
    if email_analysis is not None:
        carrier.email_status = email_analysis.status
        carrier.email_score = email_analysis.score
        carrier.email_detail = json.dumps(email_analysis.to_dict())
    if analysis.e164:
        shared[analysis.e164] = shared.get(analysis.e164, 0) + 1
    return "created"


# --------------------------------------------------------------------------- runner
async def _run(job_id: int) -> None:
    handle = _handles.setdefault(job_id, JobHandle(job_id))
    db = SessionLocal()
    buf = LogBuffer()
    stats = {"found": 0, "created": 0, "updated": 0, "skipped": 0, "errors": 0,
             "callable": 0, "dead": 0}
    last_flush = 0.0
    params: dict = {}

    async def stop() -> bool:
        return handle.stop_requested

    async def note(message: str) -> None:
        """Log a line and surface it as the job's headline, so the UI never sits on 'Starting…'."""
        buf.add(message)
        row = db.get(FetchJob, job_id)
        if row is not None and row.status in ("queued", "running", "stopping"):
            row.progress_note = message[:250]
        await _flush(force=True)

    def _flush_sync(force: bool) -> None:
        job = db.get(FetchJob, job_id)
        if not job:
            return
        job.found = stats["found"]
        job.created_count = stats["created"]
        job.updated_count = stats["updated"]
        job.skipped = stats["skipped"]
        job.error_count = stats["errors"]
        job.callable_count = stats["callable"]
        job.dead_count = stats["dead"]
        job.log = buf.text()
        db.commit()

    async def _flush(force: bool = False) -> None:
        nonlocal last_flush
        now = asyncio.get_event_loop().time()
        if not force and now - last_flush < FLUSH_SECONDS:
            return
        last_flush = now
        _flush_sync(force)

    try:
        job = db.get(FetchJob, job_id)
        if not job:
            return
        params = json.loads(job.params or "{}")
        job.status = "running"
        job.started_at = datetime.utcnow()
        job.progress_note = "Starting…"
        db.commit()

        target = job.target_count
        continuous = bool(job.continuous)
        mode = job.mode or "harvest"

        if mode == "refresh":
            await note("Refresh: re-scoring carriers already in the database")
            shared = _shared_phone_index(db)
            query = db.query(Carrier).order_by(
                or_(Carrier.last_verified_at.is_(None), Carrier.last_verified_at.asc())
            )
            if params.get("states"):
                states = [s.upper() for s in params["states"]]
                query = query.filter(Carrier.home_base_state.in_(states))
            carriers = query.all()
            await note(f"Refresh: {len(carriers)} carriers to evaluate")
            for carrier in carriers:
                if handle.stop_requested:
                    break
                score_carrier(db, carrier, shared)
                stats["found"] += 1
                stats["updated"] += 1
                if carrier.risk_tier == "callable":
                    stats["callable"] += 1
                elif carrier.risk_tier == "dead":
                    stats["dead"] += 1
                if stats["found"] % 25 == 0:
                    db.commit()
                    job.progress_note = f"Re-scored {stats['found']} carriers"
                    await _flush(force=True)
            db.commit()
            job.status = "stopped" if handle.stop_requested else "done"
            job.finished_at = datetime.utcnow()
            job.progress_note = f"Refresh complete — {stats['updated']} carriers re-scored"
            await _flush(force=True)
            await note(job.progress_note)
            _flush_sync(force=True)
            return

        provider = get_provider(job.provider, params)
        if not provider:
            raise RuntimeError(f"Unknown provider '{job.provider}'")
        ok, reason = await provider.available()
        if not ok:
            raise RuntimeError(reason)

        shared = _shared_phone_index(db)
        await note(f"Provider ready: {provider.label}")

        target_reached = False
        passes = 0
        while True:
            passes += 1
            if passes > 1:
                await note(f"Source exhausted — starting pass {passes} (registry changes picked up)")

            async for raw in provider.stream(stop, note):
                if handle.stop_requested:
                    break
                stats["found"] += 1
                try:
                    outcome = ingest(db, raw, shared, params)
                    stats[outcome] = stats.get(outcome, 0) + 1
                    if outcome != "skipped":
                        db.commit()
                        if stats["found"] % 5 == 0:
                            job.progress_note = (
                                f"{stats['found']} scanned · {stats['created']} new · "
                                f"{stats['updated']} refreshed"
                            )
                            await _flush()
                except Exception as exc:
                    db.rollback()
                    stats["errors"] += 1
                    if stats["errors"] <= 8:
                        await note(f"Ingest error: {exc}")
                    else:
                        buf.add(f"Ingest error: {exc}")

                accepted = stats["created"] + stats["updated"]
                if target and accepted >= target:
                    await note(f"Target of {target} carriers reached")
                    target_reached = True
                    break
                if handle.stop_requested:
                    break

            if handle.stop_requested:
                break
            if not continuous:
                break
            await asyncio.sleep(float(params.get("loop_delay_seconds") or 5))

        # Final tier tally from the database, not just this pass
        tiers = (
            db.query(Carrier.risk_tier, func.count(Carrier.id))
            .group_by(Carrier.risk_tier)
            .all()
        )
        tier_map = {k: v for k, v in tiers}
        stats["callable"] = tier_map.get("callable", 0)
        stats["dead"] = tier_map.get("dead", 0)

        job = db.get(FetchJob, job_id)
        job.status = "done" if (target_reached or not handle.stop_requested) else "stopped"
        job.finished_at = datetime.utcnow()
        job.progress_note = (
            f"Finished · {stats['created']} new carriers, {stats['updated']} refreshed, "
            f"{stats['skipped']} skipped"
        )
        await _flush(force=True)
        await note(job.progress_note)
        _flush_sync(force=True)

    except Exception as exc:  # noqa: BLE001 - surface to the operator
        log.exception("job %s failed", job_id)
        try:
            db.rollback()
            job = db.get(FetchJob, job_id)
            if job:
                job.status = "error"
                job.finished_at = datetime.utcnow()
                job.progress_note = f"Failed: {exc}"
                buf.add(f"FATAL: {exc}")
                job.log = buf.text()
                db.commit()
        except Exception:
            pass
    finally:
        db.close()
        handle.task = None


async def start_job(job_id: int) -> None:
    handle = _handles.get(job_id) or JobHandle(job_id)
    handle.stop_requested = False
    _handles[job_id] = handle
    handle.task = asyncio.create_task(_run(job_id))


def mark_orphans_stopped() -> None:
    """On startup, any job left 'running' from a previous process is dead."""
    db = SessionLocal()
    try:
        stuck = db.query(FetchJob).filter(FetchJob.status.in_(["running", "stopping", "queued"])).all()
        for job in stuck:
            job.status = "stopped"
            job.progress_note = job.progress_note or "Interrupted by server restart"
            job.log = (job.log or "") + "\n[server] interrupted by restart"
        if stuck:
            db.commit()
            log.info("marked %s orphaned jobs stopped", len(stuck))
    finally:
        db.close()
