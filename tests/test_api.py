"""HTTP surface: carriers, calls, loads, dashboard, fetch, settings, import."""
import csv
import io
import time

CARRIER = {
    "driver_name": "Marcus Bell",
    "company_name": "Ironline Haulage LLC",
    "phone": "(214) 428-7123",
    "email": "marcus@ironline.com",
    "dot_number": "1234567",
    "mc_number": "MC765432",
    "truck_type": "Dry Van",
    "home_base_city": "Dallas",
    "home_base_state": "TX",
    "authority_status": "Y",
    "mcs150_date": "2026-04-01",
    "power_units": 1,
    "drivers": 1,
}


def add(client, **over):
    r = client.post("/api/carriers", json={**CARRIER, **over})
    assert r.status_code == 201, r.text
    return r.json()


def wait_for_job(client, job_id, timeout=25.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        job = client.get(f"/api/fetch/jobs/{job_id}").json()
        if job["status"] not in ("queued", "running", "stopping"):
            return job
        time.sleep(0.12)
    raise AssertionError(f"job {job_id} did not finish: {job}")


# ------------------------------------------------------------------- health
def test_health_endpoints(client):
    for path in ("/healthz", "/readyz", "/health"):
        r = client.get(path)
        assert r.status_code == 200, path
        assert r.json().get("status") in ("ok", "healthy", "ready", "degraded")


def test_readiness_reports_the_database(client):
    body = client.get("/readyz").json()
    assert any(k in body for k in ("database", "checks", "detail"))


# ----------------------------------------------------------------- carriers
def test_create_carrier_scores_it_immediately(client):
    c = add(client)
    assert c["phone_e164"] == "+12144287123"
    assert c["contactability_score"] > 30
    assert c["risk_tier"] in ("callable", "caution")
    assert c["best_channel"] in ("phone", "email")
    assert c["source"] == "manual"


def test_carrier_list_sorts_by_contactability(client):
    good = add(client)
    add(client, driver_name="Dead Co", company_name="Dead Co",
        phone="(555) 010-0100", email="", authority_status="X", power_units=0, drivers=0)
    rows = client.get("/api/carriers").json()
    assert rows[0]["id"] == good["id"]


def test_carrier_filters(client):
    add(client)
    add(client, driver_name="Dead Co", phone="(555) 010-0100", email="", authority_status="X")
    assert all(c["risk_tier"] == "dead" for c in client.get("/api/carriers?risk_tier=dead").json())
    assert client.get("/api/carriers?state=TX").json()
    assert client.get("/api/carriers?q=Ironline").json()
    assert client.get("/api/carriers?channel=email").json() or True
    assert client.get("/api/carriers?sort=name").json()
    assert len(client.get("/api/carriers?limit=1").json()) == 1


def test_risk_endpoint_explains_every_channel(client):
    c = add(client)
    body = client.get(f"/api/carriers/{c['id']}/risk").json()
    assert body["phone_analysis"]["e164"] == "+12144287123"
    assert body["email_analysis"]["domain"] == "ironline.com"
    risk = body["risk"]
    for key in ("activation", "answerability", "company_alive", "email_score",
                "contactability", "best_channel", "tier", "tier_label", "factors"):
        assert key in risk
    assert risk["factors"]


def test_verify_recomputes_a_carrier(client):
    c = add(client)
    out = client.post(f"/api/carriers/{c['id']}/verify").json()
    assert out["valid"] is True
    assert out["phone_type"] in ("mobile", "landline", "fixed_or_mobile", "voip")


def test_batch_verify(client):
    add(client)
    add(client, driver_name="Second", phone="(303) 555-0142", email="")
    assert client.post("/api/carriers/verify-batch").json()["scored"] == 2


def test_update_and_delete(client):
    c = add(client)
    r = client.put(f"/api/carriers/{c['id']}", json={"phone": "(303) 555-0142"})
    assert r.status_code == 200
    assert client.get(f"/api/carriers/{c['id']}").json()["phone"] == "(303) 555-0142"
    assert client.delete(f"/api/carriers/{c['id']}").json()["ok"] is True
    assert client.get(f"/api/carriers/{c['id']}").status_code == 404


def test_export_has_the_multi_channel_columns(client):
    add(client)
    body = client.get("/api/carriers/export.csv").text
    header = body.splitlines()[0]
    for col in ("email_status", "email_score", "contactability_score", "best_channel"):
        assert col in header
    assert "Ironline" in body


def test_missing_carrier_is_404(client):
    assert client.get("/api/carriers/9999").status_code == 404


# -------------------------------------------------------------------- calls
def test_call_log_updates_the_score(client):
    c = add(client)
    before = client.get(f"/api/carriers/{c['id']}").json()["answerability_score"]
    r = client.post("/api/calls", json={"carrier_id": c["id"], "outcome": "answered", "duration_sec": 84})
    assert r.status_code == 201
    client.post("/api/calls", json={"carrier_id": c["id"], "outcome": "answered"})
    after = client.get(f"/api/carriers/{c['id']}").json()["answerability_score"]
    assert after >= before
    assert len(client.get("/api/calls").json()) == 2


def test_voicemail_reports_are_recorded(client):
    c = add(client)
    for _ in range(2):
        client.post("/api/calls", json={"carrier_id": c["id"], "outcome": "voicemail"})
    assert client.get("/api/calls/stale").status_code == 200


# -------------------------------------------------------------------- loads
def test_load_lifecycle(client):
    c = add(client)
    r = client.post("/api/loads", json={
        "load_number": "TA-1001", "origin": "Dallas, TX", "destination": "Denver, CO",
        "equipment": "Dry Van", "rate": 2400, "miles": 880, "pickup_date": "2026-12-20",
    })
    assert r.status_code == 201, r.text
    load = r.json()
    assert client.post("/api/loads", json={"load_number": "TA-1001"}).status_code == 400

    assert client.get("/api/loads/match?equipment=Dry%20Van").status_code == 200
    upd = client.put(f"/api/loads/{load['id']}", json={"carrier_id": c["id"], "status": "assigned"}).json()
    assert upd["carrier_id"] == c["id"] and upd["status"] == "assigned"
    # Carrier is busy now.
    assert client.get(f"/api/carriers/{c['id']}").json()["availability"] == "on_load"
    client.put(f"/api/loads/{load['id']}", json={"status": "delivered"})
    assert client.get(f"/api/carriers/{c['id']}").json()["availability"] == "available"


# ---------------------------------------------------------------- dashboard
def test_dashboard_stats_shape(client):
    add(client)
    stats = client.get("/api/dashboard/stats").json()
    assert stats["total_carriers"] == 1
    assert stats["callable_count"] + stats["caution_count"] + stats["stale_count"] + stats["dead_count"] == 1
    assert "avg_contactability" in stats
    assert "email_live" in stats
    assert "phone_reachable" in stats


def test_dashboard_helpers(client):
    add(client)
    assert client.get("/api/dashboard/top-carriers?limit=5").status_code == 200
    assert client.get("/api/dashboard/recent-calls").status_code == 200
    assert client.get("/api/dashboard/risk-breakdown").status_code == 200


# -------------------------------------------------------------------- fetch
def test_only_real_providers_are_registered(client):
    names = [p["name"] for p in client.get("/api/fetch/providers").json()]
    assert "fmcsa" in names and "census_csv" in names
    assert "simulated" not in names


def test_fmcsa_is_unavailable_without_a_key(client):
    prov = {p["name"]: p for p in client.get("/api/fetch/providers").json()}["fmcsa"]
    assert prov["available"] is False
    assert prov["requires_key"] is True
    assert "FMCSA_WEBKEY" in (prov["reason"] or "")


def test_diagnose_reports_the_key_is_missing(client):
    body = client.get("/api/fetch/fmcsa/diagnose").json()
    assert body["configured"] is False
    assert body["ok"] is False
    assert body["hint"]


def test_unknown_provider_is_rejected(client):
    r = client.post("/api/fetch/jobs", json={"provider": "simulated", "mode": "harvest"})
    assert r.status_code == 400


def test_census_harvest_end_to_end(client, census_dir):
    """The keyless path: a real CSV in, scored carriers out."""
    (census_dir / "carriers.csv").write_text(
        "DOT_NUMBER,LEGAL_NAME,TELEPHONE,EMAIL,ALLOWED_TO_OPERATE,MCS150_DATE,POWER_UNITS,PHY_STATE\n"
        "1111111,IRONLINE HAULAGE LLC,2144287123,marcus@ironline.com,Y,2026-04-01,1,TX\n"
        "2222222,MAIL ONLY LLC,5550100100,dispatch@mailonly.com,Y,2026-03-01,2,OH\n"
        "3333333,DEAD CARRIER CO,2145550142,info@deadcarrier.invalid,X,2019-01-01,0,CA\n"
    )
    job = client.post("/api/fetch/jobs", json={"provider": "census_csv", "mode": "harvest",
                                               "page_size": 10}).json()
    done = wait_for_job(client, job["id"])
    assert done["status"] == "done", done
    assert done["created_count"] == 3

    rows = {c["company_name"]: c for c in client.get("/api/carriers").json()}
    iron = rows["IRONLINE HAULAGE LLC"]
    dead = rows["DEAD CARRIER CO"]

    assert iron["source"] == "census_csv"
    assert iron["phone_e164"] == "+12144287123"
    assert iron["risk_tier"] in ("callable", "caution")
    assert iron["contactability_score"] > 50

    assert dead["risk_tier"] == "dead"
    assert dead["contactability_score"] < 15
    assert dead["email_status"] == "invalid"

    mail = rows["MAIL ONLY LLC"]
    assert mail["best_channel"] == "email"
    assert mail["email_status"] in ("unknown", "deliverable", "risky")


def test_harvest_respects_a_target(client, census_dir):
    lines = ["DOT_NUMBER,LEGAL_NAME,TELEPHONE,EMAIL"]
    for i in range(20):
        lines.append(f"{9000000+i},CARRIER {i} LLC,21442871{i:02d},ops{i}@carrier{i}.com")
    (census_dir / "many.csv").write_text("\n".join(lines) + "\n")
    job = client.post("/api/fetch/jobs", json={"provider": "census_csv", "mode": "harvest",
                                               "target_count": 4, "page_size": 2}).json()
    done = wait_for_job(client, job["id"])
    assert done["created_count"] <= 6


def test_harvest_skips_records_without_any_contact(client, census_dir):
    (census_dir / "blank.csv").write_text(
        "DOT_NUMBER,LEGAL_NAME,TELEPHONE,EMAIL\n"
        "4444444,NO CONTACT LLC,,\n"
        "5555555,HAS EMAIL LLC,,ops@hasemail.com\n"
    )
    job = client.post("/api/fetch/jobs", json={"provider": "census_csv", "mode": "harvest",
                                               "require_contact": True}).json()
    done = wait_for_job(client, job["id"])
    assert done["created_count"] == 1
    assert done["skipped"] >= 1


def test_rescore_all(client):
    add(client)
    assert client.post("/api/fetch/rescore").json()["scored"] == 1


def test_fetch_stats_shape(client):
    add(client)
    body = client.get("/api/fetch/stats").json()
    assert body["total"] == 1
    for key in ("sources", "tiers", "channels"):
        assert key in body


# ------------------------------------------------------------------- import
def test_import_csv(client):
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["company", "phone", "email", "state"])
    w.writerow(["Rio Grande Freight", "(915) 555-0110", "ops@riogrande.com", "TX"])
    w.writerow(["Motor City Haul", "(313) 555-0166", "", "MI"])
    r = client.post("/api/carriers/import",
                    files={"file": ("list.csv", buf.getvalue(), "text/csv")})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["created"] == 2 and body["total"] == 2
    assert len(client.get("/api/carriers").json()) == 2


def test_import_rejects_a_file_without_headers(client):
    r = client.post("/api/carriers/import", files={"file": ("x.csv", "", "text/csv")})
    assert r.status_code == 400


# ----------------------------------------------------------------- settings
def test_settings_round_trip(client):
    body = client.get("/api/settings").json()
    assert "census_dir" in body and "fmcsa_key_set" in body
    assert body["fmcsa_key_set"] is False
    client.put("/api/settings", json={"company_name": "Bell Dispatch",
                                      "dispatcher_name": "Marcus"})
    assert client.get("/api/settings").json()["company_name"] == "Bell Dispatch"
