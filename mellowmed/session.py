"""The interactive hospital: one running simulation, viewed and controlled by role."""
import time
from collections import Counter

from .boss import Board
from .hospital import EXPENSES, Hospital, report
from .org import DEPARTMENTS
from .sim import span

HELP = """  run [days]          advance the clock (stops when something needs you)
  status              your department's view     inbox          decisions waiting
  approve N|all       say yes                    reject N|all   say no
  take [dept|all]     manual control             resume [dept|all]  back to autopilot
  dial [dept] 0-3     0 manual, 1 advised, 2 supervised (default), 3 full autopilot
  freeze on|off       stop the clock at each new decision
  beds [TYPE]  stock  salaries  history MRN      (as your role allows)
  order ITEM          urgent delivery in 4 hours, 25% extra
  view DEPT           boss only                  save FILE.db
  logout              switch role                quit"""
ACCESS = {"beds": {"boss", "clinical", "operations", "finance"},
          "stock": {"boss", "stores", "pharmacy", "finance"},
          "salaries": {"boss", "finance", "hr"}, "history": {"boss", "clinical"},
          "order": {"boss", "stores", "pharmacy"}, "save": {"boss"}}  # the database holds everything


class Session:
    def __init__(self, seed=1, per_day=28, cfg=None):
        self.h = Hospital(cfg, seed, days=365, per_day=per_day, agents=True, ai=True)
        self.k, self.org, self.money = self.h.kernel, self.h.org, self.h.finance
        self.org.dial = dict.fromkeys(DEPARTMENTS.values(), 2)
        self.org.freeze, self.alerts, self.warned = True, [], set()
        # live clock: `speed` simulated seconds pass for each real second
        self.speed, self.paused, self.sim, self.last, self.timer = 10, False, 0.0, None, time.monotonic
        self.board, self.trend = Board(self.k, self.money, seed), []
        self.sample()
        self.k.on("stockout", self.on_stockout)
        self.k.on("journal", self.on_journal)

    def alert(self, key, text):
        if key not in self.warned:  # each kind of alert interrupts once per run
            self.warned.add(key)
            self.alerts = self.alerts[-2:] + [f"day {self.day()}: {text}"]
            self.k.stop = True

    def on_stockout(self, event):
        if event["data"]["item"] == "oxygen":
            stuck = any("oxygen" in d[1] for d in self.org.inbox.values())
            fix = ("Its order is waiting for approval: open the inbox as boss." if stuck
                   else "Use 'order oxygen' for urgent delivery.")
            self.alert("oxygen", f"CRITICAL: out of oxygen. {fix}")

    def on_journal(self, event):
        if event["data"]["memo"].startswith("credit line draw"):
            self.alert("credit", "WARNING: cash is short, drawing on the credit line")

    def tick(self):
        """Moves the simulation forward by the real time since the last call."""
        now, last = self.timer(), self.last
        self.last = now
        if last is None or self.paused:
            return
        self.sim = max(self.sim, self.k.now) + (now - last) * self.speed / 60  # minutes
        target = min(int(self.sim), self.k.now + 10080)
        self.extend(target)
        before = self.day()
        while True:
            self.k.run(until=target)
            if not self.k.stop:
                self.k.now = max(self.k.now, target)
                break
            if self.org.freeze:
                self.paused, self.sim = True, self.k.now
                break
        if self.day() != before:
            self.warned = set()

    def boss_only(self, role):
        if role != "boss":
            raise ValueError("only the boss can do that")

    def do_pause(self, role):
        self.boss_only(role)
        self.paused = True
        return "Clock paused."

    def do_play(self, role):
        self.boss_only(role)
        self.paused, self.last = False, self.timer()
        return "Clock running."

    def do_speed(self, role, value):
        self.boss_only(role)
        if not 1 <= int(value) <= 3600:
            raise ValueError("speed is 1 to 3600")
        self.speed = int(value)
        return f"1 real second = {self.speed} simulated seconds."

    def sample(self):
        self.trend = (self.trend + [[self.k.state["accounts"]["Cash"] / 100, self.money.reputation]])[-80:]
        self.k.after(360, self.sample)

    def score(self, role):
        if role not in ("boss", "finance"):
            return None
        a = lambda name: self.k.state["accounts"].get(name, 0) / 100
        owed = sum(f + x for _, f, x in self.money.payslips(self.day())) / 100
        costs = [[n, a(n) + (owed if n == "Salaries" else 0)] for n in EXPENSES]
        income = -a("Revenue") - a("BoardIncome")
        safe = a("Cash") + sum(a(n) for n in ("AP", "SalaryPayable", "Deposits", "TaxPayable", "Loan"))
        payroll = sum(f for _, f, _ in self.money.payslips(self.money.last_paid_day + 30)) / 100
        cover = safe / payroll
        risk = ("Bankrupt" if self.money.bankrupt_day else
                "Low" if cover >= 0.6 else "Watch" if cover >= 0.25 else "High")
        return {"profit": income - sum(v for _, v in costs), "income": income, "costs": costs,
                "cash": a("Cash"), "safe": safe, "loan": -a("Loan"), "cover": round(cover * 100),
                "risk": risk, "reputation": round(self.money.reputation, 1), "trend": self.trend,
                "pools": [[p, v / 100] for p, v in self.k.state["pools"].items()],
                "right": self.board.right, "total": self.board.total}

    def do_board(self, role):
        self.boss_only(role)
        return "\n".join(f"[{n}] {c['ask']} (Rs {c['cost']:,}). Report: {c['report']}."
                          for n, c in self.board.open.items())

    def do_decide(self, role, number, answer):
        self.boss_only(role)
        self.board.decide(int(number), {"yes": True, "no": False}[answer])
        return "Decision recorded. You will see the result in one hospital day."

    def day(self):
        return self.k.now // 1440 + 1

    def clock(self):
        return f"day {self.day()} {self.k.now % 1440 // 60:02}:{self.k.now % 60:02}"

    def extend(self, until):
        while until + 31 * 1440 >= self.h.end:
            self.h.add_days(365)

    def run(self, days):
        before, start = len(self.k.log), self.k.now
        target = start + days * 1440
        self.extend(target)
        self.alerts, self.warned = [], set()
        self.k.run(until=target)
        if not self.k.stop:
            self.k.now = target
        done = Counter(e["data"]["desk"].split("/")[0].split(":")[0]
                       for e in self.k.log[before:] if e["type"] == "task")
        out = [f"Clock: {self.clock()} (ran {span(self.k.now - start)})", *self.alerts,
               "Agents did: " + (", ".join(f"{d} {n}" for d, n in done.items()) or "nothing yet")]
        return "\n".join(out)

    def command(self, role, line):
        words = line.split()
        if not words:
            return ""
        name, args = words[0].lower(), words[1:]
        handler = getattr(self, f"do_{name}", None)
        if not handler:
            return HELP
        if name in ACCESS and role not in ACCESS[name]:
            return f"Access denied: {role} cannot open {name}."
        try:
            return handler(role, *args)
        except (TypeError, ValueError, KeyError) as error:
            return f"Cannot do that ({error}). Type: help"

    def do_help(self, role):
        return HELP

    def do_run(self, role, days="1"):
        if int(days) < 1:
            raise ValueError("days must be 1 or more")
        text = self.run(int(days))
        mine = len(self.mine(role))
        if mine:
            text += f"\n{mine} decision(s) waiting for you (see inbox)."
        if len(self.org.inbox) > mine:
            text += f"\n{len(self.org.inbox) - mine} waiting for the boss or other departments."
        return text

    def scope(self, role, target):
        """Departments this role may control."""
        allowed = list(DEPARTMENTS.values()) if role == "boss" else [role]
        target = (target or ("all" if role == "boss" else role)).lower()
        if target == "all" and role == "boss":
            return allowed
        if target not in allowed:
            raise ValueError(f"{role} cannot control '{target}'")
        return [target]

    def set_dial(self, departments, level):
        for dept in departments:
            self.org.dial[dept] = level
        handed = self.org.hand_back()
        text = ", ".join(f"{d}={self.org.dial[d]}" for d in departments)
        return f"Autonomy: {text}" + (f". {handed} waiting decision(s) given to agents." if handed else "")

    def do_take(self, role, target=None):
        return self.set_dial(self.scope(role, target), 0)

    def do_resume(self, role, target=None):
        return self.set_dial(self.scope(role, target), 2)

    def do_dial(self, role, first, second=None):
        target, level = (first, second) if second is not None else (None, first)
        if int(level) not in range(4):
            raise ValueError("level is 0 to 3")
        return self.set_dial(self.scope(role, target), int(level))

    def do_freeze(self, role, setting):
        self.org.freeze = {"on": True, "off": False}[setting.lower()]
        return f"Freeze is {setting.lower()}."

    def mine(self, role):
        return {n: d for n, d in self.org.inbox.items()
                if role == "boss" or self.org.department(d[0]) == role}

    def do_inbox(self, role):
        rows = []
        for n, (desk, title, _, _, _, _, advice) in self.mine(role).items():
            hint = advice if self.org.dial.get(self.org.department(desk)) == 1 else ""
            rows.append(f"  [{n}] {desk}: {title}" + (f"  (agent advises: {hint})" if hint else ""))
        return "\n".join(rows) or "Nothing is waiting for you."

    def decide(self, role, which, yes):
        mine = self.mine(role)
        chosen = list(mine) if which == "all" else [int(which)]
        if any(n not in mine for n in chosen):
            raise ValueError("no such decision for you")
        for n in chosen:
            self.org.decide(n, yes, role)
        return f"{'Approved' if yes else 'Rejected'} {len(chosen)}."

    def do_approve(self, role, which):
        return self.decide(role, which, True)

    def do_reject(self, role, which):
        return self.decide(role, which, False)

    def do_view(self, role, department):
        if role != "boss":
            return "Access denied: only the boss can view other departments."
        return self.do_status(self.scope(role, department)[0])

    def do_status(self, role):
        head = f"{role.upper()} | {self.clock()}"
        if role in ("boss", "finance"):
            text = report({"state": self.k.state, "finance": self.money, "events": self.k.log,
                           "days": self.day(), "seed": self.h.seed, "org": None})
            owed = sum(f + a for _, f, a in self.money.payslips(self.day())) / 100
            dials = ", ".join(f"{d}={v}" for d, v in self.org.dial.items())
            return f"{head}\n{text}\n  salaries earned, not yet released: Rs {owed:,.0f}" + (
                f"\n  autonomy: {dials}" if role == "boss" else "")
        if role == "hr":
            grades = Counter(d["grade"] for d in self.h.cfg["doctors"])
            rows = [f"  {name:<8} {n} people x Rs {pay:,} a month = Rs {n * pay:,}"
                    for name, (n, pay) in self.money.m["staff"].items()]
            doctors = ", ".join(f"{g} {n}" for g, n in grades.items())
            return "\n".join([head, f"  doctors: {doctors}", *rows])
        if role == "stores":
            return f"{head}\n{self.do_stock(role)}"
        if role == "pharmacy":
            return f"{head}\n{self.do_stock(role)}"
        return f"{head}\n{self.do_beds(role)}"

    def do_beds(self, role, bed_type=None):
        beds = self.k.state["beds"]
        if not bed_type:
            counts = Counter((b["type"], b["state"]) for b in beds.values())
            return "\n".join(f"  {t:<10} {s:<9} {n:>3}" for (t, s), n in sorted(counts.items()))

        def who(stay_id):
            if not stay_id:
                return "-"
            encounter = self.k.state["stays"][stay_id]["encounter"]
            return self.k.state["encounters"][encounter]["mrn"]

        def out_day(stay_id):
            at = self.k.brain.expected.get(stay_id)
            return f"  expected out day {at // 1440 + 1}" if at else ""

        rows = [f"  {i:<9} {b['state']:<9} now {who(b['stay']):<10} before {who(b['previous_stay'])}{out_day(b['stay'])}"
                for i, b in beds.items() if b["type"].lower() == bed_type.lower()]
        return "\n".join(rows) or "No such bed type."

    def do_stock(self, role):
        items, totals = self.h.cfg["items"], Counter()
        for batch in self.k.state["stock"].values():
            totals[batch["item"]] += batch["qty"]
        if role == "finance":
            value = sum(q * self.money.cost(i) for i, q in totals.items()) / 100
            return f"  stock value: Rs {value:,.2f}"
        keep = {"pharmacy": lambda k: k == "med", "stores": lambda k: k != "med"}.get(role, bool)
        return "\n".join(f"  {i:<20} {q:>9,}" for i, q in totals.items() if keep(items[i]["kind"]))

    def may_order(self, role, item):
        kind = self.h.cfg["items"][item]["kind"]
        return kind in ("med", "supply", "gas") and (
            role == "boss" or role == ("pharmacy" if kind == "med" else "stores"))

    def low_stock(self, role):
        totals = Counter()
        for batch in self.k.state["stock"].values():
            totals[batch["item"]] += batch["qty"]
        return [[i, totals[i]] for i, info in self.h.cfg["items"].items()
                if self.may_order(role, i) and i not in self.money.rushing
                and totals[i] < (200000 if i == "oxygen" else 5 if self.money.cost(i) >= 500000 else 100)]

    def do_order(self, role, item=None):
        if not item:
            return "Which item? Type: order ITEM"
        if not self.may_order(role, item):
            raise ValueError(f"{role} cannot order {item}")
        return f"Urgent order placed: {self.money.urgent(item):,} {item}, arriving in 4 hours."

    def map(self, role):
        show = role in ("boss", "clinical", "operations")  # who is in the bed

        def mrn(stay):
            if not show or not stay:
                return None
            return self.k.state["encounters"][self.k.state["stays"][stay]["encounter"]]["mrn"]

        return [{"id": r["id"], "type": r["type"], "floor": r["floor"], "pos": r["pos"],
                 "beds": [[i, self.k.state["beds"][i]["state"], mrn(self.k.state["beds"][i]["stay"]),
                           mrn(self.k.state["beds"][i]["previous_stay"])] for i in r["beds"]]}
                for r in self.h.cfg["layout"]["rooms"]]

    def do_salaries(self, role):
        return "\n".join(
            f"  {d['id']} {d['name']:<22} {d['specialty']:<14} fixed {self.money.m['salary'][d['grade']]:>8,}"
            f"  add-ons due {self.money.addon.get(d['id'], 0) / 100:>10,.0f}" for d in self.h.cfg["doctors"])

    def do_history(self, role, mrn):
        patient = self.k.state["patients"][mrn.upper()]
        self.k.emit("access", role=role, mrn=patient["mrn"])  # audit trail
        out = [f"{patient['name']}, {patient['age']}{patient['sex']}, blood {patient['blood']}"]
        for e in self.k.state["encounters"].values():
            if e["mrn"] != patient["mrn"]:
                continue
            beds = [s["bed"] for s in self.k.state["stays"].values() if s["encounter"] == e["id"]]
            out.append(f"  {self.h.cfg['cases'][e['case']]['name']} via {e['channel']}, doctor "
                       f"{e['doctor']}, beds {', '.join(beds) or 'none'}, "
                       f"{'discharged' if e['discharged'] is not None else 'still here'}")
        return "\n".join(out)

    def do_save(self, role, path):
        from .db import save
        if not path.endswith(".db"):
            raise ValueError("file name must end in .db")
        save(path, self.h.result())
        return f"Saved to {path}"
