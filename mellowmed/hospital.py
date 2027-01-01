"""Runs the whole hospital for many days: random arrivals plus the money engine."""
import json
from collections import Counter

from .ai import Brain
from .db import initial_state, load_config
from .kernel import Kernel
from .money import Finance
from .org import Org
from .sim import Visit
from .state import apply

EXPENSES = ["Salaries", "COGS", "Overheads", "Discounts", "BadDebt", "Wastage", "Investments", "Penalties"]


class Hospital:
    def __init__(self, cfg=None, seed=1, days=30, per_day=28, payday=30, approve=None, agents=False, ai=False):
        cfg = self.cfg = cfg or load_config()
        self.seed, self.days, self.per_day = seed, days, per_day
        kernel = self.kernel = Kernel(initial_state(cfg), apply, seed)
        finance = self.finance = Finance(kernel, cfg, payday, approve, ai=ai)
        # Finance subscribes before the agents, so it hears every event first
        org = self.org = finance.org = kernel.org = Org(kernel, cfg, seed) if agents else None
        kernel.brain = Brain(seed) if ai else None
        finance.open_books()
        self.initial = json.dumps(kernel.state)
        self.keys = list(cfg["cases"])
        self.weights = [int(cfg["cases"][k]["weight"]) for k in self.keys]
        self.days = 0
        self.add_days(days)
        self.next_arrival()

    def add_days(self, count):
        """Schedules the daily work for more days, so a running hospital never ends."""
        kernel, finance, org = self.kernel, self.finance, self.org
        for day in range(self.days + 1, self.days + count + 1):
            kernel.at(day * 1440 - 1, finance.close_day, day)
            if org:
                morning = (day - 1) * 1440
                kernel.at(morning + 480, org.daily)
                kernel.at(morning + 540, finance.payroll_check, day)
        self.days += count
        self.end = self.days * 1440 - 1

    def arrive(self):
        case = self.kernel.rng.choices(self.keys, self.weights)[0]
        Visit(self.kernel, self.cfg, case).schedule(self.kernel.now)
        self.next_arrival()

    def next_arrival(self):
        rate = self.per_day * (0.5 + self.finance.reputation / 140)  # reputation draws patients
        gap = self.kernel.rng.expovariate(rate / 1440)
        self.kernel.after(max(1, round(gap)), self.arrive)

    def result(self):
        return {"cfg": self.cfg, "seed": self.seed, "days": self.days,
                "initial": json.loads(self.initial), "state": self.kernel.state,
                "events": self.kernel.log, "finance": self.finance, "org": self.org}


def simulate_month(seed=1, days=30, per_day=28, payday=30, approve=None, cfg=None, agents=False, ai=False):
    hospital = Hospital(cfg, seed, days, per_day, payday, approve, agents, ai)
    hospital.kernel.run(until=hospital.end)
    hospital.kernel.now = hospital.end
    hospital.finance.finish(days)
    return hospital.result()


def report(result):
    state, f = result["state"], result["finance"]
    acc = lambda name: state["accounts"].get(name, 0) / 100
    revenue = -acc("Revenue") - acc("BoardIncome")
    profit = revenue - sum(acc(e) for e in EXPENSES)
    safe = acc("Cash") + sum(acc(a) for a in ("AP", "SalaryPayable", "Deposits", "TaxPayable", "Loan"))
    count = lambda kind: sum(e["type"] == kind for e in result["events"])
    row = lambda name, value: f"  {name:<34}{value + 0.0:>18,.2f}"
    out = [f"MellowMed | {result['days']} days | seed {result['seed']}",
           f"  patients {count('registered')}, discharged {count('discharged') - count('referred')}, "
           f"referred out {count('referred')}, stock-outs {count('stockout')}",
           "", "PROFIT AND LOSS (Rs)", row("Revenue", revenue)]
    out += [row(e, 0 - acc(e)) for e in EXPENSES]
    out += [row("Profit", profit), "", "CASH AND LIABILITIES", row("Cash", acc("Cash"))]
    out += [row(f"  {p} pool", v / 100) for p, v in state["pools"].items()]
    out += [row("Unbilled (still admitted)", acc("Unbilled")), row("Owed by patients", acc("AR")), row("Owed by insurers/panels", acc("ClaimsAR")),
            row("Owed to vendors", -acc("AP")), row("Salaries not released", -acc("SalaryPayable")),
            row("Credit line used", -acc("Loan")), row("Safe to spend", safe), "", "SCORECARD"]
    by = {}
    for po in state["pos"]:
        by[po["approver"]] = by.get(po["approver"], 0) + 1
    out += [f"  purchase orders: {len(state['pos'])} {by}",
            f"  salaries released: Rs {sum(p['total'] for p in state['payslips']):,.2f}",
            f"  insurance/panel claims settled: {len(state['claims'])}",
            f"  reputation: {f.reputation:.1f}/100{'  WARNING' if f.reputation < 40 else ''}",
            f"  status: {f'BANKRUPT on day {f.bankrupt_day}' if f.bankrupt_day else 'solvent'}",
            row("Trial balance (must be 0)", sum(state["accounts"].values()) / 100)]
    if f.ai:
        ai = [e["data"] for e in result["events"] if e["type"] == "ai"]
        kinds = Counter(d.get("what", "reorder") for d in ai)
        right = sum(d.get("correct", False) for d in ai)
        errors = [d["error"] for e in result["events"] if e["type"] == "stay_learned" for d in [e["data"]]]
        out.append(f"  AI decisions: triage {kinds['triage']} ({100 * right / max(kinds['triage'], 1):.0f}% right), "
                   f"doctor assignment {kinds['assign']}, forecaster reorders {kinds['reorder']}")
        out.append(f"  AI share of all agent decisions: {100 * len(ai) / max(len(ai) + count('task'), 1):.1f}%")
        if errors:
            out.append(f"  length-of-stay model: off by {sum(errors) / len(errors):.0f} hours on average")
    org = result["org"]
    if org:
        out += ["", "DEPARTMENTS          agents    tasks  avg minutes  mistakes"]
        out += [f"  {name:<19}{n:>6}{tasks:>9}{wait / max(tasks, 1):>13.1f}{errors:>10}"
                for name, (n, tasks, wait, errors) in org.summary().items()]
        out.append(f"  mistakes caught at review {org.caught}, found by audit {org.audited}, "
                   f"escalations {org.escalations}")
    return "\n".join(out)
