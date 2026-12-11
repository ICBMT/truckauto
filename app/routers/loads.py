from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from app.database import get_db
from app.models import Load, Carrier
from app.schemas import LoadCreate, LoadUpdate, LoadOut
from app.services.automation import match_available

router = APIRouter(prefix="/api/loads", tags=["loads"])

@router.get("", response_model=list[LoadOut])
def list_loads(status: str = "", limit: int = 200, db: Session = Depends(get_db)):
    q = db.query(Load)
    if status: q = q.filter(Load.status == status)
    return q.order_by(Load.id.desc()).limit(limit).all()

@router.get("/match")
def match(equipment: str = "", state: str = "", db: Session = Depends(get_db)):
    carriers = match_available(db, equipment, state)
    return [{
        "id": c.id, "driver_name": c.driver_name, "company_name": c.company_name,
        "phone": c.phone, "phone_e164": c.phone_e164, "email": c.email,
        "truck_type": c.truck_type, "home_base_city": c.home_base_city,
        "home_base_state": c.home_base_state,
        "answerability_score": c.answerability_score,
        "contactability_score": c.contactability_score,
        "best_channel": c.best_channel, "risk_tier": c.risk_tier,
        "phone_status": c.phone_status, "rating": c.rating,
    } for c in carriers]

@router.post("", response_model=LoadOut, status_code=201)
def create_load(payload: LoadCreate, db: Session = Depends(get_db)):
    if db.query(Load).filter(Load.load_number == payload.load_number).first():
        raise HTTPException(400, f"Load number {payload.load_number} already exists")
    l = Load(**payload.model_dump())
    db.add(l); db.commit(); db.refresh(l)
    return l

@router.get("/{load_id}", response_model=LoadOut)
def get_load(load_id: int, db: Session = Depends(get_db)):
    l = db.get(Load, load_id)
    if not l: raise HTTPException(404, "Load not found")
    return l

@router.put("/{load_id}", response_model=LoadOut)
def update_load(load_id: int, payload: LoadUpdate, db: Session = Depends(get_db)):
    l = db.get(Load, load_id)
    if not l: raise HTTPException(404, "Load not found")
    old_carrier_id = l.carrier_id
    for k, v in payload.model_dump(exclude_unset=True).items():
        setattr(l, k, v)

    new_carrier_id = l.carrier_id
    # Carrier changed -> free the old one, occupy the new one
    if new_carrier_id and new_carrier_id != old_carrier_id:
        new_c = db.get(Carrier, new_carrier_id)
        if new_c:
            new_c.availability = "on_load"
            new_c.total_loads = (new_c.total_loads or 0) + 1
        if old_carrier_id:
            old_c = db.get(Carrier, old_carrier_id)
            if old_c and old_c.availability == "on_load":
                old_c.availability = "available"
        if l.status == "available":
            l.status = "assigned"

    # Delivering a load releases the carrier back to available
    if l.status == "delivered" and new_carrier_id:
        c = db.get(Carrier, new_carrier_id)
        if c and c.availability == "on_load":
            c.availability = "available"

    db.commit(); db.refresh(l)
    return l

@router.delete("/{load_id}")
def delete_load(load_id: int, db: Session = Depends(get_db)):
    l = db.get(Load, load_id)
    if not l: raise HTTPException(404, "Load not found")
    db.delete(l); db.commit()
    return {"ok": True}
