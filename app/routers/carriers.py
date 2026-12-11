import csv, io
from fastapi import APIRouter, Depends, HTTPException, UploadFile, File
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session
from sqlalchemy import or_
from typing import Optional
from app.database import get_db
from app.models import Carrier
from app.schemas import CarrierCreate, CarrierUpdate, CarrierOut, VerifyResult, ImportResult
from app.services.phone_verification import verify_phone, apply_verification, normalize_phone
from app.services.automation import batch_verify

router = APIRouter(prefix="/api/carriers", tags=["carriers"])

@router.get("", response_model=list[CarrierOut])
def list_carriers(
    q: str = "", status: str = "", availability: str = "", truck_type: str = "",
    phone_status: str = "", state: str = "", limit: int = 200,
    db: Session = Depends(get_db),
):
    query = db.query(Carrier)
    if q:
        like = f"%{q}%"
        query = query.filter(or_(
            Carrier.driver_name.ilike(like), Carrier.company_name.ilike(like),
            Carrier.phone.ilike(like), Carrier.phone_e164.ilike(like),
            Carrier.email.ilike(like), Carrier.mc_number.ilike(like),
            Carrier.home_base_city.ilike(like),
        ))
    if status: query = query.filter(Carrier.status == status)
    if availability: query = query.filter(Carrier.availability == availability)
    if truck_type: query = query.filter(Carrier.truck_type == truck_type)
    if phone_status: query = query.filter(Carrier.phone_status == phone_status)
    if state: query = query.filter(Carrier.home_base_state == state.upper())
    return query.order_by(Carrier.answerability_score.desc(), Carrier.driver_name).limit(limit).all()

@router.get("/export.csv")
def export_csv(db: Session = Depends(get_db)):
    rows = db.query(Carrier).order_by(Carrier.driver_name).all()
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["id","driver_name","company_name","phone","phone_e164","email","mc_number","dot_number","truck_type","home_base_city","home_base_state","status","availability","phone_status","phone_type","phone_carrier","answerability_score","rating","total_loads","last_contacted_at"])
    for c in rows:
        w.writerow([c.id,c.driver_name,c.company_name,c.phone,c.phone_e164,c.email,c.mc_number,c.dot_number,c.truck_type,c.home_base_city,c.home_base_state,c.status,c.availability,c.phone_status,c.phone_type,c.phone_carrier,c.answerability_score,c.rating,c.total_loads,c.last_contacted_at])
    out.seek(0)
    return StreamingResponse(iter([out.getvalue()]), media_type="text/csv", headers={"Content-Disposition": "attachment; filename=carriers.csv"})

@router.post("", response_model=CarrierOut, status_code=201)
async def create_carrier(payload: CarrierCreate, db: Session = Depends(get_db)):
    c = Carrier(**payload.model_dump())
    _, e164 = normalize_phone(c.phone)
    c.phone_e164 = e164
    db.add(c); db.commit(); db.refresh(c)
    # Auto-verify on create
    if c.phone:
        v = await verify_phone(c.phone)
        apply_verification(c, v)
        db.commit(); db.refresh(c)
    return c

@router.get("/{carrier_id}", response_model=CarrierOut)
def get_carrier(carrier_id: int, db: Session = Depends(get_db)):
    c = db.get(Carrier, carrier_id)
    if not c: raise HTTPException(404, "Carrier not found")
    return c

@router.put("/{carrier_id}", response_model=CarrierOut)
async def update_carrier(carrier_id: int, payload: CarrierUpdate, db: Session = Depends(get_db)):
    c = db.get(Carrier, carrier_id)
    if not c: raise HTTPException(404, "Carrier not found")
    data = payload.model_dump(exclude_unset=True)
    phone_changed = "phone" in data and data["phone"] != c.phone
    for k, v in data.items():
        setattr(c, k, v)
    if phone_changed:
        _, e164 = normalize_phone(c.phone)
        c.phone_e164 = e164
        c.phone_status = "unverified"
    db.commit(); db.refresh(c)
    if phone_changed and c.phone:
        v = await verify_phone(c.phone)
        apply_verification(c, v)
        db.commit(); db.refresh(c)
    return c

@router.delete("/{carrier_id}")
def delete_carrier(carrier_id: int, db: Session = Depends(get_db)):
    c = db.get(Carrier, carrier_id)
    if not c: raise HTTPException(404, "Carrier not found")
    db.delete(c); db.commit()
    return {"ok": True}

@router.post("/{carrier_id}/verify", response_model=VerifyResult)
async def verify_one(carrier_id: int, db: Session = Depends(get_db)):
    c = db.get(Carrier, carrier_id)
    if not c: raise HTTPException(404, "Carrier not found")
    if not c.phone: raise HTTPException(400, "No phone number on this carrier")
    v = await verify_phone(c.phone)
    apply_verification(c, v)
    db.commit()
    return VerifyResult(**v)

@router.post("/verify-batch")
async def verify_batch(limit: int = 50, db: Session = Depends(get_db)):
    return await batch_verify(db, limit=limit, only_unverified=True)

@router.post("/import", response_model=ImportResult)
async def import_csv(file: UploadFile = File(...), db: Session = Depends(get_db)):
    content = (await file.read()).decode("utf-8-sig", errors="replace")
    reader = csv.DictReader(io.StringIO(content))
    if reader.fieldnames is None:
        raise HTTPException(400, "CSV has no header row")
    # Normalize headers
    field_map = {
        "driver_name": ["driver_name","driver","name","contact_name","contact"],
        "company_name": ["company_name","company","carrier","carrier_name"],
        "phone": ["phone","phone_number","mobile","cell","telephone"],
        "email": ["email","email_address"],
        "mc_number": ["mc_number","mc","mc#"],
        "dot_number": ["dot_number","dot","dot#","usdot"],
        "truck_type": ["truck_type","equipment_type","truck","type"],
        "home_base_city": ["home_base_city","city","base_city"],
        "home_base_state": ["home_base_state","state","base_state"],
        "notes": ["notes","note","remarks"],
    }
    headers = {h.strip().lower(): h for h in reader.fieldnames}
    def pick(row, candidates):
        for cand in candidates:
            if cand in headers:
                return (row.get(headers[cand]) or "").strip()
        return ""
    existing_phones = {c.phone_e164 for c in db.query(Carrier.phone_e164).all() if c.phone_e164}
    total = created = skipped = 0
    errors: list[str] = []
    for i, row in enumerate(reader, start=2):
        total += 1
        driver = pick(row, field_map["driver_name"])
        phone = pick(row, field_map["phone"])
        if not driver and not phone:
            skipped += 1; continue
        if not driver:
            driver = pick(row, field_map["company_name"]) or f"Unknown (row {i})"
        _, e164 = normalize_phone(phone)
        if e164 and e164 in existing_phones:
            skipped += 1; continue
        c = Carrier(
            driver_name=driver[:120],
            company_name=pick(row, field_map["company_name"])[:160],
            phone=phone, phone_e164=e164,
            email=pick(row, field_map["email"])[:160],
            mc_number=pick(row, field_map["mc_number"])[:32],
            dot_number=pick(row, field_map["dot_number"])[:32],
            truck_type=(pick(row, field_map["truck_type"]) or "Dry Van")[:64],
            home_base_city=pick(row, field_map["home_base_city"])[:80],
            home_base_state=pick(row, field_map["home_base_state"]).upper()[:8],
            notes=pick(row, field_map["notes"]),
            source="csv_import",
        )
        db.add(c)
        if e164: existing_phones.add(e164)
        created += 1
        if created % 100 == 0:
            db.commit()
    db.commit()
    # Auto-verify newly imported (heuristic; Twilio if configured)
    imported = db.query(Carrier).filter(Carrier.source == "csv_import", Carrier.phone_status == "unverified").limit(200).all()
    for c in imported:
        if c.phone:
            v = await verify_phone(c.phone)
            apply_verification(c, v)
    db.commit()
    return ImportResult(total=total, created=created, skipped_duplicates=skipped, errors=errors[:20])
