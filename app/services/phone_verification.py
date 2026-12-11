"""
Phone number verification service.

Two layers:
1. Heuristic (always available, no API key): E.164 / NANP validation via `phonenumbers`,
   format checks, and an answerability score. This catches malformed / impossible numbers
   but CANNOT prove a number is currently connected or will be answered.

2. Twilio Lookup API v2 (optional, needs TWILIO_ACCOUNT_SID / TWILIO_AUTH_TOKEN):
   Live carrier lookup + line-type intelligence + disconnected-status check.
   This is the only way to get a real "is this number disconnected / VoIP / landline vs mobile"
   signal. Even with Twilio, no API can guarantee a human will answer — answerability is
   probabilistic (mobile > landline, time-of-day, prior call outcomes).

Compliance: only verify / contact numbers you have a lawful basis to contact
(your own carrier list, referrals, opted-in contacts). Respect TCPA, state DNC lists,
and carrier opt-outs. Never import scraped personal data.
"""
import os
import re
from datetime import datetime

try:
    import phonenumbers
    from phonenumbers import geocoder, carrier as pn_carrier, number_type, PhoneNumberType
except ImportError:
    phonenumbers = None

# NANP area codes that are known-invalid / fictional (555-01XX range etc.)
FICTIONAL_RE = re.compile(r"55501\d{2}$")

def normalize_phone(raw: str) -> tuple[str, str]:
    """Return (display, E.164). Display is the raw input trimmed."""
    raw = (raw or "").strip()
    if not raw:
        return "", ""
    if phonenumbers:
        try:
            # Default region US for NANP numbers
            parsed = phonenumbers.parse(raw, "US")
            if phonenumbers.is_valid_number(parsed):
                return raw, phonenumbers.format_number(parsed, phonenumbers.PhoneFormat.E164)
            # Even if not valid, still produce E164 if parseable
            try:
                return raw, phonenumbers.format_number(parsed, phonenumbers.PhoneFormat.E164)
            except Exception:
                return raw, ""
        except Exception:
            pass
    # Fallback: strip non-digits
    digits = re.sub(r"\D", "", raw)
    if len(digits) == 10:
        return raw, f"+1{digits}"
    if len(digits) == 11 and digits.startswith("1"):
        return raw, f"+{digits}"
    if raw.startswith("+"):
        return raw, raw
    return raw, ""

def heuristic_verify(raw: str) -> dict:
    display, e164 = normalize_phone(raw)
    result = {
        "phone": display,
        "phone_e164": e164,
        "valid": False,
        "phone_status": "invalid",
        "phone_type": "unknown",
        "phone_carrier": "",
        "answerability_score": 0,
        "detail": "",
        "source": "heuristic",
    }
    if not raw or not e164:
        result["detail"] = "Empty or unparseable number."
        return result
    if FICTIONAL_RE.search(e164):
        result["detail"] = "Fictional / directory-assistance range (555-01XX) — not a real subscriber number."
        return result
    if not phonenumbers:
        # No phonenumbers lib: basic NANP length check
        digits = re.sub(r"\D", "", e164)
        if len(digits) == 11 and digits[0] == "1":
            result["valid"] = True
            result["phone_status"] = "verified"
            result["answerability_score"] = 55
            result["detail"] = "Basic NANP format OK (heuristic only — connect Twilio for live carrier/disconnect check)."
        else:
            result["detail"] = "Does not look like a valid NANP number."
        return result
    try:
        parsed = phonenumbers.parse(e164, None)
    except Exception as e:
        result["detail"] = f"Parse error: {e}"
        return result
    possible = phonenumbers.is_possible_number(parsed)
    valid = phonenumbers.is_valid_number(parsed)
    if not possible:
        result["detail"] = "Number is not possible for its region (wrong length / prefix)."
        return result
    if not valid:
        result["detail"] = "Number fails NANP validity checks (area code / exchange invalid)."
        return result
    # Valid format
    result["valid"] = True
    result["phone_status"] = "verified"
    try:
        result["phone_carrier"] = pn_carrier.name_for_number(parsed, "en") or ""
    except Exception:
        pass
    try:
        result["phone_type"] = "mobile" if number_type(parsed) == PhoneNumberType.MOBILE else (
            "landline" if number_type(parsed) == PhoneNumberType.FIXED_LINE else "unknown"
        )
    except Exception:
        pass
    # Answerability heuristic: mobile numbers are far more likely to be answered
    # than landlines (which often go to voicemail / office). This is a score, not a guarantee.
    if result["phone_type"] == "mobile":
        result["answerability_score"] = 78
    elif result["phone_type"] == "landline":
        result["answerability_score"] = 42
    else:
        result["answerability_score"] = 60
    result["detail"] = (
        "Format valid. Heuristic only — this does NOT prove the number is currently connected "
        "or that someone will answer. Connect Twilio Lookup for live disconnected/carrier checks, "
        "and track real call outcomes in the Call Log to build true answer rates."
    )
    return result

async def twilio_verify(e164: str) -> dict | None:
    """Call Twilio Lookup v2. Returns dict or None if not configured / failed."""
    sid = os.getenv("TWILIO_ACCOUNT_SID", "").strip()
    token = os.getenv("TWILIO_AUTH_TOKEN", "").strip()
    enabled = os.getenv("TWILIO_LOOKUP_ENABLED", "false").lower() in ("1", "true", "yes")
    if not (enabled and sid and token and e164):
        return None
    try:
        import httpx
        url = f"https://lookup.twilio.com/v2/PhoneNumbers/{e164}"
        params = {"Fields": "line_type_intelligence,caller_name,call_forwarding,network_portability"}
        async with httpx.AsyncClient(timeout=15) as client:
            r = await client.get(url, params=params, auth=(sid, token))
            if r.status_code != 200:
                return {"error": f"Twilio Lookup HTTP {r.status_code}: {r.text[:200]}"}
            data = r.json()
    except Exception as e:
        return {"error": f"Twilio Lookup failed: {e}"}
    # Parse Twilio response
    lti = data.get("lineTypeIntelligence") or {}
    line_type = (lti.get("type") or "").lower()
    disconnected = bool(lti.get("disconnectedStatus") or data.get("disconnectedStatus"))
    carrier_name = (data.get("carrier") or {}).get("name") or lti.get("carrierName") or ""
    valid = bool(data.get("valid"))
    out = {
        "valid": valid,
        "phone_carrier": carrier_name,
        "phone_type": line_type or "unknown",
        "disconnected": disconnected,
        "source": "twilio",
    }
    if disconnected:
        out["phone_status"] = "disconnected_risk"
        out["answerability_score"] = 5
        out["detail"] = "Twilio reports this number as disconnected / not in service. Do not call."
    elif not valid:
        out["phone_status"] = "invalid"
        out["answerability_score"] = 0
        out["detail"] = "Twilio reports this number as invalid."
    elif line_type in ("mobile", "mobile_tts", "mobile_mdn"):
        out["phone_status"] = "verified"
        out["answerability_score"] = 85
        out["detail"] = "Live Twilio check: valid mobile number, not disconnected. Highest answerability tier."
    elif line_type in ("landline", "fixed_line"):
        out["phone_status"] = "voicemail_risk"
        out["answerability_score"] = 45
        out["detail"] = "Live Twilio check: valid landline. Landlines often go to voicemail — expect lower answer rate."
    elif line_type in ("voip", "non_fixed_voip"):
        out["phone_status"] = "voicemail_risk"
        out["answerability_score"] = 38
        out["detail"] = "Live Twilio check: VoIP number. Often voicemail / screening. Lower answerability."
    else:
        out["phone_status"] = "verified"
        out["answerability_score"] = 65
        out["detail"] = f"Live Twilio check: valid ({line_type or 'unknown type'}), not disconnected."
    return out

async def verify_phone(raw: str) -> dict:
    """Full verification: heuristic first, then Twilio live check if configured."""
    h = heuristic_verify(raw)
    if not h["valid"]:
        return h
    t = await twilio_verify(h["phone_e164"])
    if t is None:
        return h
    if "error" in t:
        h["detail"] += f" Twilio check failed: {t['error']}"
        return h
    # Merge Twilio live data (authoritative)
    merged = dict(h)
    merged.update({
        "valid": t["valid"],
        "phone_status": t["phone_status"],
        "phone_type": t["phone_type"],
        "phone_carrier": t["phone_carrier"] or h["phone_carrier"],
        "answerability_score": t["answerability_score"],
        "detail": t["detail"],
        "source": "twilio",
    })
    return merged

def apply_verification(carrier, v: dict):
    carrier.phone_e164 = v.get("phone_e164", carrier.phone_e164 or "")
    carrier.phone_status = v.get("phone_status", "unverified")
    carrier.phone_type = v.get("phone_type", "")
    carrier.phone_carrier = v.get("phone_carrier", "")
    carrier.answerability_score = int(v.get("answerability_score", 0) or 0)
    carrier.last_verified_at = datetime.utcnow()
