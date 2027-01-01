# MellowMed

**A discrete-event simulation of a 154-bed hospital, from patient arrival to invoice and payroll.**

MellowMed runs a whole hospital as a deterministic simulation. Patients arrive, are triaged, treated, admitted, operated on and discharged. Every rupee is posted to a double-entry ledger, and 108 rule-based agents handle the paperwork. You can run it from the command line or watch and control it in a browser.

---

## Overview

Hospital operations are hard to rehearse. Beds, theatres, oxygen, pharmacy batches and cash all interact, and a failure in one area (an empty oxygen store, an unpaid insurance claim, a salary run that drains cash) only shows up after real patients are affected. MellowMed exists so that these interactions can be studied, tested and explained without risk.

It is built for:

- **Students and educators** who want a realistic, inspectable system to learn from.
- **Engineers** interested in discrete-event simulation, event sourcing and double-entry accounting in code.
- **Operations researchers** testing policies such as reorder rules, payroll timing or bed allocation.

## How It Works

**Execution model.** `engine` is a discrete-event kernel (`mellowmed/kernel.py`). A `heapq` min-heap holds future events keyed by `(time, sequence)`, so actions scheduled for the same minute run in FIFO order. The clock jumps from event to event rather than ticking every minute. A seeded `random.Random` is the only source of randomness, so identical seeds give identical output.

**State handling.** Every state change is an event passed to one reducer, `apply()` in `state.py`. Events are appended to an SQLite `events` table whose triggers reject `UPDATE` and `DELETE`. A snapshot plus the event log rebuilds the final state exactly (`db.replay`).

**Money.** Amounts are kept in integer paise. Each journal entry must balance to zero, and the trial balance is checked after every run. Cash is split into five pools (Payroll, Procurement, Operating, Reserve, Capex). A short pool borrows from Reserve, then from other pools, then from a credit line.

**Concurrency model.** Everything runs on one thread. Concurrency is modelled as interleaved events in the simulated timeline, so there are no locks or races. The only real-time element is the browser's live clock, which converts elapsed wall-clock seconds into simulated time at a chosen speed.

**Web layer.** `web.py` serves a single page on `127.0.0.1` with `http.server`. It checks the `Host` header and requires a JSON content type. Each browser session maps to a role, and every command passes through the same access rules as the terminal.

## Key Features

- **Patient pathway:** OPD, emergency, IPD, day-care and theatre flows across 45 case templates, with weighted arrivals.
- **Bed management:** 154 beds in six states (Vacant, Reserved, Occupied, Isolated, Cleaning, Maintenance), with previous-occupant tracking and mid-stay transfers.
- **12-hour room billing:** a one-hour grace period, half-cycle rounding up to six hours, and hourly emergency charges.
- **Stock and pharmacy:** first-expiry-first-out batch picking, oxygen metered as flow × minutes, and reorder rules.
- **Finance:** deposits, insurer and corporate claims with partial approvals, discounts, write-offs, payroll release and a scorecard.
- **Department agents:** 6 heads, 34 sub-heads and 68 members, each desk with a priority queue, plus mistakes that are caught or audited.
- **Autonomy control:** each department can run on autopilot or be taken over manually, and the boss can make high-impact calls.
- **Authentication:** one password per role, hashed with `hashlib.scrypt` and per-role salts, with lockout after three failed attempts and a login log.
- **Learned components:** triage by Gaussian naive Bayes on synthetic vital signs, demand forecasting by exponential smoothing with three candidate smoothing factors, and a learned average length of stay.
- **Browser dashboard:** live clock, auto-refresh every two seconds, role-specific views, and a three.js 3D building map.

**Honest limitations:** learned components contribute about 16% of agent decisions in a typical run. No local language model or retrieval system is implemented yet. Training data is synthetic. The case templates, tariffs and rules are invented for simulation and are not medical or financial guidance.

## Tech Stack & Core Dependencies

**Python:** 3.9 or newer (`requires-python = ">=3.9"`). Tested on 3.12 and 3.15.

**Standard library:** `heapq` (event queue and FEFO batches), `random` (seeded reproducibility), `sqlite3` via SQLAlchemy, `hashlib.scrypt` and `hmac` (passwords), `http.server` and `json` (web layer), `unittest` (tests), `argparse` and `getpass` (CLI).

**Third-party:**
- **SQLAlchemy ≥ 2.0:** a thin connection layer over SQLite, chosen so the storage engine can be swapped later without rewriting the simulation.
- **PyYAML ≥ 6:** reads the economic and organisational configuration in `config/`.

**Browser (loaded from CDNs, not installed):** three.js r128 from cdnjs for the 3D view, and Google Fonts for typography. The dashboard needs internet access for these, but the simulation itself does not.

## Environment & Web-Based Quick Start

### GitHub Codespaces

1. Click **Code → Codespaces → Create codespace on main**.
2. In the terminal, run the commands in the next section. Codespaces forwards port 8000, so open the forwarded address in your browser.

### Virtual environment (venv)

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
python -m pip install -e .
```

### Alternatives

```bash
# uv
uv venv && uv pip install -e .

# poetry (after adding a pyproject [tool.poetry] section, if you prefer)
poetry install
```

### Environment variables (`.env`)

MellowMed needs no secrets and reads no environment variables. Passwords are stored as hashes in `mellowmed_users.json`, which is created on first run and ignored by Git. If you add configuration later, put it in `.env` and keep that file out of version control (already covered by `.gitignore`).

### Running

```bash
python -m mellowmed cases                    # list the 45 case templates
python -m mellowmed run --case stroke --seed 42
python -m mellowmed month --seed 1           # 30 days, autopilot, prints the books
python -m mellowmed setup                    # create the seven role passwords
python -m mellowmed play                     # terminal session
python -m mellowmed web                      # browser dashboard on http://127.0.0.1:8000
python -m unittest -v                        # run the test suite
```

Use `python -m mellowmed` rather than the `mellowmed` command on Windows if Python's Scripts folder is not on PATH.

## Repository Structure

```
.
├── README.md                    # this file
├── LICENSE                      # MIT
├── pyproject.toml               # package metadata, dependencies, entry point
├── .gitignore                   # excludes databases, passwords, caches
├── .github/
│   └── workflows/
│       └── ci.yml               # tests and smoke run on every push
├── config/
│   ├── economy.yaml             # room rates, billing cycle, ER/OT charges, cleaning times
│   ├── money.yaml               # cash pools, salaries, payer mix, PO limits, deposits
│   ├── org.yaml                 # departments, units, error rates, escalation rule
│   ├── cases.csv                # 45 case templates: channel, bed, length of stay, oxygen, items
│   ├── items.csv                # catalogue: medicines, supplies, lab tests, sets, gas prices
│   └── hospital_layout.json     # 154 beds, rooms and floors (generated, used by the 3D map)
├── mellowmed/
│   ├── __init__.py
│   ├── __main__.py              # entry point for `python -m mellowmed`
│   ├── cli.py                   # argparse commands: run, month, play, web, setup, cases, org
│   ├── kernel.py                # event heap, clock, seeded RNG, event bus, stop/resume
│   ├── state.py                 # event reducer, bed state machine, FEFO stock picking
│   ├── billing.py               # pure functions: 12-hour cycles, ER and OT charges
│   ├── sim.py                   # one patient's pathway from arrival to discharge
│   ├── money.py                 # double-entry ledger, pools, payers, payroll, purchasing
│   ├── hospital.py              # Hospital class: random arrivals, daily close, month report
│   ├── org.py                   # department desks, priority queues, mistakes and audits
│   ├── ai.py                    # triage classifier, demand forecaster, length-of-stay model
│   ├── boss.py                  # boss-level proposals with good and trap outcomes
│   ├── auth.py                  # role passwords (scrypt), lockout, login log
│   ├── session.py               # interactive commands, access rules, live clock
│   ├── web.py                   # local HTTP server and JSON API
│   ├── index.html               # single-page dashboard (plain JavaScript and three.js)
│   └── db.py                    # config loading, SQLite schema, append-only log, replay
├── tests/                       # unittest suite: M1–M6b acceptance and behaviour tests
└── tools/
    └── make_layout.py           # regenerates config/hospital_layout.json
```

Generated files such as `mellowmed_month.db`, `mellowmed_users.json` and `*.egg-info/` are not committed.

## Realistic Roadmap

1. **Type hints and static checking.** Add annotations to the public functions in `kernel.py`, `state.py` and `money.py`, then check them with `mypy` in CI. These are the modules where a wrong type would silently corrupt the ledger.
2. **Structured logging and telemetry.** Replace the `print` statements in the CLI with `logging` and emit one JSON line per simulated day (bed occupancy, cash, stock-outs). That makes long runs easy to analyse and compare.
3. **Local language model and document search.** Add an optional retrieval layer over the hospital's own policy documents, with a rule-based fallback so the simulation still runs without a model. This is the next step toward the AI share the project is meant to demonstrate.

## Contributing

Run `python -m unittest` before opening a pull request. Keep the simulation deterministic: any new randomness must come from the seeded generator passed through the kernel.