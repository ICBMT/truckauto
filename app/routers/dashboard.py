from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session
from sqlalchemy import func
from app.database import get_db
from app.models import Carrier, Load, CallLog
from app.schemas import DashboardStats

router = APIRouter(prefix="/api/dashboard", tags=["dashboard"])

@router.get("/stats", response_model=DashboardStats)
def stats(db: Session = Depends(get_db)):
    total_carriers = db.query(Carrier).count()
    active = db.query(Carrier).filter(Carrier.status == "active").count()
    available = db.query(Carrier).filter(Carrier.status == "active", Carrier.availability == "available").count()
    verified = db.query(Carrier).filter(Carrier.phone_status == "verified").count()
    unverified = db.query(Carrier).filter(Carrier.phone_status.in_(["unverified", ""])).count()
    invalid = db.query(Carrier).filter(Carrier.phone_status.in_(["invalid", "disconnected_risk"])).count()
    total_loads = db.query(Load).count()
    active_loads = db.query(Load).filter(Load.status.in_(["available", "assigned", "in_transit"])).count()
    total_calls = db.query(CallLog).count()
    def rate(outcome):
        if total_calls == 0: return 0.0
        n = db.query(CallLog).filter(CallLog.outcome == outcome).count()
        return round(n / total_calls * 100, 1)
    return DashboardStats(
        total_carriers=total_carriers, active_carriers=active, available_now=available,
        verified_numbers=verified, unverified_numbers=unverified, invalid_numbers=invalid,
        total_loads=total_loads, active_loads=active_loads, total_calls=total_calls,
        answer_rate=rate("answered"), voicemail_rate=rate("voicemail"), no_answer_rate=rate("no_answer"),
    )

@router.get("/recent-calls")
def recent_calls(limit: int = 10, db: Session = Depends(get_db)):
    rows = db.query(CallLog).order_by(CallLog.called_at.desc()).limit(limit).all()
    out = []
    for r in rows:
        c = db.get(Carrier, r.carrier_id)
        out.append({"id": r.id, "carrier_id": r.carrier_id, "driver_name": c.driver_name if c else "?", "phone": c.phone if c else "", "outcome": r.outcome, "notes": r.notes, "called_at": r.called_at.isoformat() if r.called_at else None})
    return out

@router.get("/top-carriers")
def top_carriers(limit: int = 8, db: Session = Depends(get_db)):
    rows = db.query(Carrier).filter(Carrier.status == "active").order_by(Carrier.answerability_score.desc(), Carrier.rating.desc()).limit(limit).all()
    return [{"id": c.id, "driver_name": c.driver_name, "company_name": c.company_name, "phone": c.phone, "truck_type": c.truck_type, "home_base_state": c.home_base_state, "availability": c.availability, "answerability_score": c.answerability_score, "phone_status": c.phone_status} for c in rows]
