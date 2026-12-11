"""Automation helpers: batch scoring, stale contacts, load matching."""
from datetime import datetime, timedelta
from sqlalchemy.orm import Session

from app.models import Carrier
from app.services import jobs as job_service


def batch_verify(db: Session, limit: int = 50, only_unverified: bool = True) -> dict:
    """Re-score carriers with the offline risk engine. No network, no cost."""
    result = job_service.score_all(db, limit=limit if only_unverified else None)
    return {
        "checked": result["scored"],
        "verified": result["tiers"].get("callable", 0),
        "invalid": result["tiers"].get("dead", 0),
        "disconnected_risk": result["tiers"].get("stale", 0),
    }


def stale_contacts(db: Session, days: int = 14) -> list[Carrier]:
    cutoff = datetime.utcnow() - timedelta(days=days)
    return (
        db.query(Carrier)
        .filter(Carrier.status == "active")
        .filter((Carrier.last_contacted_at.is_(None)) | (Carrier.last_contacted_at < cutoff))
        .order_by(Carrier.activation_probability.desc(), Carrier.answerability_score.desc())
        .limit(50)
        .all()
    )


def match_available(db: Session, equipment: str = "", state: str = "") -> list[Carrier]:
    q = db.query(Carrier).filter(Carrier.status == "active", Carrier.availability == "available")
    if equipment:
        q = q.filter(Carrier.truck_type == equipment)
    if state:
        q = q.filter(Carrier.home_base_state == state.upper())
    return q.order_by(Carrier.activation_probability.desc(), Carrier.rating.desc()).limit(50).all()
