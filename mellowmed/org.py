"""Department hierarchy of rule-based agents. Work waits in priority queues (heaps) per desk."""
import heapq
import random
from itertools import count

FIRST = ["Aditi", "Bharat", "Chitra", "Dev", "Esha", "Farhan", "Gauri", "Harsh", "Isha", "Jatin",
         "Komal", "Lalit", "Mira", "Nakul", "Ojas", "Pooja", "Rahul", "Sneha"]
LAST = ["Agarwal", "Bhatt", "Chavan", "Dutta", "Fernandes", "Ghosh", "Hegde", "Jain", "Kapoor",
        "Lal", "Mishra", "Pandey", "Reddy"]


DEPARTMENTS = {"Finance": "finance", "HR": "hr", "Clinical": "clinical",
               "Patient Operations": "operations", "Stores": "stores", "Pharmacy": "pharmacy"}


def chart(cfg):
    """Returns desks: key -> list of (name, department, unit, level)."""
    number = count()

    def person(dept, unit, level):
        n = next(number)
        return (f"{FIRST[n % len(FIRST)]} {LAST[n % len(LAST)]}", dept, unit, level)

    desks = {}
    for dept, units in cfg["org"]["departments"].items():
        desks[f"{dept}:head"] = [person(dept, "", "head")]
        for unit in units:
            desks[f"{dept}/{unit}:sub"] = [person(dept, unit, "sub-head")]
            desks[f"{dept}/{unit}"] = [person(dept, unit, "member") for _ in range(2)]
    return desks


class Agent:
    def __init__(self, name, department, unit, level):
        self.name, self.department, self.unit, self.level = name, department, unit, level
        self.busy, self.free_since, self.streak = False, 0, 0
        self.tasks, self.errors, self.wait = 0, 0, 0


class Org:
    def __init__(self, kernel, cfg, seed):
        self.k, self.cfg, self.rules = kernel, cfg, cfg["org"]
        self.rng = random.Random(seed + 1000)  # own stream, so agents stay deterministic
        self.order, self.ticket = count(), count(1)
        self.dial = dict.fromkeys(DEPARTMENTS.values(), 3)  # 3 = full autopilot
        self.inbox, self.freeze = {}, False
        self.desks = {key: [Agent(*p) for p in people] for key, people in chart(cfg).items()}
        self.desks["Boss"] = [Agent("You (Boss)", "Boss", "", "boss")]
        self.queues = {key: [] for key in self.desks}
        self.missed, self.caught, self.audited, self.escalations = [], 0, 0, 0
        for event, handler in [("registered", self.paper("Patient Operations/Registration", "register patient")),
                               ("stay_start", self.paper("Patient Operations/Bed Management", "record bed allotment")),
                               ("stay_end", self.paper("Clinical/Nursing", "discharge or transfer checklist")),
                               ("discharged", self.paper("Finance/Billing and Claims", "check invoice")),
                               ("referred", self.paper("Clinical/Case Allocation", "referral letter")),
                               ("receive", self.paper("Stores/Central Store", "check delivery")),
                               ("po", self.paper("Stores/Procurement", "send order to vendor")),
                               ("oxygen", self.paper("Stores/Oxygen and Gases", "log oxygen use")),
                               ("claim", self.paper("Finance/Payments", "reconcile claim")),
                               ("stockout", self.paper("Stores/Stock Audit", "investigate stock-out")),
                               ("charge", self.on_charge), ("stock", self.on_stock)]:
            kernel.on(event, handler)

    def paper(self, desk, title):
        return lambda event: self.assign(desk, title)

    def on_charge(self, event):
        category, text = event["data"]["line"][1:3]
        desk = {"lab": "Patient Operations/Diagnostics", "ot": "Patient Operations/OT Scheduling",
                "set": "Stores/Sterilization", "surgeon": "Clinical/Privileges"}.get(category)
        if desk:
            self.assign(desk, f"process {category}: {text}")

    def on_stock(self, event):
        if event["data"].get("expired"):
            return self.assign("Pharmacy/Batch and Expiry", "write off expired stock")
        item = self.k.state["stock"][event["data"]["picks"][0][0]]["item"]
        if item == "sedative":
            self.assign("Pharmacy/Controlled Drugs", "controlled drug register")
        elif self.cfg["items"][item]["kind"] == "med":
            self.assign("Pharmacy/Dispensing", f"dispense {item}")

    def department(self, desk):
        return "boss" if desk == "Boss" else DEPARTMENTS[desk.split("/")[0].split(":")[0]]

    def needs_you(self, desk):
        if desk == "Boss":  # payroll release, large orders and refunds
            return self.dial["finance"] < 3
        return self.dial[self.department(desk)] <= 1

    def assign(self, desk, title, action=None, priority=2, minutes=None, reject=None, advice="approve"):
        if action and self.needs_you(desk):
            self.inbox[next(self.ticket)] = (desk, title, action, priority, minutes, reject, advice)
            self.k.stop = self.k.stop or self.freeze
            return
        # a long queue is escalated: the sub-head takes the new task
        if desk + ":sub" in self.desks and len(self.queues[desk]) >= self.rules["escalate_above"]:
            desk, self.escalations = desk + ":sub", self.escalations + 1
        task = (title, action, minutes or self.rules["task_minutes"], self.k.now, reject, advice)
        heapq.heappush(self.queues[desk], (priority, next(self.order), task))
        self.dispatch(desk)

    def decide(self, number, yes, who):
        desk, title, action, _, _, reject, _ = self.inbox.pop(number)
        self.k.emit("decision", desk=desk, title=title, approved=yes, by=who)
        if yes:
            action()
        elif reject:
            reject()

    def hand_back(self):
        """Waiting decisions that no longer need you go back to the agents."""
        free = [n for n, d in self.inbox.items() if not self.needs_you(d[0])]
        for n in free:
            desk, title, action, priority, minutes, reject, advice = self.inbox.pop(n)
            self.assign(desk, title, action, priority, minutes, reject, advice)
        return len(free)

    def dispatch(self, desk):
        while self.queues[desk]:
            idle = [a for a in self.desks[desk] if not a.busy]
            if not idle:
                return
            agent = min(idle, key=lambda a: a.tasks)  # balance the load
            _, _, task = heapq.heappop(self.queues[desk])
            agent.busy = True
            if self.k.now - agent.free_since >= 30:  # a break clears fatigue
                agent.streak = 0
            agent.streak += 1
            slower = 1 + min(agent.streak, 20) * 0.02
            self.k.after(round(task[2] * slower), self.finish, desk, agent, task)

    def finish(self, desk, agent, task):
        title, action, minutes, created, reject, advice = task
        agent.busy, agent.free_since = False, self.k.now
        agent.tasks += 1
        agent.wait += self.k.now - created
        mistake = agent.level == "member" and self.rng.random() < self.rules["error_rate"]
        self.k.emit("task", desk=desk, agent=agent.name, title=title, method="RULE", mistake=mistake)
        if mistake:
            agent.errors += 1
            if self.rng.random() < self.rules["review_catch"]:
                self.caught += 1
                self.assign(desk, title, action, 1, minutes, reject, advice)  # redo before acting
                return self.dispatch(desk)
            self.missed.append((desk, title))
        if action:
            action()
        self.dispatch(desk)

    def daily(self):
        """Morning routine for every unit, plus the audit of mistakes that slipped through."""
        for key in self.desks:
            if "/" in key and ":" not in key:
                self.assign(key, "daily review", priority=3, minutes=20)
        for desk, title in self.missed:
            self.audited += 1
            self.assign("Finance/Tax and Audit", f"audit finding: {title}", priority=1, minutes=15)
        self.missed = []

    def summary(self):
        rows = {}
        for agent in (a for people in self.desks.values() for a in people if a.level != "boss"):
            row = rows.setdefault(agent.department, [0, 0, 0, 0])
            for i, value in enumerate((1, agent.tasks, agent.wait, agent.errors)):
                row[i] += value
        return rows
