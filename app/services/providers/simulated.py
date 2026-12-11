"""
Synthetic provider — clearly-labelled demo data.

This exists so the harvest pipeline, the risk engine and the UI can be exercised
end-to-end without an FMCSA key. Every record it produces is marked
``source="simulated"`` and the UI renders those rows with a SIMULATED badge.

It is NOT a source of real carriers. Nothing here should ever be dialed.
"""
from __future__ import annotations

import asyncio
import random
import time
from typing import AsyncIterator

from app.services.providers.base import BaseProvider, register

# Real area codes per state so region checks behave realistically.
AREA_CODES = {
    "TX": ["214", "469", "972", "713", "832", "817", "956"],
    "GA": ["404", "470", "678", "770", "912"],
    "IL": ["312", "773", "847", "630"],
    "AZ": ["602", "480", "623", "928"],
    "TN": ["615", "901", "865", "423"],
    "OH": ["614", "216", "513", "937"],
    "CO": ["303", "720", "719", "970"],
    "NC": ["704", "980", "919", "336"],
    "MO": ["816", "314", "417", "573"],
    "IN": ["317", "765", "812", "219"],
    "CA": ["213", "415", "559", "916", "619"],
    "FL": ["305", "954", "813", "407", "904"],
    "PA": ["215", "412", "717", "610"],
    "NJ": ["201", "609", "732", "973"],
    "MI": ["313", "616", "734", "989"],
    "WA": ["206", "509", "425", "360"],
    "AR": ["501", "479", "870"],
    "KY": ["502", "859", "270"],
    "VA": ["804", "703", "434"],
    "NY": ["212", "718", "716", "518"],
}

CITIES = {
    "TX": ["Dallas", "Houston", "Laredo", "Fort Worth", "San Antonio", "El Paso"],
    "GA": ["Atlanta", "Savannah", "Macon", "Augusta", "Columbus"],
    "IL": ["Chicago", "Joliet", "Peoria", "Rockford"],
    "AZ": ["Phoenix", "Tucson", "Mesa", "Yuma"],
    "TN": ["Memphis", "Nashville", "Knoxville", "Chattanooga"],
    "OH": ["Columbus", "Cleveland", "Cincinnati", "Toledo"],
    "CO": ["Denver", "Colorado Springs", "Aurora", "Pueblo"],
    "NC": ["Charlotte", "Raleigh", "Greensboro", "Durham"],
    "MO": ["Kansas City", "St. Louis", "Springfield", "Joplin"],
    "IN": ["Indianapolis", "Fort Wayne", "Evansville", "Gary"],
    "CA": ["Los Angeles", "Fresno", "Sacramento", "San Diego", "Stockton"],
    "FL": ["Miami", "Jacksonville", "Tampa", "Orlando"],
    "PA": ["Philadelphia", "Pittsburgh", "Allentown", "Harrisburg"],
    "NJ": ["Newark", "Trenton", "Camden", "Edison"],
    "MI": ["Detroit", "Grand Rapids", "Lansing", "Flint"],
    "WA": ["Seattle", "Spokane", "Tacoma", "Yakima"],
    "AR": ["Little Rock", "Fort Smith", "Jonesboro"],
    "KY": ["Louisville", "Lexington", "Bowling Green"],
    "VA": ["Richmond", "Norfolk", "Roanoke"],
    "NY": ["New York", "Buffalo", "Rochester", "Syracuse"],
}

TRUCK_TYPES = ["Dry Van", "Reefer", "Flatbed", "Step Deck", "Tanker", "Power Only", "Hotshot", "Box Truck"]

PREFIX = ["Iron", "Blue", "Sun", "North", "Rapid", "Cedar", "Steel", "Gulf", "Summit", "Red",
          "Horizon", "Delta", "Pioneer", "Eagle", "Copper", "Lone", "Cross", "Twin", "Prime", "Liberty"]
SUFFIX = ["line", "ridge", "belt", "gate", "haul", "creek", "path", "coast", "lane", "oak"]
FORM = ["Logistics", "Carriers", "Freight", "Transport", "Trucking", "Haulers", "Express", "Lines", "LLC"]


@register
class SimulatedProvider(BaseProvider):
    name = "simulated"
    label = "Simulated demo feed"
    description = (
        "Generates realistic synthetic carriers (marked SIMULATED in the UI) so you can watch the "
        "risk engine work end-to-end. Not real people — never dial these numbers."
    )

    def __init__(self, params: dict | None = None):
        super().__init__(params)
        self.seed = int(self.params.get("seed") or 7)
        # Unique DOT block per run so a second harvest adds carriers instead of
        # colliding with the first (dedupe matches on DOT number).
        self.base_dot = 2_000_000 + (int(time.time()) % 5_000_000)
        self.delay = float(self.params.get("delay_seconds") or 0.05)
        self.states = [s for s in (self.params.get("states") or []) if s in AREA_CODES] or list(AREA_CODES)

    async def available(self) -> tuple[bool, str]:
        return True, ""

    def _phone(self, rng: random.Random, state: str) -> str | None:
        """Mostly plausible numbers, with a realistic tail of junk."""
        area = rng.choice(AREA_CODES[state])
        roll = rng.random()
        if roll < 0.04:
            return f"({area}) 555-01{rng.randint(10, 99):02d}"      # fictional block
        if roll < 0.06:
            return f"({area}) 555-{rng.randint(1000, 9999):04d}"     # unassigned 555 exchange
        if roll < 0.08:
            return None                                               # no number on file
        if roll < 0.11:
            return f"({area}) {rng.randint(200,999)}-0000"            # suspicious pattern
        nxx = rng.randint(200, 999)
        while nxx % 100 == 11:
            nxx = rng.randint(200, 999)
        return f"({area}) {nxx}-{rng.randint(1000, 9999)}"

    def _record(self, rng: random.Random, seq: int) -> dict:
        state = rng.choice(self.states)
        city = rng.choice(CITIES[state])
        company = f"{rng.choice(PREFIX)}{rng.choice(SUFFIX)} {rng.choice(FORM)}"
        dot = self.base_dot + seq
        units = rng.choices([1, 2, 3, 5, 12, 40, 0], weights=[46, 14, 10, 10, 8, 6, 6])[0]

        # Authority: mostly active, with a meaningful dead tail
        authority_roll = rng.random()
        if authority_roll < 0.62:
            authority = "Y"
        elif authority_roll < 0.80:
            authority = "N"
        elif authority_roll < 0.88:
            authority = "X"
        else:
            authority = ""

        mcs_months = rng.choices(
            [3, 9, 15, 23, 30, 45, 70, 110],
            weights=[14, 18, 16, 12, 12, 12, 10, 6],
        )[0]
        year, month = 2026, 12 - mcs_months
        while month <= 0:
            month += 12
            year -= 1
        mcs_date = f"{year}-{month:02d}-{rng.randint(1,28):02d}"

        oos = ""
        if rng.random() < 0.07:
            oos = f"{rng.randint(2019, 2025)}-{rng.randint(1,12):02d}-{rng.randint(1,28):02d}"

        return {
            "dot_number": str(dot),
            "mc_number": f"MC{rng.randint(100000, 999999)}",
            "legalName": company.upper(),
            "dba_name": company if rng.random() < 0.4 else "",
            "telephone": self._phone(rng, state) or "",
            "phyCity": city,
            "phyState": state,
            "allowedToOperate": authority,
            "oosDate": oos,
            "mcs150_date": mcs_date,
            "powerUnits": units,
            "totalDrivers": units if units else 0,
            "carrierOperation": rng.choice(TRUCK_TYPES),
            "source": "simulated",
            "source_detail": "synthetic demo feed",
        }

    async def stream(self, stop, log) -> AsyncIterator[dict]:
        rng = random.Random(self.seed)
        await log("SIMULATED: generating synthetic carriers — these are not real companies")
        seq = 0
        while True:
            if await stop():
                return
            seq += 1
            yield self._record(rng, seq)
            if self.delay:
                await asyncio.sleep(self.delay)
