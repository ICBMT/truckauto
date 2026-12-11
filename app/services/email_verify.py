"""
Email deliverability analysis.

Phone numbers and email addresses fail in the same way: the address is syntactically
fine but the mailbox no longer exists because the company folded. This module applies
the same evidence-based approach to email that the risk engine applies to phones.

Layers, cheapest first:

  1. Syntax      — RFC-shaped address, valid domain form, sane length
  2. Domain      — MX records present (no MX = cannot receive mail, full stop)
  3. Disposable  — throwaway providers that vanish in 24h
  4. Role        — info@/dispatch@/sales@ are shared inboxes, not a person
  5. Typo guard  — gmai.com, hotmial.com and friends

Nothing here sends mail or opens an SMTP session. MX lookups are ordinary DNS
queries and are cached in-process.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field, asdict

from app.config import settings

try:
    import dns.resolver  # dnspython
    import dns.exception
    _DNS_AVAILABLE = True
except ImportError:  # pragma: no cover
    _DNS_AVAILABLE = False


# ---------------------------------------------------------------- reference data
LOCAL_RE = re.compile(r"^[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+(?:\.[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+)*$")
DOMAIN_RE = re.compile(r"^(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,}$")

# RFC 2606 / 6761 reserved TLDs — these can never receive real mail.
RESERVED_TLDS = {".invalid", ".test", ".example", ".localhost", ".local"}

FREE_PROVIDERS = {
    "gmail.com", "googlemail.com", "yahoo.com", "yahoo.co.uk", "hotmail.com",
    "outlook.com", "live.com", "msn.com", "aol.com", "icloud.com", "me.com",
    "protonmail.com", "proton.me", "gmx.com", "mail.com", "zoho.com", "yandex.com",
}

DISPOSABLE_PROVIDERS = {
    "mailinator.com", "guerrillamail.com", "10minutemail.com", "tempmail.com",
    "throwawaymail.com", "trashmail.com", "yopmail.com", "sharklasers.com",
    "getnada.com", "dispostable.com", "fakeinbox.com", "temp-mail.org",
    "maildrop.cc", "mytemp.email", "spamgourmet.com",
}

ROLE_PREFIXES = {
    "info", "sales", "support", "admin", "administrator", "contact", "hello",
    "office", "dispatch", "dispatcher", "billing", "accounts", "accounting",
    "hr", "jobs", "careers", "marketing", "noreply", "no-reply", "donotreply",
    "webmaster", "postmaster", "help", "service", "team", "enquiries", "inquiries",
    "logistics", "freight", "quotes", "scheduling",
}

TYPO_DOMAINS = {
    "gmai.com", "gmial.com", "gmail.co", "gmal.com", "gnail.com",
    "hotmial.com", "hotmai.com", "hotmal.com", "homail.com",
    "yahooo.com", "yaho.com", "yahoo.co",
    "outlok.com", "outllok.com", "outlook.co",
    "iclould.com", "iclod.com", "protonmai.com",
}

# free provider -> the domain people most often typo it into
TYPO_TARGETS = {
    "gmail.com": {"gmai.com", "gmial.com", "gmal.com", "gnail.com"},
    "hotmail.com": {"hotmial.com", "hotmai.com", "hotmal.com"},
    "yahoo.com": {"yahooo.com", "yaho.com"},
    "outlook.com": {"outlok.com", "outllok.com"},
    "icloud.com": {"iclould.com", "iclod.com"},
}


@dataclass
class EmailAnalysis:
    raw: str = ""
    address: str = ""
    local: str = ""
    domain: str = ""
    valid: bool = False
    has_mx: bool | None = None
    mx_hosts: list[str] = field(default_factory=list)
    role_account: bool = False
    free_provider: bool = False
    disposable: bool = False
    typo_suspect: str = ""
    score: int = 0
    status: str = "unknown"      # deliverable | risky | invalid | unknown
    issues: list[str] = field(default_factory=list)
    flags: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)

    @property
    def reachable(self) -> bool:
        """Could a human plausibly read a message sent here?

        'unknown' counts: when DNS checks are disabled or unavailable we cannot prove
        the mailbox is dead, so the address remains a candidate channel — just with a
        lower score and lower confidence.
        """
        return self.status in ("deliverable", "risky", "unknown")


# ------------------------------------------------------------------ DNS caching
_mx_cache: dict[str, tuple[float, list[str]]] = {}


def _resolve_mx(domain: str) -> tuple[bool | None, list[str]]:
    """Return (has_mx, hosts). has_mx is None when DNS could not be consulted."""
    if not settings.enable_dns_checks or not _DNS_AVAILABLE:
        return None, []

    now = time.time()
    cached = _mx_cache.get(domain)
    if cached and now - cached[0] < settings.dns_cache_ttl:
        return (bool(cached[1]) if cached[1] else None), cached[1]
    if cached and now - cached[0] >= settings.dns_cache_ttl:
        _mx_cache.pop(domain, None)

    hosts: list[str] = []
    try:
        resolver = dns.resolver.Resolver()
        resolver.timeout = settings.dns_timeout
        resolver.lifetime = settings.dns_timeout
        answers = resolver.resolve(domain, "MX")
        hosts = sorted({str(r.exchange).rstrip(".").lower() for r in answers})
    except Exception:
        # NXDOMAIN / no MX / timeout. Distinguish "no MX but A record exists"
        # because many small carriers run mail on the bare hostname.
        try:
            resolver = dns.resolver.Resolver()
            resolver.timeout = settings.dns_timeout
            resolver.lifetime = settings.dns_timeout
            resolver.resolve(domain, "A")
            hosts = [domain]  # implicit MX per RFC 5321
        except Exception:
            hosts = []

    _mx_cache[domain] = (now, hosts)
    return (True if hosts else False), hosts


def warm_cache() -> int:
    return len(_mx_cache)


# ---------------------------------------------------------------------- analyse
def analyze(raw: str) -> EmailAnalysis:
    """Analyse one email address. Never raises."""
    out = EmailAnalysis(raw=(raw or "").strip())
    addr = out.raw.lower()

    if not addr:
        out.issues.append("No email address supplied.")
        out.status = "invalid"
        return out

    if "@" not in addr:
        out.issues.append("Missing @ — not an email address.")
        out.status = "invalid"
        return out

    local, _, domain = addr.rpartition("@")
    out.address, out.local, out.domain = addr, local, domain

    if len(addr) > 254 or len(local) > 64:
        out.issues.append("Address exceeds maximum length.")
        out.status = "invalid"
        return out
    if not LOCAL_RE.match(local):
        out.issues.append("Local part contains invalid characters.")
        out.status = "invalid"
        return out
    if not DOMAIN_RE.match(domain):
        out.issues.append("Domain is not a valid hostname.")
        out.status = "invalid"
        return out
    if any(domain.endswith(tld) for tld in RESERVED_TLDS):
        out.issues.append(f"'.{domain.rsplit('.', 1)[-1]}' is a reserved TLD — it cannot receive mail.")
        out.status = "invalid"
        return out

    out.valid = True
    score = 100

    if domain in DISPOSABLE_PROVIDERS:
        out.disposable = True
        out.issues.append("Disposable email provider — the mailbox will not persist.")
        score -= 70

    out.free_provider = domain in FREE_PROVIDERS

    base = local.split("+")[0].split(".")[0]
    if local in ROLE_PREFIXES or base in ROLE_PREFIXES:
        out.role_account = True
        out.flags.append("Shared/role inbox rather than a named person.")

    if domain in TYPO_DOMAINS:
        target = next((good for good, bads in TYPO_TARGETS.items() if domain in bads), "")
        out.typo_suspect = target or domain
        out.flags.append(f"Domain '{domain}' looks like a typo of a major provider.")
        if target:
            out.issues.append(f"'{domain}' is a misspelling of '{target}' — mail here bounces.")
        else:
            out.issues.append(f"'{domain}' is not a deliverable mailbox domain — mail here cannot reach the carrier.")
    else:
        for good, bads in TYPO_TARGETS.items():
            if domain in bads:
                out.typo_suspect = good
                out.flags.append(f"Domain '{domain}' is a likely typo of {good}.")
                out.issues.append(f"'{domain}' is a misspelling of '{good}' — mail here bounces.")
                score -= 45
                break

    has_mx, hosts = _resolve_mx(domain)
    out.has_mx, out.mx_hosts = has_mx, hosts
    if has_mx is False:
        out.issues.append("Domain has no mail exchanger — mail sent here bounces.")
        score = 0

    # ---- status + final score ----
    if out.issues:
        out.status = "invalid"
        out.score = 0
        return out

    if has_mx is None:
        # Unproven deliverability caps the score, but the structural penalties still
        # hold: a shared dispatch inbox is worth less than a named mailbox regardless
        # of whether we could reach a resolver.
        if out.role_account:
            score -= 18
        out.status = "unknown"
        out.score = max(0, min(100, score - 30))   # unproven, capped well below verified
        return out

    if out.disposable:
        out.status = "risky"
        out.score = max(0, score)
        return out

    if out.role_account:
        score -= 18
    if out.typo_suspect:
        score -= 25
    out.status = "deliverable" if score >= 55 else "risky"
    out.score = max(0, min(100, score))
    return out


def best_channel(phone_answerability: int, email: EmailAnalysis | None) -> tuple[str | None, int]:
    """
    Choose the channel most likely to reach a human.

    Both channels count. A landline that a dispatcher answers is just as good as a
    mobile, and a named inbox at a live domain is often better than a dead mobile.
    """
    candidates: list[tuple[str, int]] = []
    if phone_answerability > 0:
        candidates.append(("phone", phone_answerability))
    if email and email.reachable:
        # Email reaching a person is a little less certain than a live phone call,
        # but a named mailbox is more durable than a number nobody answers.
        weight = 0.92 if email.role_account else 1.0
        candidates.append(("email", int(email.score * weight)))
    if not candidates:
        return None, 0
    channel, value = max(candidates, key=lambda c: c[1])
    return channel, value
