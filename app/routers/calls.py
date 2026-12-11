from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from datetime import datetime

from app.database import get_db
from app.models import CallLog, Carrier
from app.schemas import CallLogCreate, CallLogOut
from app.services.automation import stale_contacts
from app.services import jobs as job_service

router = APIRouter(prefix="/api/calls", tags=["calls"])


@router.get("", response_model=list[CallLogOut])
def list_calls(limit: int = 200, db: Session = Depends(get_db)):
    return db.query(CallLog).order_by(CallLog.called_at.desc()).limit(limit).all()


@router.post("", response_model=CallLogOut, status_code=201)
def log_call(payload: CallLogCreate, db: Session = Depends(get_db)):
    c = db.get(Carrier, payload.carrier_id)
    if not c:
        raise HTTPException(404, "Carrier not found")
    log = CallLog(**payload.model_dump())
    db.add(log)
    c.last_contacted_at = datetime.utcnow()
    db.commit()
    db.refresh(log)

    # Real outcomes are ground truth: re-run the engine so the number's score,
    # tier and reasons all reflect what actually happened on the phone.
    job_service.score_carrier(db, c)
    db.commit()
    db.refresh(log)
    return log


@router.get("/stale")
def stale(days: int = 14, db: Session = Depends(get_db)):
    carriers = stale_contacts(db, days)
    return [{
        "id": c.id, "driver_name": c.driver_name, "company_name": c.company_name,
        "phone": c.phone, "phone_e164": c.phone_e164, "truck_type": c.truck_type,
        "home_base_state": c.home_base_state, "answerability_score": c.answerability_score,
        "activation_probability": c.activation_probability, "risk_tier": c.risk_tier,
        "phone_status": c.phone_status,
        "last_contacted_at": c.last_contacted_at.isoformat() if c.last_contacted_at else None,
    } for c in carriers]
