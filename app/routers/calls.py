from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from datetime import datetime
from app.database import get_db
from app.models import CallLog, Carrier
from app.schemas import CallLogCreate, CallLogOut
from app.services.automation import stale_contacts

router = APIRouter(prefix="/api/calls", tags=["calls"])

@router.get("", response_model=list[CallLogOut])
def list_calls(limit: int = 200, db: Session = Depends(get_db)):
    return db.query(CallLog).order_by(CallLog.called_at.desc()).limit(limit).all()

@router.post("", response_model=CallLogOut, status_code=201)
def log_call(payload: CallLogCreate, db: Session = Depends(get_db)):
    c = db.get(Carrier, payload.carrier_id)
    if not c: raise HTTPException(404, "Carrier not found")
    log = CallLog(**payload.model_dump())
    db.add(log)
    c.last_contacted_at = datetime.utcnow()
    # Auto-learn: disconnected / wrong number -> flag carrier
    if payload.outcome == "disconnected":
        c.phone_status = "disconnected_risk"
        c.answerability_score = 5
    elif payload.outcome == "wrong_number":
        c.phone_status = "invalid"
        c.answerability_score = 0
    elif payload.outcome == "answered":
        # Boost score — real answer is the strongest signal
        c.answerability_score = min(100, (c.answerability_score or 50) + 10)
        if c.phone_status in ("unverified", "voicemail_risk"):
            c.phone_status = "verified"
    db.commit(); db.refresh(log)
    return log

@router.get("/stale")
def stale(days: int = 14, db: Session = Depends(get_db)):
    carriers = stale_contacts(db, days)
    return [{"id": c.id, "driver_name": c.driver_name, "company_name": c.company_name, "phone": c.phone, "phone_e164": c.phone_e164, "truck_type": c.truck_type, "home_base_state": c.home_base_state, "answerability_score": c.answerability_score, "phone_status": c.phone_status, "last_contacted_at": c.last_contacted_at.isoformat() if c.last_contacted_at else None} for c in carriers]
