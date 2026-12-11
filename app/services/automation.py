"""Automation helpers: batch verification, stale-contact finder, load matching."""
from datetime import datetime, timedelta
from sqlalchemy.orm import Session
from app.models import Carrier, Load
from app.services.phone_verification import verify_phone, apply_verification

async def batch_verify(db: Session, limit: int = 50, only_unverified: bool = True) -> dict:
    q = db.query(Carrier).filter(Carrier.phone != "", Carrier.phone.isnot(None))
    if only_unverified:
        q = q.filter(Carrier.phone_status.in_(["unverified", ""]))
    carriers = q.order_by(Carrier.id).limit(limit).all()
    verified = invalid = disconnected = 0
    for c in carriers:
        v = await verify_phone(c.phone)
        apply_verification(c, v)
        if v["phone_status"] == "verified":
            verified += 1
        elif v["phone_status"] == "disconnected_risk":
            disconnected += 1
        elif v["phone_status"] == "invalid":
            invalid += 1
        db.commit()
    return {"checked": len(carriers), "verified": verified, "invalid": invalid, "disconnected_risk": disconnected}

def stale_contacts(db: Session, days: int = 14) -> list[Carrier]:
    cutoff = datetime.utcnow() - timedelta(days=days)
    return (
        db.query(Carrier)
        .filter(Carrier.status == "active")
        .filter((Carrier.last_contacted_at.is_(None)) | (Carrier.last_contacted_at < cutoff))
        .order_by(Carrier.answerability_score.desc())
        .limit(50)
        .all()
    )

def match_available(db: Session, equipment: str = "", state: str = "") -> list[Carrier]:
    q = db.query(Carrier).filter(Carrier.status == "active", Carrier.availability == "available")
    if equipment:
        q = q.filter(Carrier.truck_type == equipment)
    if state:
        q = q.filter(Carrier.home_base_state == state.upper())
    return q.order_by(Carrier.answerability_score.desc(), Carrier.rating.desc()).limit(50).all()
