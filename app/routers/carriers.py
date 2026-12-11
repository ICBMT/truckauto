import csv, io
from fastapi import APIRouter, Depends, HTTPException, UploadFile, File
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session
from sqlalchemy import or_

from app.database import get_db
from app.models import Carrier
from app.schemas import CarrierCreate, CarrierUpdate, CarrierOut, ImportResult
from app.services.nanp import analyze
from app.services.risk import evaluate
from app.services import jobs as job_service

router = APIRouter(prefix="/api/carriers", tags=["carriers"])


@router.get("", response_model=list[CarrierOut])
def list_carriers(
    q: str = "", status: str = "", availability: str = "", truck_type: str = "",
    phone_status: str = "", state: str = "",
    risk_tier: str = "", min_activation: int = 0, source: str = "",
    channel: str = "", email_status: str = "",
    sort: str = "contactability", limit: int = 300, offset: int = 0,
    db: Session = Depends(get_db),
):
    query = db.query(Carrier)
    if q:
        like = f"%{q}%"
        query = query.filter(or_(
            Carrier.driver_name.ilike(like), Carrier.company_name.ilike(like),
            Carrier.phone.ilike(like), Carrier.phone_e164.ilike(like),
            Carrier.email.ilike(like), Carrier.mc_number.ilike(like),
            Carrier.dot_number.ilike(like), Carrier.home_base_city.ilike(like),
        ))
    if status: query = query.filter(Carrier.status == status)
    if availability: query = query.filter(Carrier.availability == availability)
    if truck_type: query = query.filter(Carrier.truck_type == truck_type)
    if phone_status: query = query.filter(Carrier.phone_status == phone_status)
    if state: query = query.filter(Carrier.home_base_state == state.upper())
    if risk_tier: query = query.filter(Carrier.risk_tier == risk_tier)
    if source: query = query.filter(Carrier.source == source)
    if channel: query = query.filter(Carrier.best_channel == channel)
    if email_status: query = query.filter(Carrier.email_status == email_status)
    if min_activation: query = query.filter(Carrier.activation_probability >= min_activation)

    if sort == "contactability":
        query = query.order_by(Carrier.contactability_score.desc(), Carrier.answerability_score.desc())
    elif sort == "answerability":
        query = query.order_by(Carrier.answerability_score.desc())
    elif sort == "company":
        query = query.order_by(Carrier.company_alive_score.desc())
    elif sort == "recent":
        query = query.order_by(Carrier.last_verified_at.desc().nullslast())
    elif sort == "name":
        query = query.order_by(Carrier.driver_name)
    else:
        query = query.order_by(Carrier.activation_probability.desc(), Carrier.answerability_score.desc())

    return query.offset(max(0, offset)).limit(limit).all()


@router.get("/export.csv")
def export_csv(db: Session = Depends(get_db)):
    rows = db.query(Carrier).order_by(Carrier.contactability_score.desc()).all()
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow([
        "id", "driver_name", "company_name", "phone", "phone_e164", "email", "email_status",
        "email_score", "mc_number", "dot_number", "truck_type", "home_base_city",
        "home_base_state", "status", "availability", "phone_status", "phone_type",
        "authority_status", "mcs150_date", "oos_date", "power_units", "drivers",
        "activation_probability", "answerability_score", "contactability_score",
        "best_channel", "company_alive_score", "risk_tier", "risk_confidence", "source",
        "last_verified_at",
    ])
    for c in rows:
        w.writerow([
            c.id, c.driver_name, c.company_name, c.phone, c.phone_e164, c.email,
            c.email_status, c.email_score, c.mc_number, c.dot_number, c.truck_type,
            c.home_base_city, c.home_base_state, c.status, c.availability, c.phone_status,
            c.phone_type, c.authority_status, c.mcs150_date, c.oos_date, c.power_units,
            c.drivers, c.activation_probability, c.answerability_score,
            c.contactability_score, c.best_channel, c.company_alive_score, c.risk_tier,
            c.risk_confidence, c.source, c.last_verified_at,
        ])
    out.seek(0)
    return StreamingResponse(iter([out.getvalue()]), media_type="text/csv",
                             headers={"Content-Disposition": "attachment; filename=carriers.csv"})


@router.post("", response_model=CarrierOut, status_code=201)
def create_carrier(payload: CarrierCreate, db: Session = Depends(get_db)):
    c = Carrier(**payload.model_dump())
    c.source = c.source or "manual"
    c.status = c.status or "active"
    db.add(c)
    db.commit()
    db.refresh(c)
    if c.phone:
        job_service.score_carrier(db, c)
        db.commit()
        db.refresh(c)
    return c


@router.get("/{carrier_id}", response_model=CarrierOut)
def get_carrier(carrier_id: int, db: Session = Depends(get_db)):
    c = db.get(Carrier, carrier_id)
    if not c: raise HTTPException(404, "Carrier not found")
    return c


@router.get("/{carrier_id}/risk")
def carrier_risk(carrier_id: int, db: Session = Depends(get_db)):
    """Full explainable risk breakdown for one carrier."""
    c = db.get(Carrier, carrier_id)
    if not c: raise HTTPException(404, "Carrier not found")
    from app.services.email_verify import analyze as analyze_email
    shared = job_service._shared_phone_index(db)
    analysis = analyze(c.phone or "")
    email = analyze_email(c.email) if c.email else None
    history = job_service._history_for(db, c, shared)
    result = evaluate(c, analysis, history, email=email)
    return {
        "carrier_id": c.id,
        "phone_analysis": analysis.to_dict(),
        "email_analysis": email.to_dict() if email else None,
        "history": history,
        "risk": result.to_dict(),
    }


@router.put("/{carrier_id}", response_model=CarrierOut)
def update_carrier(carrier_id: int, payload: CarrierUpdate, db: Session = Depends(get_db)):
    c = db.get(Carrier, carrier_id)
    if not c: raise HTTPException(404, "Carrier not found")
    data = payload.model_dump(exclude_unset=True)
    phone_changed = "phone" in data and data["phone"] != c.phone
    for k, v in data.items():
        setattr(c, k, v)
    db.commit()
    db.refresh(c)
    if phone_changed and c.phone:
        job_service.score_carrier(db, c)
        db.commit()
        db.refresh(c)
    return c


@router.delete("/{carrier_id}")
def delete_carrier(carrier_id: int, db: Session = Depends(get_db)):
    c = db.get(Carrier, carrier_id)
    if not c: raise HTTPException(404, "Carrier not found")
    db.delete(c); db.commit()
    return {"ok": True}


@router.post("/{carrier_id}/verify")
def verify_one(carrier_id: int, db: Session = Depends(get_db)):
    c = db.get(Carrier, carrier_id)
    if not c: raise HTTPException(404, "Carrier not found")
    if not c.phone: raise HTTPException(400, "No phone number on this carrier")
    result = job_service.score_carrier(db, c)
    db.commit()
    return {
        "phone": c.phone,
        "phone_e164": c.phone_e164,
        "valid": c.phone_status != "invalid",
        "phone_status": c.phone_status,
        "phone_type": c.phone_type,
        "answerability_score": c.answerability_score,
        "activation_probability": c.activation_probability,
        "risk_tier": c.risk_tier,
        "detail": c.risk_reasons,
        "source": "offline",
        "factors": result.get("factors", []),
    }


@router.post("/verify-batch")
def verify_batch(limit: int = 0, db: Session = Depends(get_db)):
    """Re-score carriers. `limit=0` scores everything."""
    return job_service.score_all(db, limit=limit or None)


@router.post("/import", response_model=ImportResult)
async def import_csv(file: UploadFile = File(...), db: Session = Depends(get_db)):
    content = (await file.read()).decode("utf-8-sig", errors="replace")
    reader = csv.DictReader(io.StringIO(content))
    if reader.fieldnames is None:
        raise HTTPException(400, "CSV has no header row")
    field_map = {
        "driver_name": ["driver_name", "driver", "name", "contact_name", "contact"],
        "company_name": ["company_name", "company", "carrier", "carrier_name"],
        "phone": ["phone", "phone_number", "mobile", "cell", "telephone"],
        "email": ["email", "email_address"],
        "mc_number": ["mc_number", "mc", "mc#"],
        "dot_number": ["dot_number", "dot", "dot#", "usdot"],
        "truck_type": ["truck_type", "equipment_type", "truck", "type"],
        "home_base_city": ["home_base_city", "city", "base_city"],
        "home_base_state": ["home_base_state", "state", "base_state"],
        "authority_status": ["authority_status", "allowed_to_operate", "authorized"],
        "mcs150_date": ["mcs150_date", "mcs_150_date"],
        "power_units": ["power_units", "trucks", "units"],
        "notes": ["notes", "note", "remarks"],
    }
    headers = {h.strip().lower(): h for h in reader.fieldnames}

    def pick(row, candidates):
        for cand in candidates:
            if cand in headers:
                return (row.get(headers[cand]) or "").strip()
        return ""

    existing_phones = {e for (e,) in db.query(Carrier.phone_e164).all() if e}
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
        a = analyze(phone)
        if a.e164 and a.e164 in existing_phones:
            skipped += 1; continue
        try:
            units = int(float(pick(row, field_map["power_units"]) or 0))
        except ValueError:
            units = 0
        c = Carrier(
            driver_name=driver[:160],
            company_name=pick(row, field_map["company_name"])[:200],
            phone=phone,
            phone_e164=a.e164,
            email=pick(row, field_map["email"])[:160],
            mc_number=pick(row, field_map["mc_number"])[:32],
            dot_number=pick(row, field_map["dot_number"])[:32],
            truck_type=(pick(row, field_map["truck_type"]) or "Dry Van")[:64],
            home_base_city=pick(row, field_map["home_base_city"])[:80],
            home_base_state=pick(row, field_map["home_base_state"]).upper()[:8],
            authority_status=pick(row, field_map["authority_status"])[:32],
            mcs150_date=pick(row, field_map["mcs150_date"])[:32],
            power_units=units,
            notes=pick(row, field_map["notes"]),
            source="csv_import",
        )
        db.add(c)
        if a.e164:
            existing_phones.add(a.e164)
        created += 1
        if created % 200 == 0:
            db.commit()
    db.commit()

    job_service.score_all(db)
    return ImportResult(total=total, created=created, skipped_duplicates=skipped, errors=errors[:20])
