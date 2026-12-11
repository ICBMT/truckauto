"""
Contactability risk engine.

Answers three separate questions, because they are genuinely different questions:

  1. company_alive   — is the carrier still a going concern?
  2. activation      — is this number still assigned to a live subscriber,
                       or has it been disconnected / reassigned since we got it?
  3. answerability   — if we dial it and it rings, will a human pick up?

Every score is produced by named, explainable factors rather than a black box, so a
dispatcher can look at a red row and see exactly why it's red.

Modelling notes (be sceptical of anyone who claims precision here):

* Number reassignment follows roughly exponential decay from the moment a record was
  last confirmed. Landlines and VoIP churn much faster than mobiles because a closed
  business surrenders its numbers immediately. We use exp(-λ·years) with λ tuned per
  line class, which is the standard survival-curve shape for this kind of data.
* MCS-150 updates are mandatory every 24 months. A carrier that hasn't filed in years
  is either dormant, defunct, or has been replaced — that's a strong death signal.
* Authority status is near-binary: an inactive or revoked authority means the company
  cannot legally run freight, so calling it is usually wasted effort regardless of
  whether the phone still rings.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, field, asdict
from datetime import datetime, date
from typing import Any

from app.services.nanp import PhoneAnalysis

# Annual probability that a number stops belonging to the original subscriber.
ANNUAL_CHURN = {
    "mobile": 0.05,
    "fixed_or_mobile": 0.07,
    "unknown": 0.09,
    "landline": 0.13,
    "toll_free": 0.10,
    "voip": 0.18,
    "uan": 0.12,
    "pager": 0.22,
    "voicemail": 0.25,
    "premium": 0.05,
    "personal": 0.15,
    "shared_cost": 0.10,
}

# P(a human answers | the line is live), by line class.
#
# A landline at a small carrier is typically answered by whoever is in the office —
# often the owner. It is not a worse contact than a mobile, it is a different one,
# so it carries a modest discount rather than a penalty. Toll-free lines are the only
# class we treat as near-useless, because they always land in a phone tree.
ANSWER_LINE_FACTOR = {
    "mobile": 0.95,
    "fixed_or_mobile": 0.80,
    "unknown": 0.62,
    "landline": 0.74,
    "voip": 0.64,
    "uan": 0.38,
    "toll_free": 0.26,
    "pager": 0.12,
    "premium": 0.05,
    "personal": 0.08,
    "voicemail": 0.04,
    "shared_cost": 0.30,
}

# A deliverable mailbox is not the same as a human reading it. This is the channel
# conversion factor applied on top of raw deliverability, so an email route never
# reads as a certainty. A shared `dispatch@` inbox is read by fewer decision-makers
# than a named mailbox.
EMAIL_REACH_NAMED = 0.85
EMAIL_REACH_ROLE = 0.70

# Tiers are keyed on the joint probability of reaching a human
# (P(number still live) x P(answered | live)), because that is the decision the
# dispatcher is actually making: do I spend the next five minutes on this number?
TIERS = [
    (60, "callable", "Reach now", "Live contact route, healthy carrier, good odds of a human."),
    (35, "caution", "Worth a try", "Mixed signals — real, but expect voicemail or a gatekeeper."),
    (15, "stale", "Long shot", "Aging record or weak line type — low expected return."),
    (0, "dead", "Don't contact", "Strong failure signals — dead company or no working route."),
]

# Interpretation bands for the separate "is this number still active" probability.
ACTIVATION_BANDS = [
    (70, "live", "Likely active"),
    (40, "aging", "Aging"),
    (15, "at_risk", "At risk"),
    (0, "inactive", "Likely inactive"),
]


def _get(obj: Any, key: str, default=None):
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _months_since(value) -> float | None:
    dt = _parse_date(value)
    if not dt:
        return None
    delta = datetime.utcnow() - dt
    return delta.days / 30.44


def _years_since(value) -> float | None:
    m = _months_since(value)
    return None if m is None else m / 12.0


def _parse_date(value) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day)
    text = str(value).strip()
    if not text:
        return None
    for fmt in ("%Y-%m-%d", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M:%S.%f",
                "%m/%d/%Y", "%Y/%m/%d", "%Y%m%d"):
        try:
            return datetime.strptime(text[:len(fmt) + 6].strip(), fmt)
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(text.replace("Z", ""))
    except ValueError:
        return None


@dataclass
class Factor:
    key: str
    label: str
    detail: str
    impact: int             # signed points contributed to the final score
    severity: str = "info"  # info | good | warn | critical

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class RiskResult:
    activation: int = 0
    answerability: int = 0
    company_alive: int = 0
    email_score: int = 0
    contactability: int = 0
    best_channel: str = ""
    confidence: int = 0
    tier: str = "dead"
    tier_label: str = "Unknown"
    tier_detail: str = ""
    activation_band: str = "inactive"
    activation_label: str = "Likely inactive"
    factors: list[Factor] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["factors"] = [f.to_dict() for f in self.factors]
        return d


def _company_health(carrier, factors: list[Factor]) -> tuple[float, int]:
    """0..1 multiplier for 'is this company still operating' + confidence 0-100."""
    alive = 0.92
    confidence = 40

    authority = str(_get(carrier, "authority_status", "") or "").lower().strip()
    if authority:
        confidence += 25
        if authority in ("revoked", "out of service", "inactive_usdot", "x"):
            factors.append(Factor("authority", "Operating authority",
                                  "Operating authority revoked or out of service. Very likely shut down.",
                                  -65, "critical"))
            alive *= 0.12
        elif authority in ("inactive", "not authorized", "n"):
            factors.append(Factor("authority", "Operating authority",
                                  "Operating authority is inactive — the company is not currently authorized to haul.",
                                  -40, "critical"))
            alive *= 0.42
        elif authority in ("active", "authorized", "y", "yes"):
            factors.append(Factor("authority", "Operating authority",
                                  "FMCSA shows active operating authority and a USDOT registration "
                                  "that is current.", 0, "good"))
            alive = min(1.0, alive * 1.08)
        elif authority in ("pending", "p"):
            factors.append(Factor("authority", "Operating authority",
                                  "Registration is pending at FMCSA — the carrier cannot haul "
                                  "for hire until it is granted.", -25, "warn"))
            alive *= 0.55
        else:
            factors.append(Factor("authority", "Operating authority",
                                  f"Unrecognized authority status: {authority}.", -8, "warn"))
            alive *= 0.85
    else:
        factors.append(Factor("authority", "Operating authority",
                              "No authority status on file — company health cannot be confirmed.",
                              -10, "warn"))
        alive *= 0.88

    oos = _get(carrier, "oos_date", "") or ""
    if oos:
        factors.append(Factor("oos", "Out of service",
                              f"Carrier was placed out of service ({oos}). An OOS order bars it from "
                              f"hauling, so there is no load to offer until it is reinstated.",
                              -50, "critical"))
        alive *= 0.15
        confidence += 10

    mcs_months = _months_since(_get(carrier, "mcs150_date"))
    if mcs_months is not None:
        confidence += 20
        if mcs_months <= 24:
            factors.append(Factor("mcs150", "MCS-150 filing",
                                  f"Census filed {mcs_months:.0f} months ago — current.", 0, "good"))
        else:
            overdue = mcs_months - 24
            penalty = math.exp(-overdue / 18.0)
            alive *= max(0.25, penalty)
            factors.append(Factor(
                "mcs150", "MCS-150 filing",
                f"Census is {mcs_months:.0f} months old (mandatory every 24). "
                f"Stale filings usually mean a dormant or defunct carrier.",
                -int(min(45, overdue * 1.4)), "warn" if overdue < 12 else "critical"))

    units = _get(carrier, "power_units", None)
    drivers = _get(carrier, "drivers", None)
    if units is not None or drivers is not None:
        u = units or 0
        d = drivers or 0
        if u == 0 and d == 0:
            factors.append(Factor("fleet", "Fleet size",
                                  "No power units or drivers on record — paper authority, unlikely to answer.",
                                  -22, "warn"))
            alive *= 0.62
        elif u == 1:
            factors.append(Factor("fleet", "Fleet size",
                                  "Single-truck operation — the driver personally answers the phone.",
                                  +8, "good"))
            alive *= 1.03

    return max(0.0, min(1.0, alive)), min(100, confidence)


def _number_integrity(carrier, analysis: PhoneAnalysis, factors: list[Factor],
                      history: dict) -> tuple[float, int]:
    """0..1 probability the number still reaches the original subscriber."""
    integrity = 1.0
    confidence = 30

    if analysis.issues:
        factors.append(Factor("structure", "Number structure",
                              analysis.issues[0], -100, "critical"))
        return 0.0, 100

    if analysis.flags:
        factors.append(Factor("structure", "Number structure",
                              analysis.flags[0], -18, "warn"))
        integrity *= 0.82

    # How long since this number was last confirmed live?
    yrs = _years_since(_get(carrier, "last_verified_at"))
    if yrs is None:
        yrs = _years_since(_get(carrier, "mcs150_date"))
    if yrs is None:
        yrs = _years_since(_get(carrier, "created_at"))
        if yrs is not None:
            factors.append(Factor("age", "Record age",
                                  f"Number never verified; record created {yrs:.1f} years ago.", -12, "warn"))
            integrity *= 0.85
    if yrs is not None:
        confidence += 30
        churn = ANNUAL_CHURN.get(analysis.line, 0.09)
        survival = math.exp(-churn * max(0.0, yrs))
        integrity *= survival
        if yrs >= 1.0:
            factors.append(Factor(
                "churn", "Number age",
                f"Last confirmed {yrs:.1f} years ago. At a {churn*100:.0f}%/yr reassignment rate for "
                f"{analysis.line.replace('_', ' ')} lines, ~{(1-survival)*100:.0f}% chance this number "
                f"no longer belongs to this carrier.",
                -int((1 - survival) * 45), "warn" if survival < 0.85 else "info"))
        else:
            confidence += 10

    # Region mismatch: the phone's area code serves a different market than the carrier's base.
    carrier_state = str(_get(carrier, "home_base_state", "") or "").upper()
    if carrier_state and analysis.region_state and carrier_state != analysis.region_state:
        factors.append(Factor(
            "region", "Area code mismatch",
            f"Number's area code serves {analysis.region_state}, but the carrier is based in "
            f"{carrier_state}. Often a recycled or ported number.",
            -16, "warn"))
        integrity *= 0.78

    # Shared number: many carriers listing one phone means a dispatch service or broker.
    shared = int(history.get("shared_number_count", 0) or 0)
    if shared >= 3:
        factors.append(Factor(
            "shared", "Shared number",
            f"This number is listed on {shared} carrier records — almost certainly a dispatch "
            f"service or factoring line, not the driver.",
            -26, "critical"))
        integrity *= 0.55
    elif shared == 2:
        factors.append(Factor("shared", "Shared number",
                              "Two carriers list this number — possibly a shared office line.",
                              -10, "warn"))
        integrity *= 0.85

    return max(0.0, min(1.0, integrity)), min(100, confidence)


def _history_factor(history: dict, factors: list[Factor]) -> float:
    calls = int(history.get("calls", 0) or 0)
    if calls == 0:
        return 1.0
    answered = int(history.get("answered", 0) or 0)
    voicemail = int(history.get("voicemail", 0) or 0)
    disconnected = int(history.get("disconnected", 0) or 0)

    if disconnected:
        factors.append(Factor("reports", "Call history",
                              f"{disconnected} disconnected report(s) logged on this number.",
                              -45, "critical"))
        return 0.35

    rate = answered / calls if calls else 0.0
    if calls >= 2:
        factors.append(Factor(
            "reports", "Call history",
            f"{answered} of {calls} calls answered ({rate*100:.0f}%), "
            f"{voicemail} to voicemail. Your own data beats any heuristic.",
            int((rate - 0.5) * 40),
            "good" if rate >= 0.6 else "warn" if rate < 0.35 else "info"))
        return min(1.15, 0.55 + 0.60 * rate)
    return 1.0


def evaluate(carrier, analysis: PhoneAnalysis, history: dict | None = None,
             email=None) -> RiskResult:
    """Score one carrier. Pure function, no DB access.

    `email` is an optional EmailAnalysis. When present, the final tier is driven by
    contactability across *all* channels, not by the phone alone — a carrier with a
    dead mobile but a live named inbox is still worth contacting.
    """
    history = history or {}
    factors: list[Factor] = []

    company, conf_company = _company_health(carrier, factors)
    integrity, conf_number = _number_integrity(carrier, analysis, factors, history)
    hist_factor = _history_factor(history, factors)

    if analysis.line in ("premium", "personal", "voicemail"):
        factors.append(Factor("line", "Line type",
                              f"{analysis.line} lines never reach a driver.", -60, "critical"))
        integrity *= 0.1
    elif analysis.line in ("toll_free", "uan"):
        factors.append(Factor("line", "Line type",
                              "Toll-free / IVR line — you will reach a phone tree or voicemail, not a person.",
                              -30, "warn"))
        integrity *= 0.85
    elif analysis.line == "mobile":
        factors.append(Factor("line", "Line type",
                              "Mobile number — the strongest single signal for a human answering.",
                              +12, "good"))
    elif analysis.line == "landline":
        factors.append(Factor("line", "Line type",
                              "Landline — a real business line. At a small carrier this is usually "
                              "answered by the owner or dispatcher.", -2, "info"))
    elif analysis.line == "voip":
        factors.append(Factor("line", "Line type",
                              "VoIP — a working business line, though sometimes fronted by a menu.",
                              -6, "info"))

    structural = analysis.plausibility / 100.0
    activation = company * integrity * structural

    # A logged "disconnected" means the line is physically dead — that is a fact
    # about activation, not just about how likely someone is to pick up.
    if history.get("disconnected"):
        activation *= 0.35

    activation = max(0.0, min(1.0, activation))

    line_factor = ANSWER_LINE_FACTOR.get(analysis.line, 0.55)
    answerability = activation * line_factor * hist_factor
    answerability = max(0.0, min(1.0, answerability))

    # ---- cross-channel contactability -------------------------------------------
    # The phone path already carries company health inside `activation`. The email
    # path must be gated by it too: a revoked authority has no working inbox, however
    # healthy the domain looks.
    if email is not None and email.reachable:
        reach_factor = EMAIL_REACH_ROLE if email.role_account else EMAIL_REACH_NAMED
        email_score = int(round(email.score * company * reach_factor))
    else:
        email_score = 0
    if email is not None and email.reachable:
        if email.role_account:
            factors.append(Factor("email", "Email channel",
                                  f"Live mailbox at {email.domain}, but it is a shared inbox "
                                  f"({email.raw.split('@')[0]}@) rather than a named person.",
                                  -12, "info"))
        else:
            factors.append(Factor("email", "Email channel",
                                  f"Named mailbox at a live domain ({email.domain}) — durable and "
                                  f"reachable even if the phone dies.", +10, "good"))
        if email.free_provider:
            factors.append(Factor("email", "Email channel",
                                  "Address is on a personal/free provider rather than a company domain.",
                                  -5, "info"))
    elif email is not None and email.status == "invalid":
        reason = email.issues[0] if email.issues else "address is not deliverable"
        factors.append(Factor("email", "Email channel",
                              f"Email cannot be delivered — {reason}", -20, "warn"))

    contactability = max(answerability * 100, email_score, 0)
    best = ""
    if contactability > 0:
        best = "phone" if answerability * 100 >= email_score else "email"

    tier_key, tier_label, tier_detail = "dead", "Don't contact", ""
    for threshold, key, label, detail in TIERS:
        if contactability >= threshold:
            tier_key, tier_label, tier_detail = key, label, detail
            break

    band_key, band_label = "inactive", "Likely inactive"
    for threshold, key, label in ACTIVATION_BANDS:
        if activation * 100 >= threshold:
            band_key, band_label = key, label
            break

    reasons = [f.label + ": " + f.detail for f in sorted(factors, key=lambda x: x.impact)]

    confidence = round((conf_company + conf_number) / 2)
    if history.get("calls"):
        confidence = min(100, confidence + 20)

    return RiskResult(
        activation=round(activation * 100),
        answerability=round(answerability * 100),
        company_alive=round(company * 100),
        email_score=email_score,
        contactability=round(contactability),
        best_channel=best,
        confidence=int(confidence),
        tier=tier_key,
        tier_label=tier_label,
        tier_detail=tier_detail,
        activation_band=band_key,
        activation_label=band_label,
        factors=factors,
        reasons=reasons,
    )


def apply(carrier, analysis: PhoneAnalysis, result: RiskResult) -> None:
    """Write an analysis + risk result back onto a Carrier ORM object."""
    carrier.phone_e164 = analysis.e164 or carrier.phone_e164 or ""
    carrier.phone_type = analysis.line
    carrier.phone_carrier = analysis.carrier_name or carrier.phone_carrier or ""
    carrier.activation_probability = result.activation
    carrier.answerability_score = result.answerability
    carrier.company_alive_score = result.company_alive
    carrier.risk_tier = result.tier
    carrier.risk_confidence = result.confidence
    carrier.activation_band = result.activation_band
    carrier.contactability_score = result.contactability
    carrier.best_channel = result.best_channel
    if hasattr(carrier, "email_score"):
        carrier.email_score = result.email_score
    carrier.risk_reasons = json.dumps([f.to_dict() for f in result.factors])
    carrier.last_verified_at = datetime.utcnow()

    if analysis.issues:
        carrier.phone_status = "invalid"
    elif result.tier in ("dead", "stale"):
        carrier.phone_status = "unreachable_risk"
    elif analysis.line in ("toll_free", "uan"):
        carrier.phone_status = "ivr"
    elif analysis.line in ("voip", "landline") or result.answerability < 60:
        carrier.phone_status = "low_answer_risk"
    else:
        carrier.phone_status = "verified"
