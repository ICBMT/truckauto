import os
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session
from app.database import get_db
from app.models import Setting

router = APIRouter(prefix="/api/settings", tags=["settings"])

@router.get("")
def get_settings(db: Session = Depends(get_db)):
    rows = {r.key: r.value for r in db.query(Setting).all()}
    twilio_on = os.getenv("TWILIO_LOOKUP_ENABLED", "false").lower() in ("1", "true", "yes") and bool(os.getenv("TWILIO_ACCOUNT_SID"))
    return {
        "company_name": os.getenv("COMPANY_NAME", "TruckAuto Dispatch"),
        "dispatcher_name": os.getenv("DISPATCHER_NAME", "Dispatch Team"),
        "twilio_configured": twilio_on,
        "twilio_sid_set": bool(os.getenv("TWILIO_ACCOUNT_SID")),
        "settings": rows,
    }

@router.put("")
def update_settings(payload: dict, db: Session = Depends(get_db)):
    for k, v in payload.items():
        row = db.query(Setting).filter(Setting.key == k).first()
        if row:
            row.value = str(v)
        else:
            db.add(Setting(key=k, value=str(v)))
    db.commit()
    return {"ok": True}
