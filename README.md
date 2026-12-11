# TruckAuto 2.0 — Carrier Harvest & Contactability Engine

A dispatching workspace in Python that **continuously pulls carrier records** from a live data
source and scores every phone number for whether it is still active and whether a human will
answer — using offline logic, no paid APIs and no per-lookup cost.

```bash
pip install -r requirements.txt
python seed.py     # optional: 70 demo carriers so the UI isn't empty
python run.py      # http://localhost:8000
```

---

## The honest version of "numbers guaranteed not to go to voicemail"

That guarantee is not buyable. What *is* achievable — and what this app does — is estimating, per
number, three separate probabilities from evidence rather than vibes:

| Metric | Question it answers |
|---|---|
| **Company alive** | Is this carrier still a going concern? |
| **Number active** | Is this number still assigned to them, or disconnected / reassigned? |
| **Answers phone** | If it rings, will a human pick up? |
| **Dial decision** | Call now · Worth a call · Long shot · Don't dial |

Every number carries an explainable factor list. Open any carrier and you see exactly which signals
pushed the score up or down — no black box.

## How "is this number dead?" is actually decided

### 1. Structural validation (catches fake and malformed data outright)

Runs offline against the full NANP numbering plan via `phonenumbers` (Google's libphonenumber data):

- impossible area codes, unassigned exchanges, wrong digit counts
- **N11 service codes** (211/311/411/511/611/711/811/911) — never subscriber numbers
- **555-01XX** — permanently reserved for fictional use, appears in fake lead lists constantly
- **958/959** exchanges — reserved by NANPA for test numbers
- fabricated patterns: `428-0000`, `428-1234`, `222-2222`, palindromes, repeated-digit density

Any of these is a hard block: activation drops to 0, tier is **Don't dial**.

### 2. Carrier-registry health (the "company shut down" signal)

| Signal | Effect |
|---|---|
| Operating authority **revoked** / out of service | ×0.12 — cannot legally haul |
| Operating authority **inactive** | ×0.42 |
| **Out-of-service date** on file | ×0.55 — most never resume |
| **MCS-150** older than 24 months | exponential decay; filings are mandatory every 24 months, so years behind means dormant or defunct |
| **0 power units and 0 drivers** | ×0.62 — paper authority, won't answer a dispatch call |
| Single truck | small boost — the driver personally answers |

### 3. Number-reassignment decay (the "unactivated number" signal)

A phone number is not permanently attached to a business. When a company closes, its numbers go
back in the pool and get reassigned. We model this as a survival curve:

```
P(still theirs) = exp(-λ × years_since_last_confirmed)
```

with λ tuned per line class — mobile 5 %/yr, landline 13 %/yr, VoIP 18 %/yr (a closed business
surrenders VoIP numbers immediately). A number last confirmed 4 years ago on a landline is around
40 % likely to belong to somebody else by now.

### 4. Subscription-anomaly checks

- **Area-code mismatch** — the number's NPA serves Texas but the carrier is registered in Ohio:
  usually a recycled or ported number.
- **Shared number** — the same number on 3+ carrier records is a dispatch service or a factoring
  line, not the driver you want.

### 5. Your own call history (the strongest signal of all)

Log a call outcome and the engine retrains that number instantly:

- `disconnected` → activation collapses, tier becomes **Don't dial**
- `answered` → score rises, factors recorded
- repeated voicemail → answerability falls while activation holds (the line is live, nobody picks up)

Two logged calls beat any heuristic. This is the loop that makes the list sharper every week.

## Continuous harvesting

The **Harvest** page runs a job against a data source and keeps going until you stop it.

| Source | What it is | Key needed |
|---|---|---|
| **FMCSA QCMobile** | Live US motor-carrier census: legal name, **published business phone**, authority status, out-of-service dates, MCS-150 dates, fleet size | Free web key |
| **Census CSV** | Streams any census extract you drop into `data/census/` — multi-hundred-MB files fine | None |
| **Simulated feed** | Synthetic records, clearly badged `SIMULATED` in the UI | None |

Run settings:

- **Stop after N carriers** — or leave blank to run until you press Stop
- **Continuous mode** — loops the source, so registry changes get picked up on every pass
- **State filter** — restrict to the lanes you actually run
- **Refresh mode** — re-scores carriers already in your database instead of pulling new ones

Progress streams into a live counter and console while it runs. Records are deduped by DOT number,
then by E.164 phone, then merged — re-running a harvest refreshes registry fields without
duplicating carriers or overwriting your notes.

### Enabling the live FMCSA source

1. Register (free, instant) at <https://mobile.fmcsa.dot.gov/QCDevsite/>
2. Add to `.env`: `FMCSA_WEBKEY=your-key`
3. Restart, open **Harvest**, pick *FMCSA QCMobile (live registry)*

The FMCSA census contains **business** numbers published in a public government registry. It does
not contain driver cell phones, and this app does not scrape. That distinction is what keeps you
on the right side of TCPA.

## Configuration

```ini
DATABASE_URL=sqlite:///./truckauto.db
HOST=0.0.0.0
PORT=8000

FMCSA_WEBKEY=                     # free key -> live registry harvest
FMCSA_BASE_URL=https://mobile.fmcsa.dot.gov/qc/services
CENSUS_DIR=data/census            # drop CSV extracts here

AUTOMATION_ENABLED=true
RESCORE_INTERVAL_HOURS=6          # re-score everything on a timer

COMPANY_NAME=TruckAuto Dispatch
DISPATCHER_NAME=Dispatch Team
```

Nothing is sent to a third party. The risk engine is pure local computation; the only outbound
traffic is the harvest request itself, to the source you choose.

For production, point `DATABASE_URL` at PostgreSQL (`postgresql+psycopg://…`). Schema upgrades for
existing databases are applied automatically on startup.

## Feature map

**Harvest** — three sources, continuous or bounded runs, live progress, per-run history and logs.

**Carriers** — scored table with activation meters, tier filters, state/equipment filters, sorting
by activation / answer odds / company health / recency. Detail drawer shows the full factor
breakdown, registry record, and call timeline.

**Loads** — post freight, then assign from carriers ranked by dial-worthiness for that equipment.

**Call Log** — seven outcomes; each one feeds the model.

**Import** — drag-and-drop CSV with header-alias detection and E.164 dedupe; optional registry
columns (`authority_status`, `mcs150_date`, `power_units`) sharpen the score.

**Dashboard** — risk distribution, average activation, best calls right now.

## API

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/fetch/providers` | Available sources and whether they're configured |
| POST | `/api/fetch/jobs` | Start a harvest (`provider`, `mode`, `target_count`, `continuous`, `states`) |
| GET | `/api/fetch/jobs/{id}` | Live status, counters and log |
| POST | `/api/fetch/jobs/{id}/stop` | Stop a run |
| POST | `/api/fetch/rescore` | Re-score every carrier |
| GET | `/api/fetch/stats` | Totals by source and tier |
| GET/POST | `/api/carriers` | List (filters incl. `risk_tier`, `sort`) / create |
| GET | `/api/carriers/{id}/risk` | Full factor breakdown + phone analysis |
| POST | `/api/carriers/{id}/verify` | Re-run the engine on one carrier |
| GET | `/api/carriers/export.csv` | Export incl. activation, tier and reasons |
| GET/POST | `/api/loads` · `/api/loads/match` | Freight and matching |
| GET/POST | `/api/calls` | Call log |
| GET | `/api/dashboard/stats` · `/risk-breakdown` | Aggregates |

## Layout

```
app/
  main.py                    FastAPI app, lifespan, automation loop
  database.py                engine, sessions, in-place schema migration
  models.py                  Carrier · Load · CallLog · FetchJob · Setting
  services/
    nanp.py                  NANP structure + pattern analysis (offline)
    risk.py                  Contactability engine — the scoring model
    phone_verification.py    Facade over nanp + risk
    jobs.py                  Continuous harvest runner + ingestion
    scheduler.py             Periodic re-scoring
    providers/
      base.py                Provider contract + record normalization
      fmcsa.py               Live FMCSA QCMobile client
      census_csv.py          Streaming census CSV reader
      simulated.py           Labelled synthetic feed
  static/                    index.html · css/app.css · js/app.js  (no build step)
data/census/                 CSV drop folder (+ fabricated SAMPLE file)
seed.py                      Demo data through the real pipeline
tests/test_api.py            45 tests
```

## Tests

```bash
python -m pytest tests -q     # 45 passed
```

Covers NANP validation and pattern detection, every risk factor (revoked authority, stale census,
number-age decay, shared numbers, area-code mismatch, call history), the harvest runner
(start / stop / target / refresh), load assignment lifecycle, and dashboard math.

## Compliance

Import and call only data you have a lawful basis to contact: your own book of business, referrals,
opt-ins, or published business lines. US cold-calls to mobile numbers without consent carry
statutory damages of **$500–$1,500 per call** under the TCPA. Scrub against the National DNC
Registry and state lists before any campaign, and honour opt-outs immediately
(set a carrier's status to `do_not_contact` and exclude them on export).

`seed.py` and `data/census/SAMPLE-census.csv` generate **fabricated** carriers for demonstration.
They are not real people and must never be dialled. Run `rm truckauto.db` before importing real data.
