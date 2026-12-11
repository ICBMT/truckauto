"""
FMCSA QCMobile provider — the real data source.

The Federal Motor Carrier Safety Administration publishes a free public API for the
motor carrier census: legal name, DBA, physical address, **published business phone**,
operating-authority status, out-of-service date, MCS-150 filing date, power units and
driver counts.

Why this matters for your goal: this is the only free, authoritative, lawful source of
carrier contact data. It contains *business* lines from the public registry — not
scraped personal mobiles. Combined with the risk engine, "authority revoked" or an
MCS-150 filed four years ago tells you the company probably shut down, which is the
realistic version of "this number won't be answered".

Get a free web key at https://mobile.fmcsa.dot.gov/QCDevsite/ and set:

    FMCSA_WEBKEY=your-key

Docs: https://mobile.fmcsa.dot.gov/QCDevsite/docs/qcApi
"""
from __future__ import annotations

import asyncio
import os
import string
from typing import AsyncIterator

import httpx

from app.services.providers.base import BaseProvider, register, clean

BASE_URL = os.getenv("FMCSA_BASE_URL", "https://mobile.fmcsa.dot.gov/qc/services")


def _prefixes() -> list[str]:
    """Name-prefix sweep used to enumerate the census without a bulk endpoint."""
    return [c for c in string.ascii_uppercase] + [a + b for a in "ABCDEFGH" for b in string.ascii_uppercase]


@register
class FMCSAProvider(BaseProvider):
    name = "fmcsa"
    label = "FMCSA QCMobile (live registry)"
    description = (
        "Streams carriers straight from the FMCSA motor carrier census — authority status, "
        "MCS-150 dates, fleet size and published business phone numbers."
    )
    requires_key = True

    def __init__(self, params: dict | None = None):
        super().__init__(params)
        self.key = (self.params.get("webKey") or os.getenv("FMCSA_WEBKEY", "")).strip()
        self.page_size = int(self.params.get("page_size") or 50)
        self.delay = float(self.params.get("delay_seconds") or 1.1)  # stay under rate limits
        self.state = (self.params.get("state") or "").strip().upper()

    async def available(self) -> tuple[bool, str]:
        if not self.key:
            return False, "FMCSA_WEBKEY is not set. Get a free key at mobile.fmcsa.dot.gov/QCDevsite"
        return True, ""

    def _carrier_from(self, node: dict) -> dict | None:
        """FMCSA wraps each carrier as {"carrier": {...}} or returns it flat."""
        carrier = node.get("carrier") if isinstance(node, dict) else None
        if not isinstance(carrier, dict):
            carrier = node if isinstance(node, dict) else None
        if not carrier:
            return None
        if not carrier.get("legalName") and not carrier.get("dotNumber"):
            return None
        return {
            "dot_number": carrier.get("dotNumber"),
            "mc_number": carrier.get("mcNumber"),
            "legalName": carrier.get("legalName"),
            "dba_name": carrier.get("dbaName"),
            "telephone": carrier.get("telephone"),
            "email": carrier.get("emailAddress"),
            "phyCity": carrier.get("phyCity"),
            "phyState": carrier.get("phyState"),
            "allowedToOperate": carrier.get("allowedToOperate"),
            "oosDate": carrier.get("oosDate"),
            "mcs150Date": carrier.get("mcs150Date"),
            "powerUnits": carrier.get("powerUnits"),
            "totalDrivers": carrier.get("totalDrivers"),
            "carrierOperation": (carrier.get("carrierOperation") or {}).get("carrierOperationDesc")
            if isinstance(carrier.get("carrierOperation"), dict) else carrier.get("carrierOperation"),
            "source": "fmcsa",
            "source_detail": "FMCSA QCMobile census",
        }

    async def _fetch(self, client: httpx.AsyncClient, path: str, params: dict) -> list[dict]:
        url = f"{BASE_URL}/{path.lstrip('/')}"
        query = {**params, "webKey": self.key}
        resp = await client.get(url, params=query)
        if resp.status_code == 401 or resp.status_code == 403:
            raise PermissionError("FMCSA rejected the web key (401/403). Check FMCSA_WEBKEY.")
        if resp.status_code == 404:
            return []
        resp.raise_for_status()
        try:
            payload = resp.json()
        except ValueError:
            return []
        content = payload.get("content")
        if content is None:
            return []
        if isinstance(content, dict):
            nodes = [content]
        elif isinstance(content, list):
            nodes = content
        else:
            return []
        out = []
        for node in nodes:
            rec = self._carrier_from(node)
            if rec:
                out.append(rec)
        return out

    async def stream(self, stop, log) -> AsyncIterator[dict]:
        seen: set[str] = set()
        prefixes = _prefixes()
        async with httpx.AsyncClient(timeout=20, headers={"Accept": "application/json"}) as client:
            await log(f"FMCSA: sweeping {len(prefixes)} name prefixes, {self.page_size} rows per page")

            for prefix in prefixes:
                if await stop():
                    return
                start = 1
                while True:
                    if await stop():
                        return
                    try:
                        batch = await self._fetch(
                            client,
                            f"carriers/name/{prefix}",
                            {"start": start, "size": self.page_size},
                        )
                    except PermissionError as exc:
                        await log(f"FMCSA: {exc}")
                        return
                    except Exception as exc:  # network, timeout, rate limit
                        await log(f"FMCSA: request failed for '{prefix}' page {start}: {exc}")
                        await asyncio.sleep(2.0)
                        break

                    if not batch:
                        break

                    fresh = 0
                    for rec in batch:
                        dot = clean(rec.get("dot_number"))
                        key = dot or clean(rec.get("legalName"))
                        if not key or key in seen:
                            continue
                        seen.add(key)
                        fresh += 1
                        yield rec

                    await log(f"FMCSA: '{prefix}' page {start} → {fresh} new records")
                    if len(batch) < self.page_size:
                        break
                    start += self.page_size
                    await asyncio.sleep(self.delay)

                await asyncio.sleep(self.delay)

            await log("FMCSA: name sweep complete — looping again to pick up registry changes")
