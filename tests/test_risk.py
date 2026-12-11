"""Contactability engine — the causal model that decides who is worth calling."""
from datetime import date, timedelta

from app.services.nanp import analyze as analyze_phone
from app.services.email_verify import analyze as analyze_email
from app.services.risk import evaluate, apply, TIERS


def carrier(**kw):
    base = dict(
        driver_name="Marcus Bell", company_name="Ironline Haulage LLC",
        phone="(214) 428-7123", authority_status="Y",
        mcs150_date=(date.today() - timedelta(days=120)).isoformat(),
        oos_date="", power_units=1, drivers=1, email="",
    )
    base.update(kw)
    return base


def score(**kw):
    c = carrier(**kw)
    return evaluate(c, analyze_phone(c["phone"]),
                    {"calls": 0, "answered": 0, "voicemail": 0,
                     "disconnected": 0, "shared_number_count": kw.pop("shared", 1) if "shared" in kw else 1},
                    email=analyze_email(c["email"]) if c["email"] else None)


def test_healthy_single_truck_mobile_is_contactable():
    r = score()
    assert r.tier in ("callable", "caution")
    assert r.contactability >= 40
    assert r.best_channel == "phone"


def test_revoked_authority_kills_the_company_score():
    r = score(authority_status="X")
    assert r.company_alive < 40
    assert r.tier in ("dead", "stale")


def test_out_of_service_date_is_fatal():
    r = score(oos_date=(date.today() - timedelta(days=30)).isoformat())
    assert r.company_alive < 30


def test_stale_mcs150_decays_the_company():
    fresh = score(mcs150_date=(date.today() - timedelta(days=90)).isoformat())
    stale = score(mcs150_date=(date.today() - timedelta(days=365 * 5)).isoformat())
    assert stale.company_alive < fresh.company_alive


def test_structurally_impossible_number_is_dead():
    r = score(phone="(555) 010-0100")
    assert r.tier == "dead"
    assert r.contactability < 15


def test_landline_is_still_a_valid_contact_route():
    """The user explicitly accepts landlines."""
    r = score(phone="(212) 555-1234")
    assert analyze_phone("(212) 555-1234").line in ("landline", "fixed_or_mobile", "mobile")
    assert r.answerability > 0


def test_toll_free_scores_below_a_direct_line():
    direct = score(phone="(214) 428-7123")
    toll = score(phone="(800) 555-0199")
    assert toll.answerability < direct.answerability


def test_repeated_voicemail_lowers_answerability():
    c = carrier()
    base = evaluate(c, analyze_phone(c["phone"]), {"calls": 0, "answered": 0, "voicemail": 0,
                                                   "disconnected": 0, "shared_number_count": 1})
    worse = evaluate(c, analyze_phone(c["phone"]), {"calls": 4, "answered": 0, "voicemail": 4,
                                                    "disconnected": 0, "shared_number_count": 1})
    assert worse.answerability < base.answerability


def test_answered_calls_raise_answerability():
    c = carrier()
    base = evaluate(c, analyze_phone(c["phone"]), {"calls": 0, "answered": 0, "voicemail": 0,
                                                   "disconnected": 0, "shared_number_count": 1})
    good = evaluate(c, analyze_phone(c["phone"]), {"calls": 3, "answered": 3, "voicemail": 0,
                                                   "disconnected": 0, "shared_number_count": 1})
    assert good.answerability > base.answerability


def test_shared_number_is_penalised():
    c = carrier()
    one = evaluate(c, analyze_phone(c["phone"]), {"calls": 0, "answered": 0, "voicemail": 0,
                                                  "disconnected": 0, "shared_number_count": 1})
    many = evaluate(c, analyze_phone(c["phone"]), {"calls": 0, "answered": 0, "voicemail": 0,
                                                   "disconnected": 0, "shared_number_count": 5})
    assert many.answerability < one.answerability


def test_live_email_rescues_a_carrier_with_no_phone():
    r = score(phone="", email="marcus.bell@ironline.com")
    assert r.best_channel == "email"
    assert r.contactability > 30


def test_email_cannot_rescue_a_dead_company():
    """The regression that started this: a revoked carrier with a live inbox is
    still not worth a dispatch call."""
    r = score(phone="", email="marcus.bell@ironline.com", authority_status="X",
              mcs150_date=(date.today() - timedelta(days=365 * 6)).isoformat())
    assert r.tier == "dead", r
    assert r.email_score < 20


def test_invalid_email_is_not_a_channel():
    r = score(email="dispatch@deadcarrier.invalid")
    assert r.best_channel == "phone"
    assert r.email_score <= 5


def test_no_score_is_ever_a_guarantee():
    """A perfect record still must not read 100% — nothing here is certain."""
    best = score(phone="(214) 428-7123", email="marcus.bell@ironline.com",
                 authority_status="Y", power_units=1, drivers=1)
    assert best.contactability <= 95
    assert best.answerability <= 95


def test_role_inbox_is_a_weaker_email_route_than_a_named_one():
    named = score(phone="", email="marcus.bell@ironline.com")
    role = score(phone="", email="dispatch@ironline.com")
    assert named.email_score > role.email_score


def test_contactability_is_the_max_of_the_channels():
    r = score(email="marcus.bell@ironline.com")
    assert r.contactability == max(r.answerability, r.email_score)


def test_tiers_are_channel_neutral():
    keys = [row[1] for row in TIERS]
    labels = [row[2] for row in TIERS]
    assert keys == ["callable", "caution", "stale", "dead"]
    assert all("phone" not in label.lower() for label in labels)


def test_factors_are_explainable():
    r = score(authority_status="N")
    assert r.factors
    for f in r.factors:
        d = f.to_dict()
        assert d["label"] and d["detail"] and isinstance(d["impact"], int)


def test_apply_writes_every_field_onto_the_carrier():
    from app.models import Carrier
    row = Carrier(**carrier())
    apply(row, analyze_phone(row.phone), score())
    for attr in ("activation_probability", "answerability_score", "contactability_score",
                 "company_alive_score", "email_score", "best_channel", "email_status",
                 "risk_tier", "risk_confidence", "risk_reasons"):
        assert hasattr(row, attr), attr


def test_confidence_rises_with_registry_data():
    thin = score(authority_status="", mcs150_date="", power_units=0, drivers=0)
    rich = score()
    assert rich.confidence >= thin.confidence
