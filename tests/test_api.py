import io
import time

import pytest

# Numbers used throughout: 602-428-xxxx is a valid Phoenix, AZ exchange.
GOOD_PHONE = "(602) 428-3286"
OTHER_PHONE = "(614) 428-1234"


def make_carrier(client, **overrides):
    payload = {
        "driver_name": "Test Driver",
        "company_name": "QA Freight",
        "phone": GOOD_PHONE,
        "truck_type": "Reefer",
        "home_base_state": "AZ",
        "home_base_city": "Phoenix",
        "authority_status": "Y",
        "mcs150_date": "2026-06-01",
        "power_units": 1,
        "drivers": 1,
    }
    payload.update(overrides)
    r = client.post("/api/carriers", json=payload)
    assert r.status_code == 201, r.text
    return r.json()


# ---------------------------------------------------------------- app basics
def test_health_and_index(client):
    assert client.get("/health").json()["status"] == "ok"
    r = client.get("/")
    assert r.status_code == 200
    assert "TruckAuto" in r.text


def test_spa_fallback(client):
    r = client.get("/carriers")
    assert r.status_code == 200
    assert "TruckAuto" in r.text


def test_api_404_is_json(client):
    r = client.get("/api/does-not-exist")
    assert r.status_code == 404
    assert r.json()["detail"] == "Not found"


# ---------------------------------------------------------------- NANP engine
def test_nanp_valid_number():
    from app.services.nanp import analyze
    a = analyze(GOOD_PHONE)
    assert a.valid is True
    assert a.e164 == "+16024283286"
    assert a.npa == "602"
    assert a.region_state == "AZ"
    assert a.plausibility == 100
    assert a.issues == []


def test_nanp_rejects_fictional_range():
    from app.services.nanp import analyze
    a = analyze("(202) 555-0142")
    assert a.valid is True          # structurally well-formed NANP number
    assert a.plausibility == 0      # but blocked as fictional
    assert any("fictional" in i.lower() for i in a.issues)


def test_nanp_rejects_unassigned_exchange():
    from app.services.nanp import analyze
    a = analyze("(469) 123-4567")
    assert a.valid is False
    assert any("0 or 1" in i for i in a.issues)


def test_nanp_rejects_garbage():
    from app.services.nanp import analyze
    for bad in ("", "abc", "12345", "222-2222"):
        a = analyze(bad)
        assert a.valid is False, bad
        assert a.issues, bad


def test_nanp_flags_suspicious_patterns():
    from app.services.nanp import analyze
    assert analyze("(602) 428-0000").flags
    assert analyze("(602) 428-1234").flags


def test_nanp_line_classes():
    from app.services.nanp import analyze
    assert analyze("(800) 275-8777").line == "toll_free"
    assert analyze("(900) 555-1234").line == "premium"


def test_normalize_phone_variants():
    from app.services.phone_verification import normalize_phone
    assert normalize_phone("602-428-3286")[1] == "+16024283286"
    assert normalize_phone("16024283286")[1] == "+16024283286"
    assert normalize_phone("(602) 428-3286")[1] == "+16024283286"


# ---------------------------------------------------------------- risk engine
def _carrier(**kw):
    base = dict(home_base_state="AZ", authority_status="Y", mcs150_date="2026-06-01",
                power_units=1, drivers=1)
    base.update(kw)
    return base


def test_risk_healthy_carrier_is_callable():
    from app.services.nanp import analyze
    from app.services.risk import evaluate
    from datetime import datetime, timedelta
    r = evaluate(_carrier(last_verified_at=datetime.utcnow() - timedelta(days=10)),
                 analyze(GOOD_PHONE), {})
    assert r.tier == "callable"
    assert r.activation >= 70
    assert r.company_alive >= 90


def test_risk_revoked_authority_is_dead():
    from app.services.nanp import analyze
    from app.services.risk import evaluate
    from datetime import datetime, timedelta
    r = evaluate(_carrier(authority_status="X", oos_date="2023-04-01",
                          mcs150_date="2021-02-01",
                          last_verified_at=datetime.utcnow() - timedelta(days=1500)),
                 analyze(GOOD_PHONE), {})
    assert r.tier == "dead"
    assert r.activation < 20
    assert r.company_alive < 20
    assert any("revoked" in f.detail.lower() or "out of service" in f.detail.lower()
               for f in r.factors)


def test_risk_inactive_authority_is_not_callable():
    from app.services.nanp import analyze
    from app.services.risk import evaluate
    r = evaluate(_carrier(authority_status="N"), analyze(GOOD_PHONE), {})
    assert r.tier in ("stale", "dead")
    assert r.company_alive < 60


def test_risk_stale_census_penalised():
    from app.services.nanp import analyze
    from app.services.risk import evaluate
    fresh = evaluate(_carrier(mcs150_date="2026-06-01"), analyze(GOOD_PHONE), {})
    stale = evaluate(_carrier(mcs150_date="2020-01-01"), analyze(GOOD_PHONE), {})
    assert stale.company_alive < fresh.company_alive


def test_risk_number_age_decay():
    """An old, never-reconfirmed number should score below a fresh one."""
    from app.services.nanp import analyze
    from app.services.risk import evaluate
    from datetime import datetime, timedelta
    a = analyze(GOOD_PHONE)
    fresh = evaluate(_carrier(last_verified_at=datetime.utcnow()), a, {})
    old = evaluate(_carrier(last_verified_at=datetime.utcnow() - timedelta(days=1600)), a, {})
    assert old.activation < fresh.activation


def test_risk_fictional_number_scores_zero():
    from app.services.nanp import analyze
    from app.services.risk import evaluate
    r = evaluate(_carrier(), analyze("(202) 555-0142"), {})
    assert r.activation == 0
    assert r.tier == "dead"


def test_risk_shared_number_penalised():
    from app.services.nanp import analyze
    from app.services.risk import evaluate
    a = analyze(GOOD_PHONE)
    alone = evaluate(_carrier(), a, {"shared_number_count": 0})
    shared = evaluate(_carrier(), a, {"shared_number_count": 4})
    assert shared.activation < alone.activation


def test_risk_area_code_mismatch_penalised():
    from app.services.nanp import analyze
    from app.services.risk import evaluate
    a = analyze(GOOD_PHONE)  # Arizona area code
    match = evaluate(_carrier(home_base_state="AZ"), a, {})
    mismatch = evaluate(_carrier(home_base_state="OH"), a, {})
    assert mismatch.activation < match.activation


def test_risk_call_history_drives_score():
    from app.services.nanp import analyze
    from app.services.risk import evaluate
    a = analyze(GOOD_PHONE)
    good = evaluate(_carrier(), a, {"calls": 6, "answered": 5, "voicemail": 1})
    bad = evaluate(_carrier(), a, {"calls": 6, "answered": 0, "voicemail": 6})
    assert good.answerability > bad.answerability


def test_risk_disconnected_report_kills_number():
    from app.services.nanp import analyze
    from app.services.risk import evaluate
    r = evaluate(_carrier(), analyze(GOOD_PHONE), {"calls": 2, "disconnected": 1})
    assert r.activation < 50
    assert r.tier == "dead"


def test_risk_always_explains_itself():
    from app.services.nanp import analyze
    from app.services.risk import evaluate
    r = evaluate(_carrier(), analyze(GOOD_PHONE), {})
    assert r.factors
    assert all(f.label and f.detail for f in r.factors)
    assert 0 <= r.answerability <= 100
    assert 0 <= r.activation <= 100


# ---------------------------------------------------------------- carriers API
def test_create_carrier_scores_immediately(client):
    c = make_carrier(client)
    assert c["phone_e164"] == "+16024283286"
    assert c["risk_tier"] in ("callable", "caution", "stale", "dead")
    assert c["activation_probability"] > 0
    assert c["phone_type"]


def test_invalid_phone_flagged(client):
    c = make_carrier(client, phone="12345")
    assert c["phone_status"] == "invalid"
    assert c["activation_probability"] == 0


def test_fictional_number_rejected(client):
    c = make_carrier(client, phone="(202) 555-0142")
    assert c["phone_status"] == "invalid"
    assert c["risk_tier"] == "dead"


def test_carrier_risk_endpoint(client):
    c = make_carrier(client)
    r = client.get(f"/api/carriers/{c['id']}/risk")
    assert r.status_code == 200
    body = r.json()
    assert "risk" in body and "phone_analysis" in body
    assert body["risk"]["factors"]
    assert body["phone_analysis"]["e164"] == "+16024283286"


def test_update_and_delete_carrier(client):
    c = make_carrier(client)
    r = client.put(f"/api/carriers/{c['id']}", json={"availability": "on_load", "notes": "updated"})
    assert r.status_code == 200
    assert r.json()["availability"] == "on_load"
    assert client.delete(f"/api/carriers/{c['id']}").json()["ok"] is True
    assert client.get(f"/api/carriers/{c['id']}").status_code == 404


def test_verify_endpoint(client):
    c = make_carrier(client)
    r = client.post(f"/api/carriers/{c['id']}/verify")
    assert r.status_code == 200
    body = r.json()
    assert body["phone_e164"] == "+16024283286"
    assert body["risk_tier"] in ("callable", "caution", "stale", "dead")
    assert body["source"] == "offline"


def test_rescore_endpoint(client):
    make_carrier(client)
    r = client.post("/api/carriers/verify-batch")
    assert r.status_code == 200
    assert r.json()["scored"] == 1


def test_carrier_filters(client):
    make_carrier(client, driver_name="Alpha Reefer", truck_type="Reefer", home_base_state="AZ")
    make_carrier(client, driver_name="Beta Flatbed", truck_type="Flatbed", home_base_state="OH",
                 phone=OTHER_PHONE)

    r = client.get("/api/carriers?truck_type=Reefer").json()
    assert all(x["truck_type"] == "Reefer" for x in r)

    r = client.get("/api/carriers?q=Alpha").json()
    assert len(r) == 1 and r[0]["driver_name"] == "Alpha Reefer"

    r = client.get("/api/carriers?state=OH").json()
    assert all(x["home_base_state"] == "OH" for x in r)

    r = client.get("/api/carriers?risk_tier=dead").json()
    assert all(x["risk_tier"] == "dead" for x in r)


def test_csv_import_dedupes(client):
    csv = (
        "driver,company,phone,dot_number,mc_number,truck_type,state\n"
        "Jamie Ruiz,Southline LLC,(469) 428-1234,1234567,MC998877,Flatbed,TX\n"
        "Jamie Ruiz,Southline LLC,(469) 428-1234,1234567,MC998877,Flatbed,TX\n"
        ",NoName Co,(214) 428-4321,,,Dry Van,TN\n"
    )
    files = {"file": ("carriers.csv", io.BytesIO(csv.encode()), "text/csv")}
    r = client.post("/api/carriers/import", files=files)
    assert r.status_code == 200
    body = r.json()
    assert body["total"] == 3
    assert body["created"] == 2
    assert body["skipped_duplicates"] == 1

    # imported rows are scored immediately
    rows = client.get("/api/carriers").json()
    assert len(rows) == 2
    assert all(x["risk_tier"] != "unknown" for x in rows)


def test_export_csv(client):
    make_carrier(client)
    r = client.get("/api/carriers/export.csv")
    assert r.status_code == 200
    assert "activation_probability" in r.text
    assert "Test Driver" in r.text


# ---------------------------------------------------------------- loads
def test_load_lifecycle_and_assignment(client):
    c = make_carrier(client, availability="available")
    r = client.post("/api/loads", json={
        "load_number": "TA-9001", "origin": "Dallas, TX", "destination": "Denver, CO",
        "rate": 2100, "miles": 880, "equipment": "Reefer",
    })
    assert r.status_code == 201
    load = r.json()
    assert load["status"] == "available"
    assert client.post("/api/loads", json={"load_number": "TA-9001"}).status_code == 400

    r = client.put(f"/api/loads/{load['id']}", json={"carrier_id": c["id"]})
    assert r.json()["status"] == "assigned"

    carrier = client.get(f"/api/carriers/{c['id']}").json()
    assert carrier["availability"] == "on_load"
    assert carrier["total_loads"] == 1

    client.put(f"/api/loads/{load['id']}", json={"status": "delivered"})
    carrier = client.get(f"/api/carriers/{c['id']}").json()
    assert carrier["availability"] == "available"


def test_reassignment_does_not_double_count(client):
    a = make_carrier(client, driver_name="A Driver")
    b = make_carrier(client, driver_name="B Driver", phone=OTHER_PHONE)
    load = client.post("/api/loads", json={"load_number": "TA-9002"}).json()

    client.put(f"/api/loads/{load['id']}", json={"carrier_id": a["id"]})
    client.put(f"/api/loads/{load['id']}", json={"carrier_id": b["id"]})

    a1 = client.get(f"/api/carriers/{a['id']}").json()
    b1 = client.get(f"/api/carriers/{b['id']}").json()
    assert a1["total_loads"] == 1
    assert b1["total_loads"] == 1
    assert a1["availability"] == "available"
    assert b1["availability"] == "on_load"


def test_match_endpoint(client):
    make_carrier(client, driver_name="Reefer Only", truck_type="Reefer", availability="available")
    make_carrier(client, driver_name="Van Only", truck_type="Dry Van", phone=OTHER_PHONE)
    r = client.get("/api/loads/match?equipment=Reefer").json()
    assert all(x["truck_type"] == "Reefer" for x in r)


# ---------------------------------------------------------------- calls
def test_call_logging_updates_carrier_health(client):
    c = make_carrier(client)
    before = c["answerability_score"]

    r = client.post("/api/calls", json={"carrier_id": c["id"], "outcome": "answered", "notes": "booked"})
    assert r.status_code == 201
    after = client.get(f"/api/carriers/{c['id']}").json()
    assert after["answerability_score"] >= before
    assert after["last_contacted_at"] is not None

    client.post("/api/calls", json={"carrier_id": c["id"], "outcome": "disconnected"})
    dead = client.get(f"/api/carriers/{c['id']}").json()
    assert dead["risk_tier"] == "dead"
    assert dead["activation_probability"] < 50


def test_call_on_missing_carrier(client):
    assert client.post("/api/calls", json={"carrier_id": 9999, "outcome": "answered"}).status_code == 404


# ---------------------------------------------------------------- dashboard
def test_dashboard_stats_and_rates(client):
    c = make_carrier(client)
    client.post("/api/calls", json={"carrier_id": c["id"], "outcome": "answered"})
    client.post("/api/calls", json={"carrier_id": c["id"], "outcome": "voicemail"})

    s = client.get("/api/dashboard/stats").json()
    assert s["total_carriers"] == 1
    assert s["total_calls"] == 2
    assert s["answer_rate"] == 50.0
    assert s["voicemail_rate"] == 50.0
    assert "avg_activation" in s

    assert len(client.get("/api/dashboard/top-carriers").json()) == 1
    assert len(client.get("/api/dashboard/recent-calls").json()) == 2
    assert "tiers" in client.get("/api/dashboard/risk-breakdown").json()


# ---------------------------------------------------------------- harvest
def test_providers_listed(client):
    r = client.get("/api/fetch/providers")
    assert r.status_code == 200
    names = {p["name"] for p in r.json()}
    assert {"fmcsa", "census_csv", "simulated"} <= names
    sim = [p for p in r.json() if p["name"] == "simulated"][0]
    assert sim["available"] is True


def test_simulated_harvest_creates_carriers(client):
    before = client.get("/api/dashboard/stats").json()["total_carriers"]
    r = client.post("/api/fetch/jobs", json={
        "provider": "simulated", "target_count": 12,
        "states": ["TX"], "delay_seconds": 0.001,
    })
    assert r.status_code == 201
    job = r.json()
    assert job["status"] in ("queued", "running")

    for _ in range(60):
        state = client.get(f"/api/fetch/jobs/{job['id']}").json()
        if not state["running"] and state["status"] in ("done", "stopped", "error"):
            break
        time.sleep(0.2)

    final = client.get(f"/api/fetch/jobs/{job['id']}").json()
    assert final["status"] == "done", final
    assert final["created_count"] == 12
    after = client.get("/api/dashboard/stats").json()["total_carriers"]
    assert after == before + 12

    # every harvested row carries provenance and a score
    rows = client.get("/api/carriers?source=simulated").json()
    assert rows
    assert all(x["source"] == "simulated" for x in rows)
    assert all(x["risk_tier"] != "unknown" for x in rows)


def test_harvest_stop(client):
    r = client.post("/api/fetch/jobs", json={
        "provider": "simulated", "target_count": None, "continuous": True, "delay_seconds": 0.001,
    })
    job = r.json()
    time.sleep(0.4)
    client.post(f"/api/fetch/jobs/{job['id']}/stop")
    for _ in range(40):
        state = client.get(f"/api/fetch/jobs/{job['id']}").json()
        if not state["running"]:
            break
        time.sleep(0.2)
    final = client.get(f"/api/fetch/jobs/{job['id']}").json()
    assert final["running"] is False
    assert final["status"] in ("stopped", "done")


def test_refresh_mode_rescores(client):
    make_carrier(client)
    r = client.post("/api/fetch/jobs", json={"provider": "simulated", "mode": "refresh"})
    job = r.json()
    for _ in range(50):
        state = client.get(f"/api/fetch/jobs/{job['id']}").json()
        if not state["running"]:
            break
        time.sleep(0.2)
    final = client.get(f"/api/fetch/jobs/{job['id']}").json()
    assert final["status"] == "done"
    assert final["updated_count"] >= 1


def test_rescore_endpoint_harvest(client):
    make_carrier(client)
    r = client.post("/api/fetch/rescore")
    assert r.json()["scored"] == 1


def test_harvest_stats(client):
    make_carrier(client)
    s = client.get("/api/fetch/stats").json()
    assert s["total"] == 1
    assert "tiers" in s and "sources" in s


# ---------------------------------------------------------------- settings
def test_settings(client):
    s = client.get("/api/settings").json()
    assert "fmcsa_key_set" in s
    assert "census_dir" in s
    assert client.put("/api/settings", json={"company_name": "Acme"}).json()["ok"] is True
    assert client.get("/api/settings").json()["company_name"] == "Acme"


def test_stale_contacts(client):
    c = make_carrier(client)
    r = client.get("/api/calls/stale?days=0").json()
    assert any(x["id"] == c["id"] for x in r)
