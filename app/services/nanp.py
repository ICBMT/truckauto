"""
NANP structural analysis.

This is the offline "does this number even exist" layer. It needs no API key and no
network call: it validates the North American Numbering Plan structure and classifies
what kind of line a number is, which is the strongest free signal about whether a
human will pick up.

All metadata (valid area codes, exchange assignments, line type) comes from the
`phonenumbers` library, which ships Google's libphonenumber numbering-plan data
offline. On top of that we add structural/pattern rules that libphonenumber does not
express, because fake or recycled lead data almost always fails them.
"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict

try:
    import phonenumbers
    from phonenumbers import (
        number_type,
        geocoder,
        carrier as pn_carrier,
        PhoneNumberType as PT,
    )
except ImportError:  # pragma: no cover - hard dependency in requirements
    phonenumbers = None

# ---------------------------------------------------------------- NANP classes
TOLL_FREE = {"800", "833", "844", "855", "866", "877", "888"}
PREMIUM_RATE = {"900"}
PERSONAL_COMM = {"500", "521", "522", "523", "533", "544", "566", "577", "588"}
NON_GEOGRAPHIC = {"600", "700", "710"}

# N11 service codes are never subscriber numbers (211, 311, 411, ... 911)
N11 = {f"{n}11" for n in range(2, 10)}

# 958 and 959 are reserved by the NANPA for test/troubleshooting numbers
TEST_EXCHANGES = {"958", "959"}

# 555-0100 through 555-0199 are permanently reserved for fictional use
FICTIONAL_EXCHANGE = "555"

SEQUENTIAL_RUNS = {
    "0123", "1234", "2345", "3456", "4567", "5678", "6789",
    "9876", "8765", "7654", "6543", "5432", "4321", "3210",
}

STATE_NAMES = {
    "Alabama": "AL", "Alaska": "AK", "Arizona": "AZ", "Arkansas": "AR",
    "California": "CA", "Colorado": "CO", "Connecticut": "CT", "Delaware": "DE",
    "District of Columbia": "DC", "Florida": "FL", "Georgia": "GA", "Hawaii": "HI",
    "Idaho": "ID", "Illinois": "IL", "Indiana": "IN", "Iowa": "IA", "Kansas": "KS",
    "Kentucky": "KY", "Louisiana": "LA", "Maine": "ME", "Maryland": "MD",
    "Massachusetts": "MA", "Michigan": "MI", "Minnesota": "MN", "Mississippi": "MS",
    "Missouri": "MO", "Montana": "MT", "Nebraska": "NE", "Nevada": "NV",
    "New Hampshire": "NH", "New Jersey": "NJ", "New Mexico": "NM", "New York": "NY",
    "North Carolina": "NC", "North Dakota": "ND", "Ohio": "OH", "Oklahoma": "OK",
    "Oregon": "OR", "Pennsylvania": "PA", "Rhode Island": "RI",
    "South Carolina": "SC", "South Dakota": "SD", "Tennessee": "TN", "Texas": "TX",
    "Utah": "UT", "Vermont": "VT", "Virginia": "VA", "Washington": "WA",
    "West Virginia": "WV", "Wisconsin": "WI", "Wyoming": "WY",
    "Puerto Rico": "PR", "Guam": "GU", "U.S. Virgin Islands": "VI",
}

LINE_LABELS = {
    "mobile": "Mobile",
    "landline": "Landline",
    "fixed_or_mobile": "Fixed or mobile",
    "voip": "VoIP",
    "toll_free": "Toll-free",
    "premium": "Premium rate",
    "personal": "Personal number",
    "uan": "Universal access (IVR)",
    "pager": "Pager",
    "voicemail": "Voicemail box",
    "shared_cost": "Shared cost",
    "unknown": "Unknown",
}

@dataclass
class PhoneAnalysis:
    raw: str = ""
    e164: str = ""
    national: str = ""            # 10 digits for NANP
    npa: str = ""
    nxx: str = ""
    line: str = "unknown"
    valid: bool = False
    possible: bool = False
    country: str = ""
    region_state: str = ""
    region_city: str = ""
    carrier_name: str = ""
    issues: list[str] = field(default_factory=list)     # hard failures
    flags: list[str] = field(default_factory=list)      # soft anomalies
    plausibility: int = 0                               # 0-100 structural score

    def to_dict(self) -> dict:
        return asdict(self)

    @property
    def pretty(self) -> str:
        if phonenumbers and self.e164:
            try:
                return phonenumbers.format_number(
                    phonenumbers.parse(self.e164, None),
                    phonenumbers.PhoneNumberFormat.NATIONAL,
                )
            except Exception:
                pass
        return self.e164 or self.raw

def _classify(parsed) -> str:
    """Map libphonenumber's number type onto our coarse line classes."""
    if phonenumbers is None:
        return "unknown"
    try:
        npa = str(parsed.national_number)[:3]
    except Exception:
        npa = ""
    if npa in TOLL_FREE:
        return "toll_free"
    if npa in PREMIUM_RATE:
        return "premium"
    if npa in PERSONAL_COMM:
        return "personal"
    if npa in NON_GEOGRAPHIC:
        return "uan" if npa == "710" else "unknown"
    try:
        t = number_type(parsed)
    except Exception:
        return "unknown"
    return {
        PT.MOBILE: "mobile",
        PT.FIXED_LINE: "landline",
        PT.FIXED_LINE_OR_MOBILE: "fixed_or_mobile",
        PT.VOIP: "voip",
        PT.TOLL_FREE: "toll_free",
        PT.PREMIUM_RATE: "premium",
        PT.PERSONAL_NUMBER: "personal",
        PT.UAN: "uan",
        PT.PAGER: "pager",
        PT.VOICEMAIL: "voicemail",
        PT.SHARED_COST: "shared_cost",
    }.get(t, "unknown")

def _pattern_flags(national: str) -> tuple[list[str], list[str]]:
    """Structural red flags computed on the raw 10-digit national number."""
    issues: list[str] = []
    flags: list[str] = []
    if len(national) != 10:
        return issues, flags

    npa, nxx, line = national[:3], national[3:6], national[6:]

    # --- hard structural failures -------------------------------------------------
    if national != "0" and len(set(national)) == 1:
        issues.append("Every digit is identical — placeholder or fake number.")

    if npa in N11:
        issues.append(f"{npa} is an N11 service code, not an area code.")

    if nxx in TEST_EXCHANGES:
        issues.append(f"Exchange {nxx} is reserved by NANPA for test numbers.")

    if nxx == FICTIONAL_EXCHANGE and line.isdigit() and 100 <= int(line) <= 199:
        issues.append("555-01XX is reserved for fictional use — never a real subscriber.")

    if nxx == FICTIONAL_EXCHANGE and not (line.isdigit() and 100 <= int(line) <= 199):
        flags.append("555 exchange outside the reserved block is rarely assigned.")

    if nxx[0] in "01":
        issues.append(f"Exchange {nxx} starts with 0 or 1, which is not assignable.")
    if nxx[1:] == "11":
        issues.append(f"Exchange {nxx} is an N11 service code.")

    # --- soft anomalies -----------------------------------------------------------
    if len(set(line)) == 1:
        flags.append(f"Last four digits repeat ({line}) — common in fabricated data.")
    if line in SEQUENTIAL_RUNS:
        flags.append(f"Last four digits run in sequence ({line}) — common in fabricated data.")
    if national == national[::-1]:
        flags.append("Number is a palindrome — typical of test data.")
    for d in set(national):
        if national.count(d) >= 6:
            flags.append(f"Digit {d} appears {national.count(d)} times.")
            break
    if nxx == "000":
        issues.append("Exchange 000 is not assignable.")

    return issues, flags

def analyze(raw: str) -> PhoneAnalysis:
    """Full offline structural analysis of one phone number."""
    out = PhoneAnalysis(raw=(raw or "").strip())
    if not out.raw:
        out.issues.append("No phone number supplied.")
        return out

    if phonenumbers is None:  # pragma: no cover
        out.issues.append("phonenumbers library unavailable — install requirements.")
        return out

    parsed = None
    for region in ("US", None):
        try:
            candidate = phonenumbers.parse(out.raw, region)
        except Exception:
            continue
        if phonenumbers.is_possible_number(candidate):
            parsed = candidate
            break
        parsed = parsed or candidate

    if parsed is None:
        out.issues.append("Could not parse this as a phone number.")
        return out

    out.possible = phonenumbers.is_possible_number(parsed)
    out.valid = phonenumbers.is_valid_number(parsed)
    out.country = phonenumbers.region_code_for_number(parsed) or ""

    try:
        out.e164 = phonenumbers.format_number(parsed, phonenumbers.PhoneNumberFormat.E164)
        out.national = str(parsed.national_number)
    except Exception:
        out.e164 = ""

    if len(out.national) == 10:
        out.npa, out.nxx = out.national[:3], out.national[3:6]

    out.line = _classify(parsed)

    try:
        desc = geocoder.description_for_number(parsed, "en") or ""
        out.region_city = desc
        out.region_state = STATE_NAMES.get(desc, "")
    except Exception:
        pass
    try:
        out.carrier_name = pn_carrier.name_for_number(parsed, "en") or ""
    except Exception:
        pass

    issues, flags = _pattern_flags(out.national)
    out.issues.extend(issues)
    out.flags.extend(flags)

    if not out.possible:
        out.issues.append("Wrong digit count for the region — not a dialable number.")
    elif not out.valid:
        out.issues.append("Area code / exchange is not assigned in the NANP.")

    # ---- structural plausibility score ------------------------------------------
    score = 100 if out.valid else 0
    score -= 16 * len([f for f in out.flags if f])
    if out.line in ("toll_free", "premium", "personal", "uan", "pager", "voicemail"):
        score -= 10
    score = max(0, min(100, score))
    if out.issues:
        score = 0
    out.plausibility = score
    return out

def is_callable_consumer_line(line: str) -> bool:
    """True when the line class can plausibly reach a person who picks up."""
    return line in ("mobile", "fixed_or_mobile", "landline", "voip", "unknown")

def summarize(analysis: PhoneAnalysis) -> str:
    if analysis.issues:
        return analysis.issues[0]
    if analysis.flags:
        return analysis.flags[0]
    return f"Structurally valid {LINE_LABELS.get(analysis.line, analysis.line).lower()} number."
