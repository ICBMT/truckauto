from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session
from sqlalchemy import func

from app.database import get_db
from app.models import Carrier, Load, CallLog, FetchJob
from app.schemas import DashboardStats

router = APIRouter(prefix="/api/dashboard", tags=["dashboard"])


@router.get("/stats", response_model=DashboardStats)
def stats(db: Session = Depends(get_db)):
    total_carriers = db.query(Carrier).count()
    active = db.query(Carrier).filter(Carrier.status == "active").count()
    available = db.query(Carrier).filter(Carrier.status == "active", Carrier.availability == "available").count()
    verified = db.query(Carrier).filter(Carrier.phone_status == "verified").count()
    unverified = db.query(Carrier).filter(Carrier.phone_status.in_(["unverified", ""])).count()
    invalid = db.query(Carrier).filter(Carrier.phone_status == "invalid").count()

    tiers = dict(db.query(Carrier.risk_tier, func.count(Carrier.id)).group_by(Carrier.risk_tier).all())
    avg_activation = db.query(func.avg(Carrier.activation_probability)).scalar() or 0
    avg_contactability = db.query(func.avg(Carrier.contactability_score)).scalar() or 0
    email_live = db.query(Carrier).filter(Carrier.email_status == "deliverable").count()
    phone_reachable = db.query(Carrier).filter(Carrier.answerability_score >= 50).count()

    total_loads = db.query(Load).count()
    active_loads = db.query(Load).filter(Load.status.in_(["available", "assigned", "in_transit"])).count()
    total_calls = db.query(CallLog).count()

    def rate(outcome):
        if total_calls == 0:
            return 0.0
        n = db.query(CallLog).filter(CallLog.outcome == outcome).count()
        return round(n / total_calls * 100, 1)

    return DashboardStats(
        total_carriers=total_carriers,
        active_carriers=active,
        available_now=available,
        verified_numbers=verified,
        unverified_numbers=unverified,
        invalid_numbers=invalid,
        callable_count=tiers.get("callable", 0),
        caution_count=tiers.get("caution", 0),
        stale_count=tiers.get("stale", 0),
        dead_count=tiers.get("dead", 0),
        avg_activation=round(float(avg_activation), 1),
        avg_contactability=round(float(avg_contactability), 1),
        email_live=email_live,
        phone_reachable=phone_reachable,
        total_loads=total_loads,
        active_loads=active_loads,
        total_calls=total_calls,
        answer_rate=rate("answered"),
        voicemail_rate=rate("voicemail"),
        no_answer_rate=rate("no_answer"),
    )


@router.get("/recent-calls")
def recent_calls(limit: int = 10, db: Session = Depends(get_db)):
    rows = db.query(CallLog).order_by(CallLog.called_at.desc()).limit(limit).all()
    out = []
    for r in rows:
        c = db.get(Carrier, r.carrier_id)
        out.append({
            "id": r.id, "carrier_id": r.carrier_id,
            "driver_name": c.driver_name if c else "?",
            "phone": c.phone if c else "", "outcome": r.outcome,
            "notes": r.notes, "called_at": r.called_at.isoformat() if r.called_at else None,
        })
    return out


@router.get("/top-carriers")
def top_carriers(limit: int = 8, db: Session = Depends(get_db)):
    rows = (
        db.query(Carrier)
        .filter(Carrier.status == "active")
        .order_by(Carrier.contactability_score.desc(), Carrier.answerability_score.desc())
        .limit(limit).all()
    )
    return [{
        "id": c.id, "driver_name": c.driver_name, "company_name": c.company_name,
        "phone": c.phone, "truck_type": c.truck_type, "home_base_state": c.home_base_state,
        "availability": c.availability, "answerability_score": c.answerability_score,
        "activation_probability": c.activation_probability, "risk_tier": c.risk_tier,
        "phone_status": c.phone_status, "phone_type": c.phone_type,
        "contactability_score": c.contactability_score, "best_channel": c.best_channel,
        "email": c.email, "email_status": c.email_status,
    } for c in rows]


@router.get("/risk-breakdown")
def risk_breakdown(db: Session = Depends(get_db)):
    """Counts by tier and by line class, plus the most common failure reasons."""
    tiers = dict(db.query(Carrier.risk_tier, func.count(Carrier.id)).group_by(Carrier.risk_tier).all())
    lines = dict(db.query(Carrier.phone_type, func.count(Carrier.id)).group_by(Carrier.phone_type).all())
    dead = (
        db.query(Carrier).filter(Carrier.risk_tier == "dead").order_by(Carrier.id.desc()).limit(12).all()
    )
    return {
        "tiers": {k or "unknown": v for k, v in tiers.items()},
        "lines": {k or "unknown": v for k, v in lines.items()},
        "worst": [{"id": c.id, "name": c.driver_name, "company": c.company_name,
                   "phone": c.phone, "activation": c.activation_probability,
                   "reasons": c.risk_reasons} for c in dead],
    }


@router.get("/harvest-summary")
def harvest_summary(db: Session = Depends(get_db)):
    jobs = db.query(FetchJob).order_by(FetchJob.id.desc()).limit(5).all()
    return [{
        "id": j.id, "provider": j.provider, "status": j.status,
        "found": j.found, "created": j.created_count,
        "progress_note": j.progress_note,
    } for j in jobs]
