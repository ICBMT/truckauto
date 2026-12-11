# TruckAuto 3.0

Carrier harvest and contactability engine for a truck-dispatch operation.

It pulls real US motor-carrier records from the federal registry, scores every
record on how likely you are to reach a decision-maker — by phone **or** email —
and gives you a workable list instead of a spreadsheet graveyard.

```
US DOT Open Data portal (FMCSA census)  →  offline phone + email analysis  →  contactability
         no key, no account                                                          ↓
                                                              one ranked list, every channel
```

No paid verification services. No Twilio. No demo records. Everything runs locally.

---

## What it actually does

**Harvest.** Pulls live carrier records from:
- **The US DOT Open Data portal** — FMCSA's *Company Census File*, published as
  open federal data at `data.transportation.gov` (dataset `az4n-8mr2`). Roughly
  4.4 million registrations, 2.2 million of them active, rebuilt daily from a
  24-hour-old MCMIS database. **No API key, no registration, no account.**
  One row carries legal name, DBA, the officer FMCSA holds responsible, the
  physical base, the published business phone, a cell number where one was filed,
  an email address, USDOT status, MC docket and its status, the MCS-150 filing
  date, fleet size and operation class.
- **Census CSV** — stream any census extract (or your own list) from `data/census/`.
  Files stream row by row, so a multi-gigabyte extract never loads into memory.

The portal is read through its SODA/SoQL API: keyset paging on `dot_number`
(stable and resumable, unlike `$offset` over 4.4M rows), a token-bucket limiter,
backoff that honours `Retry-After`, and a short TTL cache so a re-run does not
re-buy identical pages.

Harvests run for as long as you want, in the background, with live progress:
scanned / new / updated / skipped / errors, plus a streaming log. Continuous mode
loops the source so registry changes keep flowing in.

**Score.** Every record is evaluated the moment it lands:

*Phone* — NANP structure (real area codes, N11 exchanges, the reserved 555-0100…0199
test range, unassignable prefixes), line class (mobile / landline / VoIP / toll-free /
IVR / pager / premium), number age with per-class reassignment decay, area-code vs.
base-state mismatch, and shared-number detection.

*Email* — syntax and RFC length rules, reserved TLDs, disposable providers, role
inboxes (`dispatch@`, `info@`), free providers, near-miss domain typos (`gmial.com`),
and MX/A record existence (cached, so a sweep is not a DNS flood).

*Company* — operating authority, out-of-service orders, MCS-150 staleness (the
mandated 24-month filing cycle), fleet size. A dead company scores dead no matter
how healthy its phone number looks.

*Your own data* — every logged call outcome re-weights that number. Three answers
out of three calls beats any heuristic.

The output is one number, **contactability**, and one honest label:

| Score | Tier | Meaning |
|---|---|---|
| ≥ 60 | Reach now | Live route, healthy company, good odds of a human |
| ≥ 35 | Worth a try | Some friction — shared line, old record, thin registry data |
| ≥ 15 | Long shot | Low expected return |
| < 15 | Don't contact | Dead company, or no working route |

`best_channel` tells you whether to dial or write. Every carrier has a factor
breakdown — the score is auditable, not a black box.

**Contact.** Click-to-dial (`tel:`), `sms:`, and `mailto:` links. Log the outcome in
one tap. Assign loads from a ranked carrier list.

---

## On "perfect accuracy"

Perfect accuracy is not achievable, and any tool that promises it is lying to you:

- The FMCSA census carries the carrier's **published business number**, not a
  driver's cell. Many one-truck carriers list a landline, a fax, or a number that
  was reassigned years ago.
- Numbers are reassigned continuously. A 2016 census record has a meaningfully
  different number owner in 2026 — that is modelled, not wished away.
- There is no free, lawful way to prove over the internet that a human will answer
  a phone. Carriers, spam labelling, and time of day all move the number.
- Mailboxes are only partly knowable. MX records prove a domain accepts mail; they
  say nothing about whether the mailbox exists or is read.

So the app gives you what is actually measurable:

- a **probability**, with the factors that produced it (never a guarantee),
- a **confidence** value that reflects how much registry data backs the record,
- **multi-channel routing** — when the phone is dead, the email is still a route,
- **feedback loops** — your call outcomes overwrite every assumption.

Landlines are explicitly accepted as a contact route: at a small carrier the owner
often answers the shop line, and a landline that a human picks up beats a mobile
that goes to voicemail.

---

## Quick start

```bash
python3 -m venv .venv && source .venv/bin/activate     # optional
pip install -r requirements.txt
cp .env.example .env
python run.py
```

Open <http://localhost:8000>. The UI shows an empty pipeline and tells you to pick
a source — because there is no demo data to hide behind.

### 1. Start a harvest — there is nothing to configure

Open **Harvest**. Both sources are live out of the box; the DOT portal needs no
key. Pick **US DOT Open Data — Company Census**, optionally tick one or two states
(a full national sweep is millions of rows and takes hours), and press **Start**.
Progress, counters and a streaming log appear on the page.

To confirm the portal is reachable first, **Settings** runs a probe: dataset
freshness, how many active carriers the file currently holds, round-trip latency
and a sample row.

### 2. Or use a census CSV

Download a census extract, drop it in `data/census/`, then
**Harvest → Census CSV → Start**. Column names are matched case-insensitively;
see `data/census/README.md` for the alias table.

### 3. Or import your own book of business

**Import** → drop a CSV → every row is scored on arrival.

---

## Production deployment

### Docker Compose (Postgres + app)

```bash
export POSTGRES_PASSWORD=$(openssl rand -hex 16)
docker compose up -d --build
docker compose logs -f app
```

The app waits for Postgres to report healthy, runs schema migrations on boot, and
serves on `:8000`. `GET /healthz` (liveness) and `GET /readyz` (readiness: database,
schema, provider config) are wired to the container `HEALTHCHECK`.

### Bare metal / systemd

```bash
pip install -r requirements.txt
python scripts/migrate.py          # idempotent; prints "schema is already up to date"
python run.py --workers 4          # gunicorn-style multi-worker via uvicorn
```

**SQLite vs Postgres.** SQLite is the zero-config default and is fine for single-user
use with `WORKERS=1`. Use Postgres for anything multi-user or multi-worker —
harvest jobs and the scheduler are in-process, so with N workers you would run N
schedulers. Compose sets the pool, `check_same_thread`, and WAL appropriately.

### Production checklist

- [ ] `ENVIRONMENT=production`, `DEBUG=false`
- [ ] `LOG_JSON=true` so logs are machine-parseable
- [ ] `ENABLE_DOCS=false` on a public URL
- [ ] `API_KEY=<random>` if the instance is internet-facing (write routes then
      require `X-API-Key`)
- [ ] `CORS_ORIGINS` set only if the UI is served from another origin
- [ ] Postgres, not SQLite, if more than one user
- [ ] Reverse proxy with TLS in front (Caddy / nginx / Traefik)
- [ ] `AUTOMATION_ENABLED=true` so number-age decay stays current
- [ ] Backups of the database — the call history is the moat

---

## Configuration

Everything is environment-driven and validated at boot: an invalid port or
environment name fails immediately instead of at 2am inside a job. Full annotated
list in `.env.example`.

| Variable | Default | Purpose |
|---|---|---|
| `DATABASE_URL` | `sqlite:///./truckauto.db` | Any SQLAlchemy URL, incl. Postgres |
| `DOT_BASE_URL` | `https://data.transportation.gov` | Portal host |
| `DOT_DATASET_ID` | `az4n-8mr2` | Company Census File |
| `SOCRATA_APP_TOKEN` | — | Optional free token; raises throttle ceiling |
| `CENSUS_DIR` | `data/census` | Folder scanned for census CSVs |
| `DOT_RATE_PER_SEC` | `1.0` | Outbound request cap |
| `DOT_PAGE_SIZE` | `2000` | Rows per request |
| `DOT_CACHE_TTL` | `3600` | Seconds a page stays reusable |
| `ENABLE_DNS_CHECKS` | `true` | MX verification for email |
| `ACCEPT_LANDLINES` | `true` | Treat landlines as a valid route |
| `AUTOMATION_ENABLED` | `true` | Periodic re-score |
| `LOG_JSON` | `false` | Structured JSON logs |
| `API_KEY` | — | Shared secret required on write routes |

---

## API

Interactive docs at `/docs` when `ENABLE_DOCS=true`.

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/healthz`, `/readyz` | Liveness / readiness |
| `GET` | `/api/dashboard/stats` | Counts, tiers, averages, email/phone reach |
| `GET` | `/api/carriers` | Filter by tier, channel, email status, state, equipment, query |
| `POST` | `/api/carriers` | Create + score immediately |
| `GET` | `/api/carriers/{id}/risk` | Full factor breakdown, phone + email analysis |
| `POST` | `/api/carriers/{id}/verify` | Re-score one carrier |
| `GET` | `/api/carriers/export.csv` | Multi-channel export |
| `POST` | `/api/carriers/import` | CSV upload |
| `POST` | `/api/calls` | Log an outcome (re-weights the score) |
| `GET` | `/api/loads/match` | Ranked carriers for a load |
| `GET` | `/api/fetch/providers` | Available sources + why one is unavailable |
| `GET` | `/api/fetch/dot/dataset` | Which dataset this install reads |
| `GET` | `/api/fetch/dot/diagnose` | Portal probe: freshness, counts, sample row |
| `POST` | `/api/fetch/jobs` | Start a harvest (`continuous`, `target_count`, states) |
| `GET` | `/api/fetch/jobs/{id}` | Progress, counts, streaming log |
| `POST` | `/api/fetch/jobs/{id}/stop` | Graceful stop |

```bash
curl -s localhost:8000/api/fetch/dot/diagnose | jq
curl -s -X POST localhost:8000/api/fetch/jobs \
  -H 'content-type: application/json' \
  -d '{"provider":"dot_census","mode":"harvest","target_count":500,
       "states":["TX"],"active_only":true,"continuous":true}' | jq
```

---

## Compliance — read this before you dial

The app gives you numbers; the law governs what you may do with them.

- **TCPA.** Cold-calling a US mobile number without prior express consent carries
  statutory damages of **$500–$1,500 per call**. Business landlines are treated
  differently from mobiles. Check the number class before you call — the app tells
  you (`phone_type`).
- **DNC.** Scrub against the National Do Not Call Registry before any outbound
  campaign, and honour internal opt-outs. There is no bulk DNC lookup here; that is
  a paid data service and a legal question, not a code question.
- **Calling times.** 8am–9pm in the *called party's* local time. The app stores the
  carrier's state and the phone's area code, so you can infer the timezone.
- **Identification.** Say who you are and why you are calling. Log it.
- **No scraping of personal cell numbers.** This tool reads published business
  contacts from a public federal registry. It does not buy, guess, or harvest
  personal mobile numbers, and it should not be pointed at any such list.
- **CAN-SPAM** applies to the email channel: real physical address, working opt-out,
  honest subject lines.

The **Import** page repeats the warning next to the upload control, because that is
where a bought list would enter.

---

## Development

```bash
make test        # 89 tests: scoring matrix, email analyser, DOT client, HTTP surface
make lint        # pyflakes
make dev         # auto-reload on :8000
make migrate     # apply additive migrations
```

Tests never touch the network: the portal client is exercised through
`httpx.MockTransport`, and DNS checks are disabled so the "unverified but usable"
path is what gets covered.

### Layout

```
app/
  config.py              validated settings singleton
  logging_setup.py       JSON/console logging + request ids
  middleware.py          request context, security headers, optional API key
  main.py                lifespan, health, SPA fallback
  models.py              ORM (carriers, loads, calls, jobs)
  database.py            engine, additive migrations, healthcheck
  schemas.py             request/response contracts
  routers/               carriers, loads, calls, fetch, dashboard, settings
  services/
    nanp.py              offline phone structure + line class
    email_verify.py      deliverability analysis
    risk.py              contactability engine (pure functions)
    jobs.py              harvest runner, scoring pipeline
    providers/           dot_census (live portal), census_csv (bulk)
  static/                index.html, css/app.css, js/app.js
scripts/migrate.py       idempotent schema upgrade
tests/                   89 tests
```

### Adding a data source

Subclass `BaseProvider`, decorate with `@register`, implement `stream()`, import it
in `app/services/providers/__init__.py`. Return dicts with the canonical keys from
`base.normalize_record` and it will be scored, filtered and displayed like any
other record.

---

## Known limits

- **The portal throttles unauthenticated IPs.** A wide sweep will hit 429s; the
  client backs off and resumes, but the run gets slower. A free Socrata app token
  (`SOCRATA_APP_TOKEN`) raises the ceiling. Narrowing by state is faster.
- **The census is a snapshot, not a live lookup.** It is rebuilt daily, so a
  carrier that registered this morning may not appear until tomorrow.
- **No phone-to-person verification without a paid API.** Whether a human answers is
  a probability, not a fact — the user's own call log is what makes it accurate.
- **Email deliverability is MX-level.** Mailbox existence needs an SMTP probe, which
  most providers block and which tends to get sender IPs blocklisted. Not attempted.
- **Numbers are US/NANP only.** NANP structure analysis needs a real area-code map;
  international numbers pass through as unscored.
