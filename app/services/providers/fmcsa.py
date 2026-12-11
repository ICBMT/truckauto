"""
FMCSA QCMobile client — production hardening.

The Federal Motor Carrier Safety Administration publishes the motor carrier census
through a free public API: legal name, DBA, physical address, **published business
phone**, operating-authority status, out-of-service date, MCS-150 filing date, power
units and driver counts.

Operational concerns handled here, because a harvest runs for hours:

  * a token-bucket rate limiter (the public API is throttled)
  * retry with exponential backoff + jitter on 429 / 5xx / timeouts
  * an in-process TTL cache so re-running a sweep does not re-buy the same pages
  * tolerant response parsing (the API returns several shapes depending on endpoint)
  * a ``diagnose()`` probe that reports exactly what happened, so a bad key or a
    network block is obvious in seconds instead of a silent empty harvest

Setup: register free at https://mobile.fmcsa.dot.gov/QCDevsite/ then set
``FMCSA_WEBKEY`` in your environment.
"""
from __future__ import annotations

import asyncio
import logging
import random
import string
import time
from typing import Any, AsyncIterator

import httpx

from app.config import settings
from app.services.providers.base import BaseProvider, register, clean

log = logging.getLogger("truckauto.fmcsa")


class FmcsaError(RuntimeError):
    """Base error for anything the operator needs to know about."""


class FmcsaAuthError(FmcsaError):
    """Key missing, rejected, or not entitled to this endpoint."""


class FmcsaRateLimited(FmcsaError):
    """The API is throttling us."""


# --------------------------------------------------------------------- utilities
class RateLimiter:
    """Simple async token bucket. One shared instance per provider run."""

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
    def __init__(self, ttl: int):
        self.ttl = ttl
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
        if len(self._data) > 20000:  # keep memory bounded on long runs
            oldest = sorted(self._data.items(), key=lambda kv: kv[1][0])[:5000]
            for k, _ in oldest:
                self._data.pop(k, None)

    def clear(self) -> None:
        self._data.clear()

    def __len__(self) -> int:
        return len(self._data)


def _prefixes() -> list[str]:
    """Name-prefix sweep — the census has no bulk list endpoint, so we enumerate."""
    single = list(string.ascii_uppercase)
    double = [a + b for a in "ABCDEFGHIJ" for b in string.ascii_uppercase]
    return single + double


@register
class FMCSAProvider(BaseProvider):
    name = "fmcsa"
    label = "FMCSA QCMobile"
    description = (
        "Live US motor-carrier census: authority status, MCS-150 dates, fleet size and "
        "published business phone numbers, straight from the federal registry."
    )
    requires_key = True

    def __init__(self, params: dict | None = None):
        super().__init__(params)
        self.key = (self.params.get("webKey") or settings.fmcsa_webkey or "").strip()
        self.page_size = int(self.params.get("page_size") or settings.fmcsa_page_size)
        self.states = [s.upper() for s in (self.params.get("states") or []) if s]
        self.max_retries = int(settings.fmcsa_max_retries)
        self.timeout = float(settings.fmcsa_timeout)
        self.limiter = RateLimiter(settings.fmcsa_rate_per_sec)
        self.cache = TTLCache(settings.fmcsa_cache_ttl)
        self._client: httpx.AsyncClient | None = None
        self.requests_made = 0
        self.cache_hits = 0
        self.retries = 0

    # ------------------------------------------------------------- availability
    async def available(self) -> tuple[bool, str]:
        if not self.key:
            return False, (
                "FMCSA_WEBKEY is not set. Register free at "
                "mobile.fmcsa.dot.gov/QCDevsite, then add FMCSA_WEBKEY to .env."
            )
        return True, ""

    # ------------------------------------------------------------------ transport
    async def _client_for(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                timeout=httpx.Timeout(self.timeout, connect=10.0),
                headers={
                    "Accept": "application/json",
                    "User-Agent": f"TruckAuto/{settings.version} (+dispatch)",
                },
                limits=httpx.Limits(max_connections=4, max_keepalive_connections=2),
                follow_redirects=True,
            )
        return self._client

    async def aclose(self) -> None:
        if self._client is not None and not self._client.is_closed:
            await self._client.aclose()

    async def _get(self, path: str, params: dict) -> Any:
        """GET with rate limiting, caching and bounded retries."""
        client = await self._client_for()
        url = f"{settings.fmcsa_base_url.rstrip('/')}/{path.lstrip('/')}"
        query = {**params, "webKey": self.key}
        cache_key = url + "?" + "&".join(f"{k}={v}" for k, v in sorted(query.items()))

        cached = self.cache.get(cache_key)
        if cached is not None:
            self.cache_hits += 1
            return cached

        last_error: Exception | None = None
        for attempt in range(self.max_retries + 1):
            await self.limiter.wait()
            try:
                self.requests_made += 1
                resp = await client.get(url, params=query)

                if resp.status_code in (401, 403):
                    raise FmcsaAuthError(
                        f"FMCSA rejected the credentials (HTTP {resp.status_code}). "
                        "Check FMCSA_WEBKEY — a free key is issued at "
                        "mobile.fmcsa.dot.gov/QCDevsite."
                    )
                if resp.status_code == 404:
                    self.cache.set(cache_key, {"content": []})
                    return {"content": []}
                if resp.status_code == 429:
                    retry_after = float(resp.headers.get("Retry-After", 5))
                    last_error = FmcsaRateLimited(f"Throttled (429). Backing off {retry_after:.0f}s.")
                    await asyncio.sleep(min(retry_after, 60))
                    self.retries += 1
                    continue
                if resp.status_code >= 500:
                    last_error = FmcsaError(f"Upstream error HTTP {resp.status_code}")
                    await self._backoff(attempt)
                    self.retries += 1
                    continue

                resp.raise_for_status()
                try:
                    payload = resp.json()
                except ValueError:
                    raise FmcsaError(
                        f"FMCSA returned non-JSON content (HTTP {resp.status_code}). "
                        "The endpoint may have changed."
                    )
                self.cache.set(cache_key, payload)
                return payload

            except FmcsaAuthError:
                raise
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                last_error = FmcsaError(f"Network error: {exc.__class__.__name__}")
                await self._backoff(attempt)
                self.retries += 1
            except httpx.HTTPError as exc:
                last_error = FmcsaError(f"HTTP error: {exc}")
                await self._backoff(attempt)
                self.retries += 1

        raise FmcsaError(f"Request failed after {self.max_retries + 1} attempts: {last_error}")

    async def _backoff(self, attempt: int) -> None:
        delay = settings.fmcsa_backoff_base ** attempt
        await asyncio.sleep(min(delay + random.uniform(0, 0.4), 20.0))

    # -------------------------------------------------------------------- parsing
    @staticmethod
    def _nodes(payload: Any) -> list[dict]:
        """FMCSA wraps records as content:[{carrier:{...}}] or content:{...}."""
        if not isinstance(payload, dict):
            return []
        content = payload.get("content")
        if content is None:
            return []
        if isinstance(content, dict):
            return [content]
        if isinstance(content, list):
            return [n for n in content if isinstance(n, dict)]
        return []

    @staticmethod
    def _normalize(node: dict) -> dict | None:
        carrier = node.get("carrier") if isinstance(node.get("carrier"), dict) else node
        if not isinstance(carrier, dict):
            return None
        legal = clean(carrier.get("legalName"))
        dot = clean(carrier.get("dotNumber"))
        if not legal and not dot:
            return None

        operation = carrier.get("carrierOperation")
        if isinstance(operation, dict):
            operation = operation.get("carrierOperationDesc") or operation.get("carrierOperation")

        return {
            "dot_number": dot,
            "mc_number": carrier.get("mcNumber"),
            "legalName": legal,
            "dba_name": clean(carrier.get("dbaName")),
            "telephone": clean(carrier.get("telephone")),
            "email": clean(carrier.get("emailAddress")),
            "phyCity": clean(carrier.get("phyCity")),
            "phyState": clean(carrier.get("phyState")).upper(),
            "allowedToOperate": clean(carrier.get("allowedToOperate")),
            "oosDate": clean(carrier.get("oosDate")),
            "mcs150_date": clean(carrier.get("mcs150Date")),
            "powerUnits": carrier.get("powerUnits"),
            "totalDrivers": carrier.get("totalDrivers"),
            "carrierOperation": clean(operation) or "Dry Van",
            "source": "fmcsa",
            "source_detail": "FMCSA QCMobile census",
        }

    # ------------------------------------------------------------------ public API
    async def fetch_by_dot(self, dot: str) -> dict | None:
        """Single-carrier lookup — useful for verifying a record on demand."""
        payload = await self._get(f"carriers/{clean(dot)}", {})
        for node in self._nodes(payload):
            rec = self._normalize(node)
            if rec:
                return rec
        return None

    async def diagnose(self) -> dict:
        """Probe the API once and report precisely what happened."""
        report: dict[str, Any] = {
            "configured": bool(self.key),
            "base_url": settings.fmcsa_base_url,
            "ok": False,
            "http_status": None,
            "latency_ms": None,
            "records_returned": 0,
            "sample_fields": [],
            "sample_record": None,
            "error": None,
            "hint": None,
        }
        if not self.key:
            report["error"] = "FMCSA_WEBKEY is not set."
            report["hint"] = ("Register free at https://mobile.fmcsa.dot.gov/QCDevsite "
                              "and add FMCSA_WEBKEY to .env, then restart.")
            return report
        started = time.perf_counter()
        try:
            payload = await self._get("carriers/name/A", {"start": 1, "size": 3})
            report["latency_ms"] = round((time.perf_counter() - started) * 1000, 1)
            nodes = self._nodes(payload)
            report["records_returned"] = len(nodes)
            report["ok"] = True
            if nodes:
                first = nodes[0].get("carrier", nodes[0])
                report["sample_fields"] = sorted(first.keys())[:25]
                rec = self._normalize(nodes[0])
                if rec:
                    report["sample_record"] = {
                        "company": rec["legalName"],
                        "state": rec["phyState"],
                        "has_phone": bool(rec["telephone"]),
                        "authority": rec["allowedToOperate"],
                        "mcs150_date": rec["mcs150_date"],
                    }
            else:
                report["hint"] = "Connected, but the endpoint returned no records for 'A'."
        except FmcsaAuthError as exc:
            report["error"] = str(exc)
            report["hint"] = "The key was rejected. Confirm it is copied exactly, with no quotes."
        except FmcsaError as exc:
            report["error"] = str(exc)
            report["hint"] = ("If this is a network error, outbound HTTPS to "
                              "mobile.fmcsa.dot.gov may be blocked by a firewall.")
        except Exception as exc:  # noqa: BLE001
            report["error"] = f"{exc.__class__.__name__}: {exc}"
        finally:
            await self.aclose()
        return report

    async def stream(self, stop, log_fn) -> AsyncIterator[dict]:
        seen: set[str] = set()
        prefixes = _prefixes()
        await log_fn(
            f"FMCSA: {len(prefixes)} name prefixes × {self.page_size} rows/page "
            f"@ {settings.fmcsa_rate_per_sec:.1f} req/s"
        )

        try:
            for prefix in prefixes:
                if await stop():
                    return
                start = 1
                while True:
                    if await stop():
                        return
                    try:
                        payload = await self._get(
                            f"carriers/name/{prefix}", {"start": start, "size": self.page_size}
                        )
                    except FmcsaAuthError as exc:
                        await log_fn(f"FMCSA: {exc}")
                        return
                    except FmcsaError as exc:
                        await log_fn(f"FMCSA: '{prefix}' page {start} failed — {exc}")
                        break

                    nodes = self._nodes(payload)
                    if not nodes:
                        break

                    fresh = 0
                    for node in nodes:
                        rec = self._normalize(node)
                        if not rec:
                            continue
                        if self.states and rec["phyState"] not in self.states:
                            continue
                        key = rec["dot_number"] or rec["legalName"]
                        if not key or key in seen:
                            continue
                        seen.add(key)
                        fresh += 1
                        yield rec

                    await log_fn(
                        f"FMCSA: '{prefix}' p{start} → {fresh} new "
                        f"({self.requests_made} req, {self.cache_hits} cached)"
                    )
                    if len(nodes) < self.page_size:
                        break
                    start += self.page_size

                await log_fn(
                    f"FMCSA: prefix '{prefix}' done — {len(seen)} unique carriers so far"
                )
        finally:
            await self.aclose()
