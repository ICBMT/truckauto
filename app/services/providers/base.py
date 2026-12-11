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


def normalize_record(raw: dict) -> dict:
    """Map any provider's dict onto the canonical carrier fields."""
    def pick(*keys, default=""):
        for k in keys:
            if k in raw and raw[k] not in (None, ""):
                return raw[k]
        return default

    units = pick("power_units", "powerUnits", "POWER_UNITS", default=0)
    drivers = pick("drivers", "totalDrivers", "TOTAL_DRIVERS", default=0)
    try:
        units = int(float(str(units).replace(",", "") or 0))
    except (TypeError, ValueError):
        units = 0
    try:
        drivers = int(float(str(drivers).replace(",", "") or 0))
    except (TypeError, ValueError):
        drivers = 0

    phone = clean(pick("phone", "telephone", "TELEPHONE", "phone_number"))
    # FMCSA renders numbers as 10 bare digits; make them readable for humans.
    digits = re.sub(r"\D", "", phone)
    if len(digits) == 10:
        phone = f"({digits[:3]}) {digits[3:6]}-{digits[6:]}"
    elif len(digits) == 11 and digits.startswith("1"):
        phone = f"({digits[1:4]}) {digits[4:7]}-{digits[7:]}"

    dot = clean(pick("dot_number", "dotNumber", "DOT_NUMBER", "usdot"))
    dot = re.sub(r"\D", "", dot)
    mc = clean(pick("mc_number", "mcNumber", "MC_NUMBER", "docket"))
    if mc and not mc.upper().startswith("MC"):
        mc = "MC" + re.sub(r"\D", "", mc)

    name = clean(pick("company_name", "legalName", "LEGAL_NAME", "legal_name", "carrier_name", "name"))
    dba = clean(pick("dba_name", "dbaName", "DBA_NAME"))

    return {
        "external_id": clean(pick("external_id")) or (f"DOT{dot}" if dot else ""),
        "driver_name": clean(pick("driver_name", "contact_name")) or dba or name or "Unknown carrier",
        "company_name": name or dba,
        "phone": phone,
        "email": clean(pick("email", "emailAddress", "EMAIL_ADDRESS")),
        "mc_number": mc,
        "dot_number": dot,
        "truck_type": clean(pick("truck_type", "carrierOperation", "equipment")) or "Dry Van",
        "equipment": clean(pick("equipment")),
        "home_base_city": clean(pick("home_base_city", "phyCity", "PHY_CITY", "city")),
        "home_base_state": clean(pick("home_base_state", "phyState", "PHY_STATE", "state")).upper()[:8],
        "authority_status": clean(pick("authority_status", "allowedToOperate", "ALLOWED_TO_OPERATE", "authorized")),
        "oos_date": clean(pick("oos_date", "oosDate", "OOS_DATE")),
        "mcs150_date": clean(pick("mcs150_date", "mcs150Date", "MCS150_DATE")),
        "power_units": units,
        "drivers": drivers,
        "source": clean(pick("source")) or "unknown",
        "source_detail": clean(pick("source_detail")),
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
