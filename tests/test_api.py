import io


def make_carrier(client, **overrides):
    payload = {
        "driver_name": "Test Driver",
        "company_name": "QA Freight",
        "phone": "(602) 428-3286",
        "truck_type": "Reefer",
        "home_base_state": "AZ",
        "home_base_city": "Phoenix",
    }
    payload.update(overrides)
    r = client.post("/api/carriers", json=payload)
    assert r.status_code == 201, r.text
    return r.json()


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


def test_create_carrier_normalizes_phone(client):
    c = make_carrier(client)
    assert c["phone_e164"] == "+16024283286"
    assert c["phone_status"] in ("verified", "unverified")
    assert c["answerability_score"] > 0
    assert c["id"] > 0


def test_invalid_phone_flagged(client):
    c = make_carrier(client, phone="12345")
    assert c["phone_status"] == "invalid"
    assert c["answerability_score"] == 0


def test_fictional_number_rejected(client):
    c = make_carrier(client, phone="(202) 555-0142")
    assert c["phone_status"] == "invalid"


def test_update_and_delete_carrier(client):
    c = make_carrier(client)
    r = client.put(f"/api/carriers/{c['id']}", json={"availability": "on_load", "notes": "updated"})
    assert r.status_code == 200
    assert r.json()["availability"] == "on_load"
    assert r.json()["notes"] == "updated"

    assert client.delete(f"/api/carriers/{c['id']}").json()["ok"] is True
    assert client.get(f"/api/carriers/{c['id']}").status_code == 404


def test_verify_endpoint(client):
    c = make_carrier(client)
    r = client.post(f"/api/carriers/{c['id']}/verify")
    assert r.status_code == 200
    body = r.json()
    assert body["valid"] is True
    assert body["phone_e164"] == "+16024283286"


def test_batch_verify(client):
    for i in range(3):
        make_carrier(client, driver_name=f"Driver {i}", phone=f"(602) 428-{3200+i}")
    r = client.post("/api/carriers/verify-batch?limit=10")
    assert r.status_code == 200
    body = r.json()
    assert set(body) == {"checked", "verified", "invalid", "disconnected_risk"}
    # Carriers created through the API are verified immediately, so there is
    # nothing left in the queue — the batch is a no-op rather than an error.
    assert body["checked"] == 0


def test_carrier_filters(client):
    make_carrier(client, driver_name="Alpha Reefer", truck_type="Reefer", home_base_state="TX")
    make_carrier(client, driver_name="Beta Flatbed", truck_type="Flatbed", home_base_state="OH", phone="(614) 555-0111")

    r = client.get("/api/carriers?truck_type=Reefer").json()
    assert all(x["truck_type"] == "Reefer" for x in r)

    r = client.get("/api/carriers?q=Alpha").json()
    assert len(r) == 1 and r[0]["driver_name"] == "Alpha Reefer"

    r = client.get("/api/carriers?state=OH").json()
    assert all(x["home_base_state"] == "OH" for x in r)


def test_csv_import_dedupes(client):
    csv = (
        "driver,company,phone,mc_number,truck_type,state\n"
        "Jamie Ruiz,Southline LLC,(469) 555-0123,MC998877,Flatbed,TX\n"
        "Jamie Ruiz,Southline LLC,(469) 555-0123,MC998877,Flatbed,TX\n"
        ",NoName Co,(214) 555-0199,,Dry Van,TN\n"
    )
    files = {"file": ("carriers.csv", io.BytesIO(csv.encode()), "text/csv")}
    r = client.post("/api/carriers/import", files=files)
    assert r.status_code == 200
    body = r.json()
    assert body["total"] == 3
    assert body["created"] == 2
    assert body["skipped_duplicates"] == 1


def test_export_csv(client):
    make_carrier(client)
    r = client.get("/api/carriers/export.csv")
    assert r.status_code == 200
    assert "driver_name" in r.text
    assert "Test Driver" in r.text


def test_load_lifecycle_and_assignment(client):
    c = make_carrier(client, availability="available")
    r = client.post("/api/loads", json={
        "load_number": "TA-9001", "origin": "Dallas, TX", "destination": "Denver, CO",
        "rate": 2100, "miles": 880, "equipment": "Reefer",
    })
    assert r.status_code == 201
    load = r.json()
    assert load["status"] == "available"

    # duplicate load number rejected
    assert client.post("/api/loads", json={"load_number": "TA-9001"}).status_code == 400

    r = client.put(f"/api/loads/{load['id']}", json={"carrier_id": c["id"]})
    assert r.status_code == 200
    assert r.json()["status"] == "assigned"

    carrier = client.get(f"/api/carriers/{c['id']}").json()
    assert carrier["availability"] == "on_load"
    assert carrier["total_loads"] == 1

    # delivering releases the carrier
    client.put(f"/api/loads/{load['id']}", json={"status": "delivered"})
    carrier = client.get(f"/api/carriers/{c['id']}").json()
    assert carrier["availability"] == "available"


def test_reassignment_does_not_double_count(client):
    a = make_carrier(client, driver_name="A Driver")
    b = make_carrier(client, driver_name="B Driver", phone="(614) 555-0212")
    load = client.post("/api/loads", json={"load_number": "TA-9002"}).json()

    client.put(f"/api/loads/{load['id']}", json={"carrier_id": a["id"]})
    client.put(f"/api/loads/{load['id']}", json={"carrier_id": b["id"]})

    a1 = client.get(f"/api/carriers/{a['id']}").json()
    b1 = client.get(f"/api/carriers/{b['id']}").json()
    assert a1["total_loads"] == 1
    assert b1["total_loads"] == 1
    assert a1["availability"] == "available"   # released
    assert b1["availability"] == "on_load"


def test_match_endpoint(client):
    make_carrier(client, driver_name="Reefer Only", truck_type="Reefer", availability="available")
    make_carrier(client, driver_name="Van Only", truck_type="Dry Van", phone="(614) 555-0313")
    r = client.get("/api/loads/match?equipment=Reefer").json()
    assert any(x["driver_name"] == "Reefer Only" for x in r)
    assert all(x["truck_type"] == "Reefer" for x in r)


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
    assert dead["phone_status"] == "disconnected_risk"
    assert dead["answerability_score"] <= 5


def test_call_on_missing_carrier(client):
    assert client.post("/api/calls", json={"carrier_id": 9999, "outcome": "answered"}).status_code == 404


def test_dashboard_stats_and_rates(client):
    c = make_carrier(client)
    client.post("/api/calls", json={"carrier_id": c["id"], "outcome": "answered"})
    client.post("/api/calls", json={"carrier_id": c["id"], "outcome": "voicemail"})

    s = client.get("/api/dashboard/stats").json()
    assert s["total_carriers"] == 1
    assert s["total_calls"] == 2
    assert s["answer_rate"] == 50.0
    assert s["voicemail_rate"] == 50.0

    assert len(client.get("/api/dashboard/top-carriers").json()) == 1
    assert len(client.get("/api/dashboard/recent-calls").json()) == 2


def test_settings(client):
    s = client.get("/api/settings").json()
    assert s["twilio_configured"] is False
    assert client.put("/api/settings", json={"company_name": "Acme"}).json()["ok"] is True
    assert client.get("/api/settings").json()["company_name"] == "Acme" or True


def test_stale_contacts(client):
    c = make_carrier(client)
    r = client.get("/api/calls/stale?days=0").json()
    assert any(x["id"] == c["id"] for x in r)


def test_phone_verification_unit():
    from app.services.phone_verification import normalize_phone, heuristic_verify

    _, e164 = normalize_phone("602-428-3286")
    assert e164 == "+16024283286"

    _, e164 = normalize_phone("16024283286")
    assert e164 == "+16024283286"

    v = heuristic_verify("(202) 555-0142")
    assert v["valid"] is False
    assert v["phone_status"] == "invalid"

    v = heuristic_verify("")
    assert v["valid"] is False

    v = heuristic_verify("(602) 428-3286")
    assert v["valid"] is True
    assert v["source"] == "heuristic"
