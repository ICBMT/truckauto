import os
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Setting
from app.services.providers.census_csv import CENSUS_DIR

router = APIRouter(prefix="/api/settings", tags=["settings"])


@router.get("")
def get_settings(db: Session = Depends(get_db)):
    rows = {r.key: r.value for r in db.query(Setting).all()}
    fmcsa_key = bool(os.getenv("FMCSA_WEBKEY", "").strip())
    files = sorted(p.name for p in CENSUS_DIR.glob("*.csv")) if CENSUS_DIR.exists() else []
    return {
        "company_name": rows.get("company_name") or os.getenv("COMPANY_NAME", "TruckAuto Dispatch"),
        "dispatcher_name": rows.get("dispatcher_name") or os.getenv("DISPATCHER_NAME", "Dispatch Team"),
        "fmcsa_key_set": fmcsa_key,
        "fmcsa_base_url": os.getenv("FMCSA_BASE_URL", "https://mobile.fmcsa.dot.gov/qc/services"),
        "census_dir": str(CENSUS_DIR),
        "census_files": files,
        "automation_enabled": os.getenv("AUTOMATION_ENABLED", "true").lower() in ("1", "true", "yes"),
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
