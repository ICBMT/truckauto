"""
Census CSV provider — streams a carrier census file you already have.

Useful when you don't want an API key, or when you've downloaded a full census extract
from FMCSA's SAFER/SMS download pages. Drop the file in ``data/census/`` and start a
harvest; the job pages through it and, in continuous mode, re-reads it to refresh
carrier status.

Headers are matched case-insensitively against the FMCSA census naming plus common
variants (DOT_NUMBER / dot / USDOT, LEGAL_NAME / company, TELEPHONE / phone, ...).
"""
from __future__ import annotations

import asyncio
import csv
from pathlib import Path
from typing import AsyncIterator

from app.services.providers.base import BaseProvider, register

from app.config import settings

CENSUS_DIR = settings.census_dir

ALIASES = {
    "dot_number": ["dot_number", "dot", "usdot", "usdot_number", "dotnumber"],
    "mc_number": ["mc_number", "mc", "mc#", "docket", "docket_number"],
    "legalName": ["legal_name", "company_name", "company", "carrier", "legalname", "name"],
    "dba_name": ["dba_name", "dba", "dbname"],
    "telephone": ["telephone", "phone", "phone_number", "phone_no", "tel"],
    "cell_phone": ["cell_phone", "cell", "cellphone", "cell_phone_number"],
    "email": ["email", "email_address", "emailaddress"],
    "company_officer_1": ["company_officer_1", "company_officer", "officer", "contact_name", "contact"],
    "status_code": ["status_code", "usdot_status", "status"],
    "docket1": ["docket1", "docket_number", "mc_docket"],
    "docket1prefix": ["docket1prefix", "docket_prefix"],
    "docket1_status_code": ["docket1_status_code", "docket_status"],
    "phyCity": ["phy_city", "city", "physical_city"],
    "phyState": ["phy_state", "state", "physical_state", "st"],
    "allowedToOperate": ["allowed_to_operate", "authorized", "auth", "authority_status", "operating_status"],
    "oosDate": ["oos_date", "out_of_service_date", "oosdate"],
    "mcs150_date": ["mcs150_date", "mcs_150_date", "mcs150date", "mcs_150_outdated"],
    "power_units": ["power_units", "powerunits", "trucks", "units"],
    "totalDrivers": ["total_drivers", "drivers", "totaldrivers", "driver_count"],
    "carrierOperation": ["carrier_operation", "operation", "equipment_type", "truck_type"],
}


@register
class CensusCSVProvider(BaseProvider):
    name = "census_csv"
    label = "Census CSV file"
    description = (
        "Streams a carrier census CSV you supply (e.g. an FMCSA census extract) from data/census/."
    )
    needs_config = True

    def __init__(self, params: dict | None = None):
        super().__init__(params)
        self.filename = (self.params.get("file") or "").strip()

    def _available_files(self) -> list[str]:
        if not CENSUS_DIR.exists():
            return []
        return sorted(p.name for p in CENSUS_DIR.glob("*.csv"))

    async def available(self) -> tuple[bool, str]:
        files = self._available_files()
        if not files:
            return False, f"No CSV files found in {CENSUS_DIR}/. Drop a census file there first."
        if self.filename and self.filename not in files:
            return False, f"{self.filename} not found in {CENSUS_DIR}/."
        return True, ""

    def _path(self) -> Path | None:
        files = self._available_files()
        if not files:
            return None
        chosen = self.filename if self.filename in files else files[0]
        return CENSUS_DIR / chosen

    def _build_header_map(self, fieldnames: list[str]) -> dict[str, str]:
        lowered = {(f or "").strip().lower(): f for f in fieldnames}
        resolved: dict[str, str] = {}
        for canonical, options in ALIASES.items():
            for opt in options:
                if opt in lowered:
                    resolved[canonical] = lowered[opt]
                    break
        return resolved

    async def stream(self, stop, log) -> AsyncIterator[dict]:
        path = self._path()
        if not path:
            await log("CSV: no census file available")
            return
        await log(f"CSV: streaming {path.name} ({path.stat().st_size/1024:.0f} KB)")

        seen: set[str] = set()
        with path.open("r", encoding="utf-8-sig", errors="replace", newline="") as fh:
            sample = fh.read(8192)
            fh.seek(0)
            try:
                dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
            except csv.Error:
                dialect = csv.excel
            reader = csv.DictReader(fh, dialect=dialect)
            if not reader.fieldnames:
                await log("CSV: file has no header row — aborting")
                return
            hmap = self._build_header_map(reader.fieldnames)
            missing = [k for k in ("dot_number", "legalName", "telephone") if k not in hmap]
            if missing:
                await log(f"CSV: could not map required columns {missing}. Found: {reader.fieldnames[:12]}")

            row_no = 0
            for row in reader:
                if await stop():
                    return
                row_no += 1
                rec = {canonical: row.get(src, "") for canonical, src in hmap.items()}
                rec["source"] = "census_csv"
                rec["source_detail"] = path.name
                key = (rec.get("dot_number") or "").strip() or (rec.get("legalName") or "").strip()
                if not key or key in seen:
                    continue
                seen.add(key)
                yield rec

                if row_no % 500 == 0:
                    await log(f"CSV: {row_no} rows read, {len(seen)} unique carriers")
                    await asyncio.sleep(0)

        await log(f"CSV: finished {path.name} — {len(seen)} unique carriers read")
