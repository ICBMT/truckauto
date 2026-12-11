"""
Phone verification facade.

Kept as the single import point for phone logic, now backed entirely by offline,
deterministic analysis — no third-party API and no per-lookup cost:

    nanp.analyze()  -> structural validity, line class, region, pattern flags
    risk.evaluate() -> activation probability + answerability + explainable factors
"""
from __future__ import annotations

from app.services.nanp import analyze, PhoneAnalysis, summarize
from app.services.risk import evaluate, apply as apply_risk


def normalize_phone(raw: str) -> tuple[str, str]:
    """Return (display, E.164)."""
    a = analyze(raw)
    return (raw or "").strip(), a.e164


def heuristic_verify(raw: str) -> dict:
    """Structural-only verification, used when there is no carrier context."""
    a = analyze(raw)
    return {
        "phone": (raw or "").strip(),
        "phone_e164": a.e164,
        "valid": a.valid and not a.issues,
        "phone_status": "invalid" if a.issues else "unverified",
        "phone_type": a.line,
        "phone_carrier": a.carrier_name,
        "answerability_score": a.plausibility,
        "detail": summarize(a),
        "source": "offline",
        "issues": a.issues,
        "flags": a.flags,
    }


async def verify_phone(raw: str) -> dict:
    """Async shim kept for API compatibility. Purely local, returns instantly."""
    return heuristic_verify(raw)


def apply_verification(carrier, v: dict):
    """Legacy shim — writes a structural result onto a carrier without history."""
    if isinstance(v, PhoneAnalysis):
        analysis = v
    else:
        analysis = analyze(carrier.phone or "")
    result = evaluate(carrier, analysis, {})
    apply_risk(carrier, analysis, result)
