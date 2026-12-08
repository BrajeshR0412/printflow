# PrintFlow — Smart Campus Printing Queue & Job Booking System

**PrintFlow** is a full-stack Python & Streamlit web application that eliminates physical lines at campus printing shops by digitizing print booking, cost calculation, FIFO queue ordering, PIN-protected tracking, and operator management.

---

## Chosen Vertical

- **Vertical:** Campus Environment
- **Category:** Student Utilities & Campus Automation

---

## Problem Identified

College printing counters bottleneck during assignment deadlines, lab viva submissions, and examination weeks. Students lose 20–40 minutes standing in unorganized queues because they cannot:
- Reserve a queue slot remotely or verify their turn before walking over.
- Preview printing costs before submitting multi-page or A3/colour requests.
- Know whether a job is waiting, printing, or ready for pickup without asking the counter operator.

Operators simultaneously struggle with manual paper slips, verbal order edits, and unverified pickups.

---

## Target Audience

- **Primary Student Persona — Aarav (Undergraduate Engineering Student):** Submitting lab records and project reports between lectures. Needs to submit print specs from his phone or laptop, see an upfront cost & wait estimate, get a unique Ticket ID + private 6-digit PIN, and walk to the counter only when status reaches **Ready for Collection**.
- **Secondary Operator Persona — Shop Operator:** Manages high-volume counter traffic. Needs a FIFO queue ordered cleanly, guarded status transitions, PIN verification before handoff (with an audited physical-ID override if a student loses their PIN), and private shop revenue summaries hidden from students.

---

## Proposed Solution

PrintFlow replaces ad-hoc counter queues with a structured self-service portal backed by SQLite:
1. **Remote Booking & Instant Pricing:** Students book requests online, see an itemized cost preview and approximate wait time, and receive a unique sequential Ticket ID (e.g., `PF-20261208-001`) plus a one-time 6-digit Pickup PIN.
2. **Privacy-Safe Live Queue:** Public pages mask student identities and never reveal revenue, document names, or PIN hashes.
3. **PIN-Protected Tracking & Audit Trail:** Students unlock private job details, live progress, status history, and cancellation (while `Submitted`) using Ticket ID + 6-digit PIN.
4. **Protected Operator Console:** Operators sign in using secrets/environment credentials to advance jobs (`Accepted → Printing → Ready for Collection → Completed`), issue rejections with reasons, unlock locked tickets, or download financial CSV collection reports.

---

## Approach and Logic

### 1. Pricing Formula (`pricing.py`)
- `Total Pages = Pages × Copies` (`1 <= pages <= 2000`, `1 <= copies <= 500`, strict non-bool integer check)
- `Paper Size Multiplier`: `A4 = 1.0×`, `A3 = 2.0×`
- `Base Cost = Total Pages × Selected Mode Rate × Paper Size Multiplier` (default demo rates: `₹2/pg` Black & White, `₹8/pg` Colour; configurable by admin)
- `Double-Sided Discount`: `10%` of `Base Cost` when `Double-sided` is selected (`0` otherwise)
- `Final Estimated Cost = Base Cost − Discount`

### 2. FIFO Queue & Approximate Wait-Time Rule (`queue_logic.py`)
- Active queue statuses (`Submitted`, `Accepted`, `Printing`) are sorted strictly FIFO by `(created_at ASC, id ASC)`.
- Estimated processing time per job: `(Total Pages / pages_per_minute) + handling_minutes` (default demo speed: `20.0 pages/min` + `1.0 min/job`).
- Each queued job's approximate waiting time equals the sum of processing times of all active jobs ahead of it (`0.0 min` for position `#1`).

### 3. Status State Machine & Security (`queue_logic.py`, `security.py`, `database.py`)
```text
Submitted ──▶ Accepted ──▶ Printing ──▶ Ready for Collection ──▶ Completed (PIN / Lost-PIN Override)
    │            │
    ├─▶ Cancelled (Student only, while Submitted, requires PIN + reason)
    └─▶ Rejected (Admin only, requires reason >= 3 chars)
```
- **Pickup PIN Security:** 6-digit CSPRNG PINs (`secrets.randbelow`) are shown once at booking and stored solely as salted `PBKDF2-HMAC-SHA256` hashes (`200,000` iterations). Demo seed tickets use `DEMO_PIN = "123456"` (hashed).
- **Brute-Force & Enumeration Defense:** Constant-time dummy-hash verification (`DUMMY_PIN_HASH`) plus generic error messages prevent ticket-existence leakage. 5 wrong PIN attempts lock the ticket for **15 minutes** (operators can unlock early via **Unlock ticket**, logged as `PIN_UNLOCKED`).
- **Role Isolation:** Revenue metrics and financial reports require `is_admin_authenticated=True` on both backend and UI. Admin login enforces a persistent 5-attempt / 5-minute lockout in SQLite with **Operator Recovery Code** unlock (`ADMIN_RECOVERY_CODE`).

---

## Technology Stack

| Layer | Technology | Role |
| :--- | :--- | :--- |
| Frontend & Routing | **Streamlit** | Multi-page SaaS UI, forms, fragments (`run_every="30s"`), `@st.cache_data` |
| Backend Language | **Python 3.10+** | Pricing, queue scheduling, validation, security & orchestration |
| Database | **SQLite (`sqlite3`)** | Parameterized persistence, idempotent migrations, SQL aggregates & indexes |
| Analytics & Visuals | **Pandas & Plotly** | Operational insights and admin financial charts |
| Testing | **Pytest** (`requirements-dev.txt`) | Unit, workflow, security, timing, migration & `AppTest` UI checks |

---

## How It Works

### Features & Usage
- **Overview (`views/overview.py`):** Displays operational KPIs, currently printing job, live queue wait summary, and recent masked activity.
- **New Print Request (`views/new_request.py`):** Two-column booking form with live order summary, double-submit guard, toast notification, and top-of-page persistent one-time Pickup PIN reveal.
- **Track My Job (`views/tracking.py`):**
  - *Ticket ID + PIN:* Unlocks private cost, document name, 5-stage progress timeline, student audit events, auto-hides after **5 minutes** (checked every `30s`), and allows cancelling `Submitted` requests.
  - *Roll Number Lookup:* Shows only `Ticket ID` and `Current Status`.
- **Live Queue (`views/queue.py`):** Shows Currently Printing, FIFO Waiting Queue positions/waits, and Ready for Collection counter.
- **Analytics (`views/analytics.py`):** Student-safe volume, mode split, status distribution, and pages by department (zero financial figures).
- **Admin Dashboard & Financial Analytics (`views/admin.py`, `views/admin_finance.py`, `views/admin_login.py`):** Filtered job queue, status transitions, PIN-verified completion, Lost-PIN ID-checked override, **Unlock ticket**, legacy PIN recovery, configurable demo rates/speed, revenue KPIs/charts, and CSV collection report export.

### Project Structure

```text
PrintFlow/
├── app.py                     # Lightweight Streamlit entrypoint, config & routing
├── views/                     # Modular UI page components
│   ├── __init__.py
│   ├── shared.py              # Sidebar, session helpers, secrets & read-only caches
│   ├── overview.py            # Home overview dashboard
│   ├── new_request.py         # Booking form & top PIN reveal
│   ├── tracking.py            # PIN tracking, 30s auto-expiry fragment & cancel
│   ├── queue.py               # Live FIFO queue monitor
│   ├── analytics.py           # Non-financial operational analytics
│   ├── admin_login.py         # Operator login & recovery workflow
│   ├── admin.py               # Operations console & job workflow controls
│   └── admin_finance.py       # Protected revenue analytics & CSV reports
├── database.py                # Connection context manager, migrations, SQL aggregates & CRUD
├── queue_logic.py             # FIFO queue, wait estimation & transition rules
├── pricing.py                 # Cost calculation & input validation
├── security.py                # CSPRNG PINs, PBKDF2 hashing & security constants
├── ui.py                      # Escaped HTML cards, SVG icons & Plotly styling
├── styles.css                 # WCAG AA contrast stylesheet (no network font block)
├── requirements.txt           # Runtime dependencies (streamlit, pandas, plotly)
├── requirements-dev.txt       # Test dependencies (-r requirements.txt, pytest)
├── README.md                  # Documentation
├── .gitignore                 # Excludes .venv/, __pycache__/, *.db, .streamlit/secrets.toml, .env*
├── .streamlit/
│   ├── config.toml            # Light SaaS theme settings
│   └── secrets.toml.example   # Example operator credential keys
└── tests/
    └── test_logic.py          # 33 automated pytest tests (logic, security & AppTest UI)
```

---

## Deployment Instructions

### Run Locally (Windows PowerShell)

```powershell
# 1. Create and activate virtual environment
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# 2. Install runtime (or dev) dependencies
pip install -r requirements-dev.txt

# 3. Configure admin credentials (choose secrets file OR environment variables)
Copy-Item .streamlit\secrets.toml.example .streamlit\secrets.toml
# Edit .streamlit\secrets.toml with strong ADMIN_PASSWORD and ADMIN_RECOVERY_CODE
# OR set session env vars:
$env:PRINTFLOW_ADMIN_PASSWORD = "your-demo-password"
$env:PRINTFLOW_ADMIN_RECOVERY_CODE = "your-recovery-code"

# 4. Run app (delete printflow.db beforehand if you want to regenerate demo data with PIN 123456)
streamlit run app.py

# 5. Run automated tests
python -m pytest -q
```

### Deploy on Streamlit Community Cloud
1. Ensure a single clean `main` branch on GitHub containing no `.db`, `.env*`, `.venv/`, or `.streamlit/secrets.toml` files.
2. In [share.streamlit.io](https://share.streamlit.io), select the repository, branch **`main`**, and main file **`app.py`**.
3. Open **App Settings → Secrets** and add `ADMIN_PASSWORD` and `ADMIN_RECOVERY_CODE`.
4. Click **Deploy**.

---

## Assumptions and Limitations

### Assumptions
- Default demo pricing (`₹2` A4 B&W, `₹8` A4 Colour, `2×` A3, `10%` double-sided discount) and speed (`20 pages/min`, `1 min` handling) are representative campus shop defaults configurable by the operator.
- Seeded demonstration jobs use `DEMO_PIN = "123456"` (stored hashed); delete `printflow.db` and restart to regenerate demo data from scratch.
- Waiting times are approximate FIFO estimates based on queued pages ahead and do not account for physical paper jams or manual shop breaks.

### Limitations
- **No direct printer spooler/file upload:** Students enter page/spec metadata and deliver documents through the shop's preferred campus channel; operators manually advance job statuses.
- **Ephemeral SQLite storage on free cloud tiers:** On Streamlit Community Cloud, local `printflow.db` resets when the container redeploys or sleeps after inactivity (demo data re-seeds automatically on fresh startup). Multi-instance production scale would swap SQLite for managed Postgres/Supabase.

---

## Live Application Link

- **Public App URL:** `https://<app-name>.streamlit.app`
