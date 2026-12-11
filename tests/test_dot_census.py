"""US DOT Open Data portal client — SoQL construction, paging, retries, parsing.

No network: every request goes through httpx.MockTransport.
"""
import asyncio

import httpx
import pytest

import app.services.providers.dot_census as dot_mod
from app.services.providers.dot_census import (
    DotCensusProvider, DotDataError, RateLimiter, TTLCache, SELECT_FIELDS,
)
from app.services.providers.base import normalize_record

ROW = {
    "dot_number": "296231",
    "legal_name": "FRANK C ALEGRE TRUCKING INC",
    "dba_name": "",
    "company_officer_1": "ANDRESS ALEGRE",
    "phone": "2093342112",
    "cell_phone": "",
    "email_address": "derrick@alegretrucking.com",
    "phy_city": "LODI",
    "phy_state": "CA",
    "status_code": "A",
    "docket1": "169499",
    "docket1prefix": "MC",
    "docket1_status_code": "A",
    "mcs150_date": "20260429 0429",
    "power_units": "3",
    "total_drivers": "4",
    "carrier_operation": "A",
}


@pytest.fixture()
def no_sleep(monkeypatch):
    async def instant(_seconds=0):
        return None
    monkeypatch.setattr(dot_mod.asyncio, "sleep", instant)


def make_provider(handler, **params):
    p = DotCensusProvider({"page_size": 2, **params})
    p._transport = httpx.MockTransport(handler)
    return p


def run(coro):
    return asyncio.get_event_loop_policy().new_event_loop().run_until_complete(coro)


async def drain(provider, limit=None):
    out = []
    async for row in provider.stream():
        out.append(row)
        if limit and len(out) >= limit:
            break
    return out


# ------------------------------------------------------------------ identity
def test_provider_needs_no_key():
    provider = DotCensusProvider()
    ok, reason = run(provider.available())
    assert ok is True and reason == ""
    assert provider.requires_key is False


def test_defaults_point_at_the_company_census_file():
    provider = DotCensusProvider()
    assert provider.dataset == "az4n-8mr2"
    assert provider.base_url.startswith("https://data.transportation.gov")


# -------------------------------------------------------------------- queries
def test_where_clause_is_soql():
    provider = DotCensusProvider({"states": ["tx", "ca"], "active_only": True, "require_contact": True})
    where = provider._where(0)
    assert "status_code = 'A'" in where
    assert "phy_state in ('TX','CA')" in where
    assert "phone IS NOT NULL OR email_address IS NOT NULL" in where
    assert "dot_number >" not in where


def test_cursor_is_used_for_keyset_paging():
    provider = DotCensusProvider()
    assert "dot_number > 296231" in provider._where(296231)


def test_inactive_rows_can_be_included():
    assert "status_code" not in provider_where(active_only=False)


def provider_where(**kwargs):
    return DotCensusProvider({"active_only": True, "require_contact": False, **kwargs})._where(0) \
        if kwargs.get("active_only", True) else DotCensusProvider(
            {"active_only": False, "require_contact": False})._where(0)


def test_select_avoids_the_cargo_flags():
    provider = DotCensusProvider({"page_size": 2})
    query = provider._query(0)
    selected = query["$select"].split(",")
    assert selected == SELECT_FIELDS
    assert "dot_number" in selected and "email_address" in selected
    assert not any(col.startswith("crgo_") for col in selected)
    assert query["$order"] == "dot_number ASC"
    assert query["$limit"] == 2


def test_state_filter_is_uppercased():
    provider = DotCensusProvider({"states": ["tx"]})
    assert "'TX'" in provider._where(0)


# ------------------------------------------------------------------- paging
def test_stream_pages_with_the_cursor_and_stops_when_short(no_sleep):
    seen = []

    def handler(request):
        where = request.url.params["$where"]
        seen.append(where)
        if "> 3" in where:
            return httpx.Response(200, json=[{**ROW, "dot_number": "4"}])
        return httpx.Response(200, json=[{**ROW, "dot_number": "1"}, {**ROW, "dot_number": "3"}])

    rows = run(drain(make_provider(handler)))
    assert [r["dot_number"] for r in rows] == ["1", "3", "4"]
    assert len(seen) == 2
    assert "> 3" in seen[1]
    assert all(r["source"] == "dot_census" for r in rows)


def test_stream_survives_one_empty_page(no_sleep):
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(200, json=[])
        if calls["n"] == 2:
            return httpx.Response(200, json=[{**ROW, "dot_number": "5"}])
        return httpx.Response(200, json=[])

    rows = run(drain(make_provider(handler)))
    assert len(rows) == 1 and rows[0]["dot_number"] == "5"


def test_stream_stops_when_asked(no_sleep):
    stop_now = {"value": False}

    def handler(request):
        return httpx.Response(200, json=[{**ROW, "dot_number": str(i)} for i in (1, 2)])

    provider = make_provider(handler)

    async def stop():
        return stop_now["value"]

    async def bounce():
        out = []
        async for row in provider.stream(stop=stop):
            out.append(row)
            stop_now["value"] = True       # ask to stop after the first row
            if len(out) > 10:
                break
        return out

    # The stop flag is honoured at the next page boundary, so at most one page is read.
    assert len(run(bounce())) <= 2


def test_no_forward_progress_terminates(no_sleep):
    def handler(request):
        return httpx.Response(200, json=[{**ROW, "dot_number": "0"}, {**ROW, "dot_number": ""}])

    rows = run(drain(make_provider(handler)))
    assert len(rows) == 2          # yielded once, then stopped instead of looping


# ------------------------------------------------------------------ transport
def test_single_lookup_by_dot(no_sleep):
    def handler(request):
        assert request.url.params["$where"] == "dot_number = 296231"
        return httpx.Response(200, json=[ROW])

    assert run(make_provider(handler).fetch_by_dot("296231"))["legal_name"].startswith("FRANK C")
    assert run(make_provider(handler).fetch_by_dot("not-a-number")) is None


def test_dot_404_explains_the_problem(no_sleep):
    with pytest.raises(DotDataError, match="was not found"):
        run(make_provider(lambda r: httpx.Response(404)).page(0))


def test_bad_soql_is_not_retried(no_sleep):
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        return httpx.Response(400, text="query.soql.no-such-column")

    with pytest.raises(DotDataError, match="rejected the query"):
        run(make_provider(handler).page(0))
    assert calls["n"] == 1


def test_throttling_backs_off_and_recovers(no_sleep):
    seq = [httpx.Response(429, headers={"Retry-After": "0"}),
           httpx.Response(200, json=[ROW])]
    provider = make_provider(lambda r: seq.pop(0))
    assert run(provider.page(0))[0]["dot_number"] == "296231"
    assert provider.retries == 1


def test_server_errors_are_retried(no_sleep):
    seq = [httpx.Response(502), httpx.Response(200, json=[ROW])]
    provider = make_provider(lambda r: seq.pop(0))
    assert run(provider.page(0))
    assert provider.retries == 1


def test_persistent_failure_raises(no_sleep):
    with pytest.raises(DotDataError, match="after"):
        run(make_provider(lambda r: httpx.Response(503)).page(0))


def test_network_error_is_reported(no_sleep):
    def handler(request):
        raise httpx.ConnectError("blocked")

    with pytest.raises(DotDataError, match="Network error"):
        run(make_provider(handler).page(0))


def test_pages_are_cached(no_sleep):
    hits = {"n": 0}

    def handler(request):
        hits["n"] += 1
        return httpx.Response(200, json=[ROW])

    provider = make_provider(handler)
    run(provider.page(0))
    run(provider.page(0))
    assert hits["n"] == 1 and provider.cache_hits == 1


def test_app_token_is_sent_only_when_set(no_sleep):
    seen = {}

    def handler(request):
        seen["token"] = request.headers.get("X-App-Token")
        return httpx.Response(200, json=[ROW])

    run(make_provider(handler).page(0))
    assert seen["token"] is None

    p = DotCensusProvider({"app_token": "abc123"})
    p._transport = httpx.MockTransport(handler)
    run(p.page(0))
    assert seen["token"] == "abc123"


# ------------------------------------------------------------------ diagnose
def test_diagnose_reports_freshness_and_counts(no_sleep):
    def handler(request):
        path = request.url.path
        if "metadata" in path:
            return httpx.Response(200, json={
                "name": "Company Census File",
                "dataUpdatedAt": "2026-12-11T07:00:11+0000",
            })
        if "count" in request.url.params.get("$select", ""):
            return httpx.Response(200, json=[{"count": "2196618"}])
        return httpx.Response(200, json=[{**ROW, "status_code": "A"}])

    report = run(make_provider(handler).diagnose())
    assert report["ok"] is True
    assert report["dataset"] == "az4n-8mr2"
    assert report["records_active"] == 2196618
    assert report["data_updated_at"].startswith("2026-12-11")
    assert report["sample_record"]["company"].startswith("FRANK C")
    assert report["sample_record"]["has_phone"] is True
    assert report["latency_ms"] is not None
    assert report["configured"] is True


def test_diagnose_never_raises_on_failure(no_sleep):
    def handler(request):
        raise httpx.ConnectError("no route to host")

    report = run(make_provider(handler).diagnose())
    assert report["ok"] is False
    assert "Network error" in report["error"]
    assert report["hint"]


# ----------------------------------------------------------------- normalize
def test_normalize_census_row():
    rec = normalize_record({**ROW, "source": "dot_census"})
    assert rec["dot_number"] == "296231"
    assert rec["company_name"] == "FRANK C ALEGRE TRUCKING INC"
    assert rec["driver_name"] == "ANDRESS ALEGRE"
    assert rec["phone"] == "(209) 334-2112"
    assert rec["email"] == "derrick@alegretrucking.com"
    assert rec["mc_number"] == "MC169499"
    assert rec["home_base_state"] == "CA"
    assert rec["authority_status"] == "Y"
    assert rec["mcs150_date"] == "2026-04-29"
    assert rec["power_units"] == 3 and rec["drivers"] == 4
    assert "Interstate" in rec["source_detail"]
    assert rec["source"] == "dot_census"


def test_normalize_maps_docket_and_status_codes():
    assert normalize_record({**ROW, "docket1_status_code": "I"})["authority_status"] == "N"
    assert normalize_record({**ROW, "docket1": "", "docket1_status_code": "",
                             "status_code": "P"})["authority_status"] == "PENDING"
    assert normalize_record({**ROW, "docket1": "", "docket1_status_code": "",
                             "status_code": "I"})["authority_status"] == "N"
    # an active USDOT registration with a lapsed MC authority is not operating
    assert normalize_record({**ROW, "status_code": "A",
                             "docket1_status_code": "I"})["authority_status"] == "N"
    assert normalize_record({**ROW, "status_code": "I",
                             "docket1_status_code": "A"})["authority_status"] == "N"


def test_normalize_falls_back_to_the_cell_number():
    rec = normalize_record({**ROW, "phone": None, "cell_phone": "4695550148"})
    assert rec["phone"] == "(469) 555-0148"
    assert "cell number on file" in rec["source_detail"]


def test_normalize_handles_missing_dates_and_counts():
    rec = normalize_record({**ROW, "mcs150_date": "", "power_units": None, "total_drivers": "n/a"})
    assert rec["mcs150_date"] == ""
    assert rec["power_units"] == 0 and rec["drivers"] == 0


# ---------------------------------------------------------------- primitives
def test_ttl_cache_expires(monkeypatch):
    cache = TTLCache(ttl=10)
    now = {"t": 1000.0}
    monkeypatch.setattr(dot_mod.time, "time", lambda: now["t"])
    cache.set("k", [1])
    assert cache.get("k") == [1]
    now["t"] += 11
    assert cache.get("k") is None


def test_ttl_cache_stays_bounded():
    cache = TTLCache(ttl=3600, limit=100)
    for i in range(150):
        cache.set(f"k{i}", i)
    assert len(cache) <= 100


def test_rate_limiter_advances(no_sleep):
    limiter = RateLimiter(rate_per_sec=2)

    async def go():
        for _ in range(3):
            await limiter.wait()
        return limiter._next_at

    assert run(go()) > 0
