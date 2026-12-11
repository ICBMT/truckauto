"""FMCSA QCMobile client — transport, retries, parsing. No network: httpx.MockTransport."""
import asyncio

import httpx
import pytest

import app.services.providers.fmcsa as fmcsa_mod
from app.services.providers.fmcsa import (
    FMCSAProvider, FmcsaAuthError, FmcsaError, RateLimiter, TTLCache,
)

CARRIER = {
    "dotNumber": 1234567,
    "mcNumber": "MC765432",
    "legalName": "IRONLINE HAULAGE LLC",
    "dbaName": "Ironline",
    "telephone": "2144287123",
    "emailAddress": "dispatch@ironline.com",
    "phyCity": "Dallas",
    "phyState": "TX",
    "allowedToOperate": "Y",
    "oosDate": "",
    "mcs150Date": "2026-04-01",
    "powerUnits": 1,
    "totalDrivers": 1,
    "carrierOperation": {"carrierOperationDesc": "Dry Van"},
}


@pytest.fixture()
def no_sleep(monkeypatch):
    """Skip rate-limiter and backoff waits so the suite stays instant."""
    async def instant(_seconds=0):
        return None
    monkeypatch.setattr(fmcsa_mod.asyncio, "sleep", instant)


def make_provider(handler, key="test-key"):
    p = FMCSAProvider({"webKey": key})
    p._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return p


def run(coro):
    return asyncio.get_event_loop_policy().new_event_loop().run_until_complete(coro)


# ------------------------------------------------------------------- parsing
def test_nodes_accepts_list_dict_and_garbage():
    assert FMCSAProvider._nodes({"content": [{"carrier": CARRIER}]}) == [{"carrier": CARRIER}]
    assert FMCSAProvider._nodes({"content": CARRIER}) == [CARRIER]
    assert FMCSAProvider._nodes({"content": None}) == []
    assert FMCSAProvider._nodes({"content": [None, 3]}) == []
    assert FMCSAProvider._nodes("nonsense") == []


def test_normalize_handles_wrapped_and_flat_records():
    a = FMCSAProvider._normalize({"carrier": CARRIER})
    b = FMCSAProvider._normalize(CARRIER)
    for rec in (a, b):
        assert rec["legalName"] == "IRONLINE HAULAGE LLC"
        assert rec["telephone"] == "2144287123"
        assert rec["phyState"] == "TX"
        assert rec["carrierOperation"] == "Dry Van"
        assert rec["source"] == "fmcsa"


def test_normalize_rejects_empty_nodes():
    assert FMCSAProvider._normalize({"carrier": {"legalName": "", "dotNumber": ""}}) is None
    assert FMCSAProvider._normalize({}) is None


def test_normalize_survives_nested_garbage():
    rec = FMCSAProvider._normalize({"carrier": {**CARRIER, "carrierOperation": {"carrierOperation": "Reefer"}}})
    assert rec["carrierOperation"] == "Reefer"
    rec2 = FMCSAProvider._normalize({"carrier": {**CARRIER, "powerUnits": "3"}})
    assert rec2["powerUnits"] == "3"


# ---------------------------------------------------------------- transport
def test_fetch_by_dot_returns_normalized_record(no_sleep):
    def handler(request):
        assert "carriers/1234567" in str(request.url)
        assert request.url.params["webKey"] == "test-key"
        return httpx.Response(200, json={"content": [{"carrier": CARRIER}]})

    p = make_provider(handler)
    rec = run(p.fetch_by_dot("1234567"))
    assert rec["dot_number"] == "1234567"
    assert p.requests_made == 1


def test_404_is_treated_as_no_such_carrier(no_sleep):
    p = make_provider(lambda r: httpx.Response(404))
    assert run(p.fetch_by_dot("9999999")) is None


def test_auth_error_is_raised_and_not_retried(no_sleep):
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        return httpx.Response(401, json={"error": "bad key"})

    p = make_provider(handler)
    with pytest.raises(FmcsaAuthError):
        run(p.fetch_by_dot("1234567"))
    assert calls["n"] == 1


def test_rate_limit_is_retried(no_sleep):
    seq = [httpx.Response(429, headers={"Retry-After": "0"}),
           httpx.Response(200, json={"content": [{"carrier": CARRIER}]})]
    p = make_provider(lambda r: seq.pop(0))
    rec = run(p.fetch_by_dot("1234567"))
    assert rec["legalName"] == "IRONLINE HAULAGE LLC"
    assert p.retries == 1


def test_server_error_is_retried_with_backoff(no_sleep):
    seq = [httpx.Response(503), httpx.Response(200, json={"content": CARRIER})]
    p = make_provider(lambda r: seq.pop(0))
    assert run(p.fetch_by_dot("1234567"))["dot_number"] == "1234567"
    assert p.retries == 1


def test_repeated_failure_raises_after_retries(no_sleep):
    p = make_provider(lambda r: httpx.Response(500))
    with pytest.raises(FmcsaError, match="after"):
        run(p.fetch_by_dot("1234567"))


def test_successful_response_is_cached(no_sleep):
    hits = {"n": 0}

    def handler(request):
        hits["n"] += 1
        return httpx.Response(200, json={"content": [{"carrier": CARRIER}]})

    p = make_provider(handler)
    run(p.fetch_by_dot("1234567"))
    run(p.fetch_by_dot("1234567"))
    assert hits["n"] == 1
    assert p.cache_hits == 1


def test_non_json_body_is_reported_clearly(no_sleep):
    p = make_provider(lambda r: httpx.Response(200, text="<html>maintenance</html>"))
    with pytest.raises(FmcsaError, match="non-JSON"):
        run(p.fetch_by_dot("1234567"))


# ---------------------------------------------------------------- diagnose
def test_diagnose_without_key_explains_the_fix():
    report = run(FMCSAProvider({"webKey": ""}).diagnose())
    assert report["configured"] is False
    assert report["ok"] is False
    assert "QCDevsite" in report["hint"]


def test_diagnose_reports_a_healthy_connection(no_sleep):
    p = make_provider(lambda r: httpx.Response(200, json={"content": [{"carrier": CARRIER}]}))
    report = run(p.diagnose())
    assert report["ok"] is True
    assert report["records_returned"] == 1
    assert report["sample_record"]["company"] == "IRONLINE HAULAGE LLC"
    assert report["latency_ms"] is not None


def test_diagnose_reports_a_rejected_key(no_sleep):
    p = make_provider(lambda r: httpx.Response(403))
    report = run(p.diagnose())
    assert report["ok"] is False
    assert "credentials" in report["error"].lower()
    assert report["hint"]


def test_availability_without_a_key():
    ok, reason = run(FMCSAProvider({"webKey": ""}).available())
    assert ok is False and "FMCSA_WEBKEY" in reason


# --------------------------------------------------------------- primitives
def test_ttl_cache_expires_entries(monkeypatch):
    cache = TTLCache(ttl=10)
    now = {"t": 1000.0}
    monkeypatch.setattr(fmcsa_mod.time, "time", lambda: now["t"])
    cache.set("k", {"v": 1})
    assert cache.get("k") == {"v": 1}
    now["t"] += 11
    assert cache.get("k") is None


def test_ttl_cache_stays_bounded():
    cache = TTLCache(ttl=3600)
    for i in range(21000):
        cache.set(f"k{i}", i)
    assert len(cache) <= 20000


def test_rate_limiter_spaces_requests(no_sleep):
    limiter = RateLimiter(rate_per_sec=4)   # 250 ms apart
    async def go():
        for _ in range(3):
            await limiter.wait()
        return limiter._next_at
    assert run(go()) > 0
