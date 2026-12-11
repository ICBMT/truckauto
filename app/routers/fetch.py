import json
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import FetchJob, Carrier
from app.services import jobs
from app.services.providers import PROVIDERS, get_provider

router = APIRouter(prefix="/api/fetch", tags=["harvest"])


class JobCreate(BaseModel):
    provider: str = "dot_census"
    mode: str = "harvest"               # harvest | refresh
    target_count: Optional[int] = Field(default=None, ge=1, le=500000)
    continuous: bool = False
    states: list[str] = []
    active_only: bool = True            # census: skip inactive/pending registrations
    require_contact: bool = True        # keep only rows with a phone or an email
    page_size: int = 0                  # 0 = provider default
    delay_seconds: Optional[float] = None
    loop_delay_seconds: float = 5
    file: str = ""
    seed: int = 7


def job_out(job: FetchJob, include_log: bool = False) -> dict:
    data = {
        "id": job.id,
        "provider": job.provider,
        "mode": job.mode,
        "status": job.status,
        "target_count": job.target_count,
        "continuous": job.continuous,
        "found": job.found,
        "created_count": job.created_count,
        "updated_count": job.updated_count,
        "skipped": job.skipped,
        "error_count": job.error_count,
        "callable_count": job.callable_count,
        "dead_count": job.dead_count,
        "progress_note": job.progress_note,
        "running": jobs.is_running(job.id),
        "started_at": job.started_at.isoformat() if job.started_at else None,
        "finished_at": job.finished_at.isoformat() if job.finished_at else None,
        "created_at": job.created_at.isoformat() if job.created_at else None,
        "params": json.loads(job.params or "{}"),
    }
    if include_log:
        data["log"] = job.log or ""
    return data


def _provider_info(name: str) -> dict:
    cls = PROVIDERS.get(name)
    if not cls:
        return {"name": name, "label": name, "description": "", "available": False,
                "reason": "Unknown provider", "requires_key": False, "needs_config": False}
    return {
        "name": cls.name,
        "label": cls.label,
        "description": cls.description,
        "requires_key": cls.requires_key,
        "needs_config": cls.needs_config,
        "available": True,
        "reason": "",
    }


@router.get("/dot/diagnose")
async def dot_diagnose():
    """
    Probe the US DOT Open Data portal.

    Run this first when a harvest looks empty: it reports reachability, dataset
    freshness, how many active carriers the file holds, and a sample record.
    """
    from app.services.providers.dot_census import DotCensusProvider
    provider = DotCensusProvider()
    return await provider.diagnose()


@router.get("/dot/dataset")
async def dot_dataset():
    """The dataset this install is pointed at, without touching the network."""
    from app.config import settings
    return {
        "base_url": settings.dot_base_url,
        "dataset_id": settings.dot_dataset_id,
        "dataset_url": settings.dot_dataset_url,
        "portal": "data.transportation.gov",
        "requires_key": False,
        "app_token_set": settings.dot_app_token_set,
        "page_size": settings.dot_page_size,
        "rate_per_sec": settings.dot_rate_per_sec,
    }


@router.get("/providers")
async def list_providers():
    out = []
    for name in PROVIDERS:
        info = _provider_info(name)
        provider = get_provider(name)
        if provider:
            ok, reason = await provider.available()
            info["available"] = ok
            info["reason"] = reason
        out.append(info)
    return out


@router.post("/jobs", status_code=201)
async def create_job(payload: JobCreate, db: Session = Depends(get_db)):
    if payload.mode == "harvest" and payload.provider not in PROVIDERS:
        raise HTTPException(400, f"Unknown provider '{payload.provider}'")

    params = {
        "states": [s.upper() for s in payload.states if s],
        "active_only": payload.active_only,
        "require_contact": payload.require_contact,
        "page_size": payload.page_size or None,
        "file": payload.file,
        "seed": payload.seed,
        "loop_delay_seconds": payload.loop_delay_seconds,
    }
    if payload.delay_seconds is not None:
        params["delay_seconds"] = payload.delay_seconds

    job = FetchJob(
        provider=payload.provider,
        mode=payload.mode,
        params=json.dumps(params),
        target_count=payload.target_count,
        continuous=payload.continuous,
        status="queued",
        progress_note="Queued",
    )
    db.add(job)
    db.commit()
    db.refresh(job)

    await jobs.start_job(job.id)
    db.refresh(job)
    return job_out(job, include_log=True)


@router.get("/jobs")
def list_jobs(limit: int = 25, db: Session = Depends(get_db)):
    rows = db.query(FetchJob).order_by(FetchJob.id.desc()).limit(limit).all()
    return [job_out(j) for r in [rows] for j in r]


@router.get("/jobs/{job_id}")
def get_job(job_id: int, include_log: bool = True, db: Session = Depends(get_db)):
    job = db.get(FetchJob, job_id)
    if not job:
        raise HTTPException(404, "Job not found")
    return job_out(job, include_log=include_log)


@router.post("/jobs/{job_id}/stop")
def stop_job(job_id: int, db: Session = Depends(get_db)):
    job = db.get(FetchJob, job_id)
    if not job:
        raise HTTPException(404, "Job not found")
    ok = jobs.request_stop(job_id)
    if not ok:
        # Not running in this process — normalise the row anyway.
        if job.status in ("queued", "running", "stopping"):
            job.status = "stopped"
            job.progress_note = job.progress_note or "Stopped"
            db.commit()
    db.refresh(job)
    return job_out(job)


@router.delete("/jobs/{job_id}")
def delete_job(job_id: int, db: Session = Depends(get_db)):
    job = db.get(FetchJob, job_id)
    if not job:
        raise HTTPException(404, "Job not found")
    jobs.request_stop(job_id)
    db.delete(job)
    db.commit()
    return {"ok": True}


@router.post("/rescore")
def rescore(db: Session = Depends(get_db)):
    """Re-run the risk engine over every carrier in the database."""
    return jobs.score_all(db)


@router.get("/stats")
def harvest_stats(db: Session = Depends(get_db)):
    from sqlalchemy import func

    def group(column):
        return {k or "unknown": v for k, v in
                db.query(column, func.count(Carrier.id)).group_by(column).all()}

    running = db.query(FetchJob).filter(
        FetchJob.status.in_(["running", "stopping", "queued"])
    ).count()
    return {
        "tiers": group(Carrier.risk_tier),
        "sources": group(Carrier.source),
        "channels": group(Carrier.best_channel),
        "email_status": group(Carrier.email_status),
        "active_jobs": running,
        "total": db.query(Carrier).count(),
    }
