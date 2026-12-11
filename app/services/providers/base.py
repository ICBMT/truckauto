"""Provider contract + record normalization."""
from __future__ import annotations

import re
from typing import Any, AsyncIterator, Callable, Awaitable

PROVIDERS: dict[str, type["BaseProvider"]] = {}


def register(cls: type["BaseProvider"]) -> type["BaseProvider"]:
    PROVIDERS[cls.name] = cls
    return cls


def get_provider(name: str, params: dict | None = None) -> "BaseProvider | None":
    cls = PROVIDERS.get(name)
    return cls(params) if cls else None


def clean(value: Any) -> str:
    if value is None:
        return ""
    return re.sub(r"\s+", " ", str(value)).strip()


OPERATION_LABELS = {
    "A": "Interstate",
    "B": "Intrastate hazmat",
    "C": "Intrastate",
}


def _iso_date(value: Any) -> str:
    """FMCSA dates arrive as YYYYMMDD (sometimes with a trailing time). Normalise."""
    text = clean(value)
    if not text:
        return ""
    digits = re.sub(r"\D", "", text)
    if len(digits) >= 8 and text[:8].isdigit():
        return f"{digits[:4]}-{digits[4:6]}-{digits[6:8]}"
    return text[:10]


def _authority(raw: dict) -> str:
    """
    Reduce the census authority signals to one status.

    The MC docket status is the sharper signal when a docket exists (a carrier can hold
    an active USDOT number while its operating authority lapsed), so it wins. Otherwise
    the USDOT registration status is used:

        A = active   I = inactive   P = pending
    """
    docket = clean(raw.get("docket1"))
    docket_status = clean(raw.get("docket1_status_code")).upper()
    status = clean(raw.get("status_code")).upper()

    if status == "A":
        # An active USDOT registration still means nothing if the MC authority lapsed.
        if docket and docket_status in ("I", "INACTIVE", "R", "REVOKED"):
            return "N"
        return "Y"
    if status == "I":
        return "N"
    if status == "P":
        return "PENDING"

    # No USDOT status column (census CSV or another source): fall back to the docket.
    if docket and docket_status in ("A", "ACTIVE"):
        return "Y"
    if docket and docket_status in ("I", "INACTIVE", "R", "REVOKED"):
        return "N"

    return clean(raw.get("authority_status") or raw.get("allowedToOperate")
                 or raw.get("ALLOWED_TO_OPERATE") or raw.get("authorized"))


def normalize_record(raw: dict) -> dict:
    """
    Map any provider's row onto the canonical carrier fields.

    Handles the US DOT census schema (snake_case, as published on the portal) and the
    header aliases used by census CSV extracts.
    """
    def pick(*keys, default=""):
        for k in keys:
            if k in raw:
                value = raw[k]
                if value is not None and value != "":
                    return value
        return default

    def number(*keys) -> int:
        value = pick(*keys, default=0)
        try:
            return int(float(str(value).replace(",", "") or 0))
        except (TypeError, ValueError):
            return 0

    # ---- contact ------------------------------------------------------------
    business_phone = clean(pick("phone", "telephone", "TELEPHONE", "phone_number", "business_phone"))
    cell_phone = clean(pick("cell_phone", "cellPhone", "CELL_PHONE"))
    phone = business_phone or cell_phone
    phone_is_cell = bool(cell_phone) and not business_phone

    digits = re.sub(r"\D", "", phone)
    if len(digits) == 10:
        phone = f"({digits[:3]}) {digits[3:6]}-{digits[6:]}"
    elif len(digits) == 11 and digits.startswith("1"):
        phone = f"({digits[1:4]}) {digits[4:7]}-{digits[7:]}"

    email = clean(pick("email", "email_address", "emailAddress", "EMAIL_ADDRESS"))

    # ---- identity -----------------------------------------------------------
    dot = re.sub(r"\D", "", clean(pick("dot_number", "dotNumber", "DOT_NUMBER", "usdot")))
    name = clean(pick("company_name", "legalName", "LEGAL_NAME", "legal_name", "carrier_name", "name"))
    dba = clean(pick("dba_name", "dbaName", "DBA_NAME"))

    docket = clean(pick("docket1"))
    prefix = clean(pick("docket1prefix")).upper() or "MC"
    mc = clean(pick("mc_number", "mcNumber", "MC_NUMBER", "docket"))
    if docket and not mc:
        mc = f"{prefix}{re.sub(r'[^0-9A-Za-z]', '', docket)}"
    elif mc and not mc.upper().startswith(("MC", "FF", "MX")):
        mc = "MC" + re.sub(r"\D", "", mc)

    # The census names the officer FMCSA holds responsible — the person to ask for.
    officer = clean(pick("company_officer_1", "companyOfficer1", "contact_name", "driver_name"))
    driver_name = officer or dba or name or "Unknown carrier"

    # ---- registry state -----------------------------------------------------
    operation_code = clean(pick("carrier_operation", "carrierOperation")).upper()[:1]
    operation = OPERATION_LABELS.get(operation_code, clean(pick("carrier_operation", "carrierOperation")))

    state = clean(pick("home_base_state", "phyState", "PHY_STATE", "phy_state", "carrier_mailing_state", "state"))
    city = clean(pick("home_base_city", "phyCity", "PHY_CITY", "phy_city", "carrier_mailing_city", "city"))

    source = clean(pick("source")) or "unknown"
    detail_bits = [
        clean(pick("source_detail")),
        operation,
        ("cell number on file" if phone_is_cell else ""),
        (f"MC {docket} {clean(pick('docket1_status_code')).upper()}" if docket else ""),
        clean(pick("business_org_desc")),
    ]
    source_detail = " · ".join(b for b in detail_bits if b)[:240]

    return {
        "external_id": clean(pick("external_id")) or (f"DOT{dot}" if dot else ""),
        "driver_name": driver_name[:160],
        "company_name": (name or dba)[:200],
        "phone": phone,
        "email": email,
        "mc_number": mc[:32],
        "dot_number": dot,
        "truck_type": clean(pick("truck_type", "equipment_type", "equipment")) or "",
        "equipment": clean(pick("equipment")),
        "home_base_city": city[:80],
        "home_base_state": state.upper()[:8],
        "authority_status": _authority(raw),
        "oos_date": _iso_date(pick("oos_date", "oosDate", "OOS_DATE")),
        "mcs150_date": _iso_date(pick("mcs150_date", "mcs150Date", "MCS150_DATE")),
        "power_units": number("power_units", "powerUnits", "POWER_UNITS"),
        "drivers": number("drivers", "totalDrivers", "total_drivers", "TOTAL_DRIVERS", "driver_inter_total"),
        "source": source,
        "source_detail": source_detail,
    }


class BaseProvider:
    name: str = "base"
    label: str = "Base provider"
    description: str = ""
    requires_key: bool = False
    needs_config: bool = False

    def __init__(self, params: dict | None = None):
        self.params = params or {}

    async def available(self) -> tuple[bool, str]:
        """Can this provider run right now? Returns (ok, reason)."""
        return True, ""

    async def stream(
        self,
        stop: Callable[[], Awaitable[bool]],
        log: Callable[[str], Awaitable[None]],
    ) -> AsyncIterator[dict]:
        raise NotImplementedError
