"""
US DOT Open Data Portal client — FMCSA Company Census File.

The Department of Transportation publishes the FMCSA **Company Census File** on its
public Socrata portal. There is no key, no registration and no per-request cost: the
portal is open federal data, refreshed daily from a 24-hour-old MCMIS database.

    Dataset : az4n-8mr2  "Company Census File"
    Portal  : https://data.transportation.gov  (datahub.transportation.gov)
    API     : /resource/az4n-8mr2.json  — SODA / SoQL

What one row carries (142 fields in the full file, we ask for ~25):

  * ``legal_name`` / ``dba_name``             trading identity
  * ``phone`` / ``cell_phone`` / ``email_address``   contact as filed on the MCS-150
  * ``company_officer_1``                     the person FMCSA holds responsible
  * ``phy_city/state/zip``                    physical base
  * ``status_code``                           A active · I inactive · P pending
  * ``docket1`` + ``docket1_status_code``     MC authority number and its status
  * ``mcs150_date``                           last biennial filing (YYYYMMDD)
  * ``power_units`` / ``total_drivers``       fleet size
  * ``carrier_operation``                     A interstate · B intrastate HM · C intrastate
  * ``safety_rating`` / ``review_type``       latest federal review, when one happened

Operational concerns, because a harvest can run for hours over millions of rows:

  * **Cursor paging on ``dot_number``**, not ``$offset``. Offset paging over 4.4M rows
    gets slower with every page and silently skips rows when the file is refreshed
    mid-run. A keyset cursor is stable and resumable.
  * **A token-bucket rate limiter.** Unauthenticated SODA throttles by IP. One request
    per second is polite and keeps long runs alive.
  * **Retry with exponential backoff + jitter** on 429 / 5xx / timeouts, honouring
    ``Retry-After``.
  * **A short TTL cache** so a re-run does not re-buy identical pages.
  * **``$select``** so we do not pay for 140 columns of cargo flags per row.
  * **``diagnose()``** — a probe that reports reachability, dataset freshness, row
    counts and a sample record, so an empty harvest is never a mystery.

Optional: a free Socrata application token (``SOCRATA_APP_TOKEN``) raises the throttle
ceiling on very wide sweeps. It is not required, and the app works with nothing set.
"""
from __future__ import annotations

import asyncio
import logging
import random
import time
from typing import Any, AsyncIterator

import httpx

from app.config import settings
from app.services.providers.base import BaseProvider, register, clean

log = logging.getLogger("truckauto.dot")

# Columns worth paying bandwidth for. Everything else is cargo/ownership flags.
SELECT_FIELDS = [
    "dot_number",
    "legal_name",
    "dba_name",
    "company_officer_1",
    "phone",
    "cell_phone",
    "email_address",
    "phy_street",
    "phy_city",
    "phy_state",
    "phy_zip",
    "carrier_mailing_city",
    "carrier_mailing_state",
    "status_code",
    "docket1",
    "docket1prefix",
    "docket1_status_code",
    "mcs150_date",
    "add_date",
    "power_units",
    "truck_units",
    "total_drivers",
    "carrier_operation",
    "business_org_desc",
    "safety_rating",
    "review_type",
    "hm_ind",
]


class DotDataError(RuntimeError):
    """Anything the operator needs to know about: bad query, outage, block."""


class RateLimiter:
    """Async token bucket — sleeps just enough to respect the configured rate."""

    def __init__(self, rate_per_sec: float):
        self.min_interval = 1.0 / max(rate_per_sec, 0.01)
        self._next_at = 0.0
        self._lock = asyncio.Lock()

    async def wait(self) -> None:
        async with self._lock:
            now = time.monotonic()
            if now < self._next_at:
                await asyncio.sleep(self._next_at - now)
                now = time.monotonic()
            self._next_at = now + self.min_interval


class TTLCache:
    def __init__(self, ttl: int, limit: int = 4000):
        self.ttl = ttl
        self.limit = limit
        self._data: dict[str, tuple[float, Any]] = {}

    def get(self, key: str) -> Any | None:
        hit = self._data.get(key)
        if not hit:
            return None
        stored_at, value = hit
        if time.time() - stored_at > self.ttl:
            self._data.pop(key, None)
            return None
        return value

    def set(self, key: str, value: Any) -> None:
        self._data[key] = (time.time(), value)
        if len(self._data) > self.limit:
            oldest = sorted(self._data.items(), key=lambda kv: kv[1][0])[: self.limit // 4]
            for k, _ in oldest:
                self._data.pop(k, None)

    def clear(self) -> None:
        self._data.clear()

    def __len__(self) -> int:
        return len(self._data)


def _iso_timestamp(value: Any) -> str | None:
    """Socrata timestamps come as '2026-12-11T07:00:11+0000' or an epoch integer."""
    if value in (None, ""):
        return None
    if isinstance(value, (int, float)):
        try:
            return time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(value))
        except (OverflowError, OSError, ValueError):
            return None
    text = str(value).strip()
    if len(text) > 5 and text[-5] in "+-" and ":" not in text[-5:]:
        text = text[:-2] + ":" + text[-2:]
    return text


def _row_int(row: dict, key: str) -> int:
    try:
        return int(float(str(row.get(key) or 0)))
    except (TypeError, ValueError):
        return 0


@register
class DotCensusProvider(BaseProvider):
    name = "dot_census"
    label = "US DOT Open Data — Company Census"
    description = (
        "FMCSA's Company Census File on the US DOT Open Data Portal: authority status, "
        "MCS-150 dates, fleet size, business phone and email. No API key, refreshed daily."
    )
    requires_key = False
    needs_config = False

    def __init__(self, params: dict | None = None):
        super().__init__(params)
        self.base_url = settings.dot_base_url.rstrip("/")
        self.dataset = settings.dot_dataset_id
        self.app_token = (self.params.get("app_token") or settings.dot_app_token or "").strip()
        self.page_size = max(1, min(int(self.params.get("page_size") or settings.dot_page_size), 50000))
        self.states = [s.upper() for s in (self.params.get("states") or []) if s]
        self.active_only = bool(self.params.get("active_only", True))
        self.contact_only = bool(self.params.get("require_contact", True))
        self.timeout = float(settings.dot_timeout)
        self.max_retries = int(settings.dot_max_retries)
        self.limiter = RateLimiter(settings.dot_rate_per_sec)
        self.cache = TTLCache(settings.dot_cache_ttl)
        self._client: httpx.AsyncClient | None = None
        self._transport: httpx.AsyncBaseTransport | None = None   # injectable for tests
        self.requests_made = 0
        self.cache_hits = 0
        self.retries = 0

    # ------------------------------------------------------------- availability
    async def available(self) -> tuple[bool, str]:
        """Open federal data: always available. Bad network surfaces at request time."""
        return True, ""

    # ------------------------------------------------------------------ transport
    async def _client_for(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            headers = {
                "Accept": "application/json",
                "User-Agent": f"TruckAuto/{settings.version} (+dispatch)",
            }
            if self.app_token:
                headers["X-App-Token"] = self.app_token
            self._client = httpx.AsyncClient(
                transport=self._transport,
                timeout=httpx.Timeout(self.timeout, connect=10.0),
                headers=headers,
                limits=httpx.Limits(max_connections=4, max_keepalive_connections=2),
                follow_redirects=True,
            )
        return self._client

    async def aclose(self) -> None:
        if self._client is not None and not self._client.is_closed:
            await self._client.aclose()

    def _url(self, path: str) -> str:
        return f"{self.base_url}/{path.lstrip('/')}"

    async def _get(self, path: str, params: dict, attempts: int | None = None) -> Any:
        """
        GET with rate limiting, caching and bounded retries.

        ``attempts`` overrides the configured retry budget — the health probe uses a
        short budget so a blocked network reports back in seconds instead of tens of
        seconds of backoff.
        """
        client = await self._client_for()
        url = self._url(path)
        cache_key = url + "?" + "&".join(f"{k}={v}" for k, v in sorted(params.items()))

        cached = self.cache.get(cache_key)
        if cached is not None:
            self.cache_hits += 1
            return cached

        budget = self.max_retries if attempts is None else max(0, attempts - 1)
        last_error: Exception | None = None
        for attempt in range(budget + 1):
            await self.limiter.wait()
            try:
                self.requests_made += 1
                resp = await client.get(url, params=params)

                if resp.status_code == 400:
                    # SoQL rejected the query — never retry, it will fail identically.
                    detail = resp.text[:300].replace("\n", " ")
                    raise DotDataError(f"The portal rejected the query (HTTP 400): {detail}")
                if resp.status_code == 401:
                    raise DotDataError(
                        "The portal rejected the Socrata app token (HTTP 401). "
                        "Leave SOCRATA_APP_TOKEN empty — it is optional."
                    )
                if resp.status_code == 429:
                    retry_after = float(resp.headers.get("Retry-After", 20) or 20)
                    last_error = DotDataError(f"Throttled by the portal (429). Backing off {retry_after:.0f}s.")
                    await asyncio.sleep(min(retry_after, 120))
                    self.retries += 1
                    continue
                if resp.status_code >= 500:
                    last_error = DotDataError(f"Portal error HTTP {resp.status_code}")
                    await self._backoff(attempt)
                    self.retries += 1
                    continue
                if resp.status_code == 404:
                    raise DotDataError(
                        f"Dataset '{self.dataset}' was not found at {self.base_url}. "
                        "Check DOT_DATASET_ID and DOT_BASE_URL."
                    )

                resp.raise_for_status()
                try:
                    payload = resp.json()
                except ValueError:
                    raise DotDataError(
                        "The portal returned non-JSON content. A proxy or captive portal "
                        "may be intercepting the request."
                    )
                # Never cache an empty page: a transient blank answer must not look
                # like "the dataset ended" for the whole TTL window.
                if payload:
                    self.cache.set(cache_key, payload)
                return payload

            except DotDataError:
                raise
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                last_error = DotDataError(f"Network error reaching the portal: {exc.__class__.__name__}")
                await self._backoff(attempt)
                self.retries += 1
            except httpx.HTTPError as exc:
                last_error = DotDataError(f"HTTP error: {exc}")
                await self._backoff(attempt)
                self.retries += 1

        raise DotDataError(f"Request failed after {budget + 1} attempts: {last_error}")

    async def _backoff(self, attempt: int) -> None:
        delay = settings.dot_backoff_base ** attempt
        await asyncio.sleep(min(delay + random.uniform(0, 0.5), 30.0))

    # -------------------------------------------------------------------- queries
    def _where(self, cursor: int = 0) -> str:
        clauses: list[str] = []
        if cursor:
            clauses.append(f"dot_number > {int(cursor)}")
        if self.active_only:
            clauses.append("status_code = 'A'")
        if self.states:
            quoted = ",".join(f"'{s}'" for s in self.states)
            clauses.append(f"phy_state in ({quoted})")
        if self.contact_only:
            clauses.append("(phone IS NOT NULL OR email_address IS NOT NULL)")
        return " AND ".join(clauses)

    def _query(self, cursor: int = 0) -> dict:
        params = {
            "$select": ",".join(SELECT_FIELDS),
            "$order": "dot_number ASC",
            "$limit": self.page_size,
        }
        where = self._where(cursor)
        if where:
            params["$where"] = where
        return params

    async def page(self, cursor: int = 0) -> list[dict]:
        """One page of census rows, ordered by USDOT number."""
        rows = await self._get(f"resource/{self.dataset}.json", self._query(cursor))
        return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []

    async def fetch_by_dot(self, dot: str | int) -> dict | None:
        """Single-carrier lookup straight from the census file."""
        try:
            number = int(str(dot).strip())
        except (TypeError, ValueError):
            return None
        rows = await self._get(
            f"resource/{self.dataset}.json",
            {"$select": ",".join(SELECT_FIELDS), "$where": f"dot_number = {number}", "$limit": 1},
        )
        if isinstance(rows, list) and rows:
            return rows[0]
        return None

    async def stream(
        self,
        stop=None,
        log=None,
    ) -> AsyncIterator[dict]:
        """Yield census rows, paging with a keyset cursor on ``dot_number``."""
        cursor = int(self.params.get("start_after_dot") or 0)
        pages = 0

        while True:
            if stop is not None and await stop():
                return
            rows = await self.page(cursor)
            pages += 1

            if not rows:
                # An empty page on the first request can be a transient blip mid-refresh;
                # an empty page after that means the cursor has run off the end.
                if pages >= 2:
                    return
                await asyncio.sleep(1.0)
                continue

            highest = cursor
            for row in rows:
                number = _row_int(row, "dot_number")
                if number > highest:
                    highest = number
                row["source"] = self.name
                yield row

            if log is not None:
                await log(f"Portal page {pages}: {len(rows)} rows · cursor DOT {highest:,}")

            if highest <= cursor:
                return                      # no forward progress; avoid a hot loop
            cursor = highest
            if len(rows) < self.page_size:
                return

    # ------------------------------------------------------------------ diagnose
    async def diagnose(self) -> dict:
        """Probe the portal once and report exactly what happened."""
        report: dict[str, Any] = {
            "configured": True,
            "ok": False,
            "provider": self.name,
            "base_url": self.base_url,
            "dataset": self.dataset,
            "portal_url": f"https://data.transportation.gov/d/{self.dataset}",
            "http_status": None,
            "latency_ms": None,
            "records_active": None,
            "rows_returned": 0,
            "data_updated_at": None,
            "sample_fields": [],
            "sample_record": None,
            "error": None,
            "hint": None,
        }
        started = time.perf_counter()
        try:
            meta = await self._get(f"api/views/metadata/v1/{self.dataset}", {}, attempts=2)
            report["http_status"] = 200
            report["data_updated_at"] = _iso_timestamp(
                meta.get("dataUpdatedAt") or meta.get("rowsUpdatedAt")
            )
            report["dataset_name"] = meta.get("name")

            counts = await self._get(
                f"resource/{self.dataset}.json",
                {"$select": "count(*)", "$where": "status_code = 'A'"},
                attempts=2,
            )
            if isinstance(counts, list) and counts:
                row = counts[0] if isinstance(counts[0], dict) else {}
                total = row.get("count") or row.get("total") or 0
                report["records_active"] = int(float(total))

            sample = await self._get(
                f"resource/{self.dataset}.json",
                {"$select": ",".join(SELECT_FIELDS), "$limit": 1, "$order": "dot_number DESC"},
                attempts=2,
            )
            report["latency_ms"] = round((time.perf_counter() - started) * 1000, 1)
            report["ok"] = True
            if isinstance(sample, list) and sample:
                row = sample[0]
                report["rows_returned"] = 1
                report["sample_fields"] = sorted(row.keys())[:30]
                report["sample_record"] = {
                    "company": clean(row.get("legal_name")),
                    "state": clean(row.get("phy_state")),
                    "has_phone": bool(clean(row.get("phone"))),
                    "has_email": bool(clean(row.get("email_address"))),
                    "status_code": clean(row.get("status_code")),
                }
            else:
                report["hint"] = "The portal answered but returned no rows for an active carrier."
        except DotDataError as exc:
            report["latency_ms"] = round((time.perf_counter() - started) * 1000, 1)
            report["error"] = str(exc)
            report["hint"] = (
                "If this is a network error, outbound HTTPS to data.transportation.gov "
                "may be blocked by a firewall or DNS filter."
            )
        except Exception as exc:  # noqa: BLE001 - surface anything unexpected
            report["error"] = f"{exc.__class__.__name__}: {exc}"
        finally:
            await self.aclose()
        return report
