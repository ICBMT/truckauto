from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.models import Setting
from app.services.providers.census_csv import CENSUS_DIR

router = APIRouter(prefix="/api/settings", tags=["settings"])


@router.get("")
def get_settings(db: Session = Depends(get_db)):
    rows = {r.key: r.value for r in db.query(Setting).all()}
    files = sorted(p.name for p in CENSUS_DIR.glob("*.csv")) if CENSUS_DIR.exists() else []
    return {
        "company_name": rows.get("company_name") or settings.company_name,
        "dispatcher_name": rows.get("dispatcher_name") or settings.dispatcher_name,
        "dot_base_url": settings.dot_base_url,
        "dot_dataset_id": settings.dot_dataset_id,
        "dot_dataset_url": settings.dot_dataset_url,
        "dot_app_token_set": settings.dot_app_token_set,
        "dot_page_size": settings.dot_page_size,
        "dot_rate_per_sec": settings.dot_rate_per_sec,
        "census_dir": str(CENSUS_DIR),
        "census_files": files,
        "automation_enabled": settings.automation_enabled,
        "enable_dns_checks": settings.enable_dns_checks,
        "accept_landlines": settings.accept_landlines,
        "accept_toll_free": settings.accept_toll_free,
        "environment": settings.environment,
        "version": settings.version,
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
