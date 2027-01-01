"""Config loading, starting state, SQLite persistence and replay."""
import csv
import json
from pathlib import Path

import yaml
from sqlalchemy import create_engine

from .state import apply

CONFIG = Path(__file__).resolve().parents[1] / "config"
SPECIALTIES = ["Medicine", "Emergency", "Cardiology", "Neurology", "Pulmonology", "Orthopaedics",
               "Surgery", "ObsGyn", "Paediatrics", "Ophthalmology", "Gastro", "Urology"]
TABLES = {
    "patients": "mrn TEXT PRIMARY KEY, name, age, sex, blood",
    "encounters": "id TEXT PRIMARY KEY, mrn, case_key, channel, doctor_id, consultant_id, "
                  "triage, arrived, discharged",
    "specialties": "name TEXT PRIMARY KEY",
    "doctors": "id TEXT PRIMARY KEY, name, specialty, grade",
    "beds": "id TEXT PRIMARY KEY, type, room, state, current_stay_id, previous_stay_id",
    "bed_stays": "id TEXT PRIMARY KEY, encounter_id, bed_id, start_min, end_min",
    "case_templates": "code TEXT PRIMARY KEY, name, data",
    "inventory_items": "code TEXT PRIMARY KEY, kind, price",
    "stock_batches": "id TEXT PRIMARY KEY, item, qty, expiry_day",
    "invoices": "id TEXT PRIMARY KEY, encounter_id, total",
    "invoice_lines": "invoice_id, category, description, qty, rate, amount",
    "events": "seq INTEGER PRIMARY KEY, t, type, msg, data",
    "snapshots": "name TEXT PRIMARY KEY, data",
    "journal": "seq, t, memo, account, debit_paise, credit_paise",
    "purchase_orders": "id TEXT PRIMARY KEY, day, item, qty, value, approver",
    "claims": "encounter_id, payer, amount, outcome, paid",
    "payroll": "day, payee, fixed, addon, total",
    "agents": "name, department, unit, level, tasks, errors",
}


def _rows(name):
    with open(CONFIG / name, newline="", encoding="utf-8") as f:
        return {row["key"]: row for row in csv.DictReader(f)}


def _doctors():
    first = ["Asha", "Ravi", "Neha", "Imran", "Priya", "Arjun", "Kavya", "Sameer", "Leena", "Manoj"]
    last = ["Rao", "Mehta", "Kulkarni", "Sheikh", "Menon", "Gupta", "Bose", "Verma", "Naik", "Pillai"]
    grades = ["HOD", "Senior", "Specialist", "Resident"]
    return [{"id": f"DR{i + 1:02}", "name": f"Dr. {first[i % 10]} {last[(i + i // 10) % 10]}",
             "specialty": SPECIALTIES[i % 12], "grade": grades[i // 12]} for i in range(40)] + [
        {"id": "DR41", "name": "Dr. Farah Ansari", "specialty": "Anaesthesia", "grade": "Senior"},
        {"id": "DR42", "name": "Dr. Nitin Kale", "specialty": "Anaesthesia", "grade": "Specialist"}]


def load_config():
    return {"economy": yaml.safe_load((CONFIG / "economy.yaml").read_text(encoding="utf-8")),
            "layout": json.loads((CONFIG / "hospital_layout.json").read_text(encoding="utf-8")),
            "money": yaml.safe_load((CONFIG / "money.yaml").read_text(encoding="utf-8")),
            "org": yaml.safe_load((CONFIG / "org.yaml").read_text(encoding="utf-8")),
            "cases": _rows("cases.csv"), "items": _rows("items.csv"), "doctors": _doctors()}


def initial_state(cfg):
    beds = {bed: {"type": room["type"], "room": room["id"], "state": "Vacant",
                  "stay": None, "previous_stay": None}
            for room in cfg["layout"]["rooms"] for bed in room["beds"]}
    stock = {f"{key}-{tag}": {"item": key, "qty": 500, "expiry": expiry}
             for key, item in cfg["items"].items() if item["kind"] in ("med", "supply")
             for tag, expiry in (("A", 90), ("B", 365))}
    for prefix, count, litres in (("J", 40, 7000), ("S", 20, 1500)):  # jumbo and small cylinders
        for n in range(count):
            stock[f"O2-{prefix}{n:02}"] = {"item": "oxygen", "qty": litres, "expiry": 99999}
    return {"beds": beds, "stock": stock, "patients": {}, "encounters": {}, "stays": {},
            "charges": [], "o2_litres": 0, "accounts": {}, "pools": {}, "pos": [],
            "claims": [], "payslips": []}


def save(path, result):
    """Writes one run to a fresh SQLite file."""
    Path(path).unlink(missing_ok=True)
    cfg, state = result["cfg"], result["state"]
    invoices = {e: f"INV-{e}" for e in state["encounters"]}
    data = {
        "patients": [tuple(p.values()) for p in state["patients"].values()],
        "encounters": [tuple(e.values()) for e in state["encounters"].values()],
        "specialties": [(s,) for s in SPECIALTIES + ["Anaesthesia"]],
        "doctors": [tuple(d.values()) for d in cfg["doctors"]],
        "beds": [(i, *b.values()) for i, b in state["beds"].items()],
        "bed_stays": [(i, *s.values()) for i, s in state["stays"].items()],
        "case_templates": [(k, c["name"], json.dumps(c)) for k, c in cfg["cases"].items()],
        "inventory_items": [(k, i["kind"], float(i["price"])) for k, i in cfg["items"].items()],
        "stock_batches": [(i, *b.values()) for i, b in state["stock"].items()],
        "invoices": [(n, e, round(sum(c[-1] for c in state["charges"] if c[0] == e), 2))
                     for e, n in invoices.items()],
        "invoice_lines": [(invoices[c[0]], *c[1:]) for c in state["charges"]],
        "events": [(e["seq"], e["t"], e["type"], e["msg"], json.dumps(e["data"]))
                   for e in result["events"]],
        "snapshots": [("initial", json.dumps(result["initial"])), ("final", json.dumps(state))],
    }
    data["journal"] = [(e["seq"], e["t"], e["data"]["memo"], a, max(v, 0), max(-v, 0))
                       for e in result["events"] if e["type"] == "journal"
                       for a, v in e["data"]["lines"]]
    data["purchase_orders"] = [tuple(r.values()) for r in state["pos"]]
    data["claims"] = [tuple(r.values()) for r in state["claims"]]
    data["payroll"] = [tuple(r.values()) for r in state["payslips"]]
    org = result.get("org")
    data["agents"] = [(a.name, a.department, a.unit, a.level, a.tasks, a.errors)
                      for people in org.desks.values() for a in people] if org else []
    engine = create_engine(f"sqlite:///{path}")
    with engine.begin() as conn:
        for table, columns in TABLES.items():
            conn.exec_driver_sql(f"CREATE TABLE {table} ({columns})")
        for action in ("UPDATE", "DELETE"):  # the event log is append-only
            conn.exec_driver_sql(f"CREATE TRIGGER events_no_{action} BEFORE {action} ON events "
                                 "BEGIN SELECT RAISE(ABORT, 'event log is append-only'); END")
        for table, rows in data.items():
            if rows:
                marks = ",".join("?" * len(rows[0]))
                conn.exec_driver_sql(f"INSERT INTO {table} VALUES ({marks})", rows)
    engine.dispose()


def replay(path):
    """Rebuilds the final state from the first snapshot plus the event log."""
    engine = create_engine(f"sqlite:///{path}")
    with engine.connect() as conn:
        state = json.loads(conn.exec_driver_sql(
            "SELECT data FROM snapshots WHERE name = 'initial'").scalar_one())
        for t, kind, data in conn.exec_driver_sql("SELECT t, type, data FROM events ORDER BY seq"):
            apply(state, {"t": t, "type": kind, "data": json.loads(data)})
    engine.dispose()
    return state
