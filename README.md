# TruckAuto — Dispatch & Carrier Intelligence

An automated truck-dispatching workspace in Python: a carrier database with **phone verification and
answerability scoring**, load posting with **carrier matching**, a **call-outcome log** that learns which
numbers actually get answered, CSV import, and a browser UI.

```bash
pip install -r requirements.txt
python seed.py     # optional: load 48 demo carriers, 18 loads, 60 call logs
python run.py      # http://localhost:8000
```

[Docs UI](http://localhost:8000/docs) · [Health check](http://localhost:8000/health)

---

## A straight answer on "numbers assured not to go to voicemail"

That guarantee doesn't exist, and any tool telling you otherwise is selling you something that will get
your number flagged as spam. What actually works — and what this app does:

| Layer | What it tells you |
|---|---|
| **Format validation** | Is this a real, possible NANP/E.164 number? Catches typos, bad prefixes, and the fictional `555-01XX` range. |
| **Twilio Lookup (optional)** | Live line type (mobile / landline / VoIP / toll-free) and **disconnected status**. A disconnected line is a hard no-call signal. |
| **Answerability score (0–100)** | Mobile ≫ landline ≫ VoIP. Landlines and VoIP numbers go to voicemail far more often. |
| **Call-outcome learning** | Every "answered / voicemail / no answer" you log re-weights that carrier's score. After ~5 calls the app knows the real answer rate for that number, not a guess. |

Mobile-only with confirmed connectivity and a measured answer history is about as close as you can get —
and that's precisely what the **Answerability** column ranks for you. Call top-down and skip the reds.

## Compliance (read this before you import anything)

* **No scraping.** This app does not harvest numbers from anywhere. You supply carriers you have a lawful
  basis to contact: your own book of business, referrals, opt-ins, or publicly listed **business** dispatch lines.
* **TCPA / DNC.** Cold-calling cell numbers without consent carries statutory damages in the US ($500–$1,500
  per call). Business-to-business calls to posted dispatch lines are a different matter — know which you're doing.
* **Honor opt-outs immediately.** Set a carrier's status to `do_not_contact` and export/scrub your lists.
* Recommend scrub against the National DNC Registry and your state's list before any outbound campaign.

## Features

**Carriers** — searchable/filterable table scored by answerability, with a detail drawer showing phone
health, verification history, equipment, and full call timeline. Add, edit, delete, re-verify, export CSV.

**Loads** — post freight (lane, rate, miles, equipment), then assign the best-matching available carriers.
Assignment flips the carrier to `on_load`; delivery releases them back to `available`. Reassignment is
handled without double-counting loads.

**Call log** — seven outcomes (answered, voicemail, no answer, callback requested, busy, disconnected, wrong
number). `disconnected`/`wrong_number` automatically poison the number's score; `answered` boosts it.

**Import** — drag-and-drop CSV with auto-detected header aliases (`phone`, `phone_number`, `mobile`, `cell`
all work). Duplicate numbers are skipped by E.164 identity. Every imported number is verified on arrival.

**Automation** — a background loop re-verifies numbers older than 30 days and re-blends scores from real call
data. Toggle with `AUTOMATION_ENABLED=false`.

## Configuration

Copy `.env.example` to `.env`:

```ini
DATABASE_URL=sqlite:///./truckauto.db
HOST=0.0.0.0
PORT=8000

# Optional — enables LIVE carrier + disconnected checks (Twilio Lookup v2)
TWILIO_ACCOUNT_SID=
TWILIO_AUTH_TOKEN=
TWILIO_LOOKUP_ENABLED=false

COMPANY_NAME=TruckAuto Dispatch
DISPATCHER_NAME=Dispatch Team
```

Without Twilio keys the app runs in **heuristic mode** (format validation + line-type estimate) and says so
in the sidebar. Keys are read from the environment only — never stored in the DB or sent to the browser.

For anything beyond a demo, point `DATABASE_URL` at PostgreSQL: `postgresql+psycopg://user:pass@host/truckauto`.

## API

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/dashboard/stats` | Counts and answer/voicemail/no-answer rates |
| GET | `/api/dashboard/top-carriers` | Highest-scoring active carriers |
| GET | `/api/dashboard/recent-calls` | Latest call outcomes |
| GET/POST | `/api/carriers` | List (filters: `q`, `status`, `availability`, `truck_type`, `phone_status`, `state`) / create |
| GET/PUT/DELETE | `/api/carriers/{id}` | Read / update / delete |
| POST | `/api/carriers/{id}/verify` | Verify one number |
| POST | `/api/carriers/verify-batch` | Verify all unverified numbers |
| POST | `/api/carriers/import` | CSV upload (multipart) |
| GET | `/api/carriers/export.csv` | Full export |
| GET/POST | `/api/loads` | List / create |
| GET/PUT/DELETE | `/api/loads/{id}` | Read / update (assigning sets `status=assigned`) / delete |
| GET | `/api/loads/match` | Available carriers by `equipment` / `state` |
| GET/POST | `/api/calls` | Call log |
| GET | `/api/calls/stale?days=N` | Carriers not contacted recently |
| GET/PUT | `/api/settings` | Company profile / verifier status |

## Project layout

```
app/
  main.py                  FastAPI app, lifespan + automation loop, SPA mount
  database.py              engine / session / init_db
  models.py                Carrier, Load, CallLog, Setting
  schemas.py               Pydantic I/O models
  routers/                 carriers · loads · calls · dashboard · settings
  services/
    phone_verification.py  E.164 normalization, heuristics, Twilio Lookup v2
    automation.py          batch verify, stale contacts, matching
    scheduler.py           background re-verification + score blending
  static/
    index.html             single-page shell
    css/app.css            dark dispatch UI
    js/app.js              hash router + views (no build step)
seed.py                    demo data (fabricated — not real drivers)
tests/test_api.py          21 tests
```

## Tests

```bash
python -m pytest tests -q
```

Covers phone normalization, fictional-range rejection, CRUD, CSV dedupe, load assignment/reassignment,
call-driven score changes, and dashboard rate math.

## Demo data warning

`seed.py` generates **fabricated** carriers with random numbers for exploring the UI. They are not real
people and must not be dialed. Run `rm truckauto.db` to start clean before importing your own list.
