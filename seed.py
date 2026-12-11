"""
Seed the database with DEMO data so the UI is explorable immediately.

IMPORTANT / COMPLIANCE:
These are fabricated sample records for demonstration only. They are NOT real
truckers and must not be used for live calling. Replace with your own lawfully
collected carrier list (CSV import) — carriers you have a business relationship
with, referrals, or publicly listed company dispatch numbers.
"""
import random
from datetime import datetime, timedelta
from app.database import SessionLocal, init_db
from app.models import Carrier, Load, CallLog
from app.services.phone_verification import normalize_phone, heuristic_verify

random.seed(42)

FIRST = ["Marcus","Dwayne","Rafael","Kyle","Andre","Travis","Luis","Brandon","Otis","Jamal",
         "Curtis","Diego","Nathan","Reggie","Shawn","Vince","Elijah","Tyrone","Cody","Ramon"]
LAST = ["Bell","Hollins","Vargas","Pratt","Dawson","Whitaker","Morales","Kingsley","Boone","Reed",
        "Sanders","Ortiz","McCall","Hargrove","Nash","Pruitt","Coles","Barnes","Dixon","Ferrer"]
COMPANIES = ["Ironline Logistics","BlueRidge Carriers","Sunbelt Freight","NorthGate Transport","RapidHaul LLC",
             "Cedar Creek Trucking","SteelPath Logistics","Gulf Coast Freight","Summit Lane Carriers","RedOak Transport",
             "Horizon Haulers","Delta Road Lines","Pioneer Freight Co","Eagle Pass Logistics","Copperline Trucking"]
CITIES = [("Dallas","TX"),("Atlanta","GA"),("Chicago","IL"),("Phoenix","AZ"),("Memphis","TN"),
          ("Columbus","OH"),("Denver","CO"),("Charlotte","NC"),("Kansas City","MO"),("Indianapolis","IN"),
          ("Laredo","TX"),("Savannah","GA"),("Fresno","CA"),("Nashville","TN"),("Little Rock","AR")]
TRUCKS = ["Dry Van","Reefer","Flatbed","Step Deck","Tanker","Power Only","Hotshot","Box Truck"]
EQUIP = {"Dry Van":"53' Dry Van, swing doors","Reefer":"53' Reefer, Thermo King","Flatbed":"48' Flatbed, tarps",
         "Step Deck":"53' Step Deck","Tanker":"MC-307 Tanker","Power Only":"Day cab, ELD ready",
         "Hotshot":"40' Hotshot, gooseneck","Box Truck":"26' Box Truck, liftgate"}
ORIGINS = ["Dallas, TX","Atlanta, GA","Chicago, IL","Laredo, TX","Memphis, TN","Columbus, OH","Phoenix, AZ","Savannah, GA"]
DESTS = ["Denver, CO","Charlotte, NC","Kansas City, MO","Indianapolis, IN","Nashville, TN","Fresno, CA","Little Rock, AR","Miami, FL"]
BROKERS = ["TQL","C.H. Robinson","Coyote","XPO","Echo","Landstar","RXO","Uber Freight"]

def gen_phone(state_area):
    area = random.choice(["214","404","312","602","901","614","720","704","816","317","956","912","559","615","501"])
    return f"({area}) {random.randint(200,989)}-{random.randint(1000,9999)}"

def main():
    init_db()
    db = SessionLocal()
    if db.query(Carrier).count() > 0:
        print(f"Database already has {db.query(Carrier).count()} carriers — skipping seed.")
        db.close(); return

    carriers = []
    for i in range(48):
        first, last = random.choice(FIRST), random.choice(LAST)
        city, state = random.choice(CITIES)
        truck = random.choice(TRUCKS)
        phone = gen_phone(state)
        _, e164 = normalize_phone(phone)
        c = Carrier(
            driver_name=f"{first} {last}",
            company_name=random.choice(COMPANIES),
            phone=phone, phone_e164=e164,
            email=f"{first.lower()}.{last.lower()}@{random.choice(COMPANIES).split()[0].lower()}.com",
            mc_number=f"MC{random.randint(100000,999999)}",
            dot_number=f"{random.randint(1000000,3999999)}",
            truck_type=truck, equipment=EQUIP[truck],
            home_base_city=city, home_base_state=state,
            status="active" if random.random() > 0.12 else "inactive",
            availability=random.choices(["available","on_load","home_time","unavailable"], weights=[55,22,15,8])[0],
            rating=round(random.uniform(3.6, 5.0), 1),
            total_loads=random.randint(0, 84),
            notes=random.choice(["", "Prefers Southwest lanes.", "Needs 24h notice on pickup.", "Has own authority.", "Team drivers available."]),
            source="seed_demo",
            last_contacted_at=datetime.utcnow() - timedelta(days=random.randint(0, 40)) if random.random() > 0.3 else None,
        )
        v = heuristic_verify(phone)
        c.phone_status = v["phone_status"]
        c.phone_type = v["phone_type"]
        c.phone_carrier = v["phone_carrier"]
        c.answerability_score = v["answerability_score"]
        c.last_verified_at = datetime.utcnow() - timedelta(hours=random.randint(1, 200))
        # Sprinkle in some bad / risky numbers to make the verification realistic
        roll = random.random()
        if roll < 0.07:
            c.phone_status = "unverified"; c.answerability_score = 25
        elif roll < 0.12:
            c.phone_status = "disconnected_risk"; c.answerability_score = 5
        db.add(c)
        carriers.append(c)
    db.commit()

    # Loads
    for i in range(1, 19):
        origin, dest = random.choice(ORIGINS), random.choice(DESTS)
        miles = random.randint(280, 1850)
        rate = round(miles * random.uniform(1.85, 2.95), 0)
        status = random.choices(["available","assigned","in_transit","delivered"], weights=[45,20,20,15])[0]
        cid = None
        if status != "available":
            cid = random.choice(carriers).id
        db.add(Load(
            load_number=f"TA-{1000+i}",
            origin=origin, destination=dest,
            pickup_date=(datetime.utcnow() + timedelta(days=random.randint(0,5))).strftime("%Y-%m-%d"),
            delivery_date=(datetime.utcnow() + timedelta(days=random.randint(2,9))).strftime("%Y-%m-%d"),
            equipment=random.choice(TRUCKS), weight=f"{random.randint(8,44)}000 lbs",
            commodity=random.choice(["General freight","Produce","Auto parts","Paper rolls","Beverages","Steel coils"]),
            rate=rate, miles=miles, status=status, carrier_id=cid,
            broker=random.choice(BROKERS),
        ))
    db.commit()

    # Call logs
    for _ in range(60):
        c = random.choice(carriers)
        outcome = random.choices(["answered","voicemail","no_answer","busy","callback_requested","disconnected"],
                                 weights=[42,22,18,7,8,3])[0]
        db.add(CallLog(
            carrier_id=c.id, outcome=outcome, duration_sec=random.randint(20,420) if outcome == "answered" else 0,
            notes=random.choice(["", "Wants rate confirmation emailed.", "Booked backhaul.", "Call back after 4pm.", "Asked for reefer loads."]),
            called_at=datetime.utcnow() - timedelta(days=random.randint(0, 45), hours=random.randint(0,23)),
        ))
    db.commit()
    print(f"Seeded {len(carriers)} demo carriers, 18 loads, 60 call logs.")
    db.close()

if __name__ == "__main__":
    main()
