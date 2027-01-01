"""One patient visit: arrival -> triage -> OPD/ER/IPD/OT -> discharge -> bed cleaning."""
import json

from . import billing
from .ai import vitals
from .db import initial_state, load_config
from .kernel import Kernel
from .state import apply, available, fefo, free_bed

FIRST = ["Aarav", "Diya", "Kabir", "Meera", "Rohan", "Sara", "Ishaan", "Anaya", "Vikram", "Nisha"]
LAST = ["Sharma", "Patil", "Khan", "Iyer", "Das", "Deshmukh", "Singh", "Nair", "Joshi", "Roy"]
OT_MINUTES = {1: 45, 2: 90, 3: 150, 4: 300}
TIERS = ["General", "Executive", "VIP", "VVIP"]


def span(minutes):
    return f"{minutes // 60}h{minutes % 60:02}m"


class Visit:
    def __init__(self, kernel, cfg, key, tier=None, transfer=None):
        if key not in cfg["cases"]:
            raise ValueError(f"unknown case '{key}' (see: mellowmed cases)")
        self.k, self.rng, self.cfg, self.eco = kernel, kernel.rng, cfg, cfg["economy"]
        self.key, self.case = key, cfg["cases"][key]
        self.bed_type = self.case["bed"] or None
        if tier:
            if self.bed_type not in TIERS:
                raise ValueError("--tier applies only to ward-bed cases")
            self.bed_type = tier
        self.surgery = int(self.case["surgery"])
        self.los = round(int(self.case["los_h"]) * 60 * self.rng.uniform(0.85, 1.15))
        self.transfer = transfer
        if transfer:
            hours, target = transfer
            if not self.bed_type or not 0 < hours * 60 < self.los:
                raise ValueError("transfer time must fall inside an admitted stay")
            if target not in self.eco["room_rate"]:
                raise ValueError(f"unknown bed type '{target}'")
        self.doctor = self.pick(self.case["specialty"])
        self.consultant = self.pick(self.case["consult"]) if self.case["consult"] else None
        self.done, self.stay, self.stays, self.o2 = set(), None, 0, None
        self.id = None

    def pick(self, specialty):
        if self.k.brain:  # the least busy doctor of that specialty
            doctor = self.k.brain.assign([d for d in self.cfg["doctors"] if d["specialty"] == specialty])
            self.k.emit("ai", method="OPTIMIZER", what="assign", doctor=doctor["id"])
            return doctor
        return self.rng.choice([d for d in self.cfg["doctors"] if d["specialty"] == specialty])

    def schedule(self, arrive=None):
        if arrive is None:
            arrive = self.rng.randint(8 * 60, 20 * 60)
        route, wait = {"OPD": (self.opd, 30), "ER": (self.er, 10), "IPD": (self.admit, 30),
                       "DAY": (self.day_care, 60)}[self.case["channel"]]
        self.k.at(arrive, self.register)
        self.k.at(arrive + 5, self.triage)
        self.k.at(arrive + wait, route)

    def triage(self):
        true = int(self.case["triage"])
        if not self.k.brain:
            self.level = true
            return self.k.emit("note", f"triage level {true} (1 = critical)")
        self.level = self.k.brain.triage.predict(vitals(true, self.k.brain.rng))
        self.k.emit("ai", f"triage level {self.level} from vital signs (1 = critical)",
                    method="ML", what="triage", correct=self.level == true)

    def register(self):
        female = self.case["specialty"] == "ObsGyn"
        low, high = (1, 12) if self.case["specialty"] == "Paediatrics" else (20, 40) if female else (18, 80)
        mrn = f"MM-{self.rng.randint(100000, 999999)}"
        while mrn in self.k.state["patients"]:
            mrn = f"MM-{self.rng.randint(100000, 999999)}"
        self.id = f"E-{mrn}"
        patient = {"mrn": mrn, "name": f"{self.rng.choice(FIRST)} {self.rng.choice(LAST)}",
                   "age": self.rng.randint(low, high),
                   "sex": "F" if female else self.rng.choice("MF"),
                   "blood": self.rng.choice(["O+", "A+", "B+", "AB+", "O-", "A-", "B-", "AB-"])}
        encounter = {"id": self.id, "mrn": mrn, "case": self.key, "channel": self.case["channel"],
                     "doctor": self.doctor["id"],
                     "consultant": self.consultant["id"] if self.consultant else None,
                     "triage": int(self.case["triage"]), "arrived": self.k.now, "discharged": None}
        self.k.emit("registered", f"registered {mrn} via {self.case['channel']}",
                    patient=patient, encounter=encounter)

    def charge(self, category, text, qty, rate, **who):
        self.k.emit("charge", line=[self.id, category, text, qty, rate, round(qty * rate, 2)], **who)

    def in_stock(self, item, qty):
        if available(self.k.state, item, self.day()) >= qty:
            return True
        self.k.emit("stockout", f"out of stock: {item}", item=item)
        return False

    def has_bed(self, bed_type):
        if any(b["type"] == bed_type and b["state"] == "Vacant" for b in self.k.state["beds"].values()):
            return True
        self.k.emit("referred", f"no vacant {bed_type} bed, referred out", bed_type=bed_type)
        return False

    def day(self):
        return self.k.now // 1440 + 1

    def issue(self):
        if "items" in self.done:
            return
        self.done.add("items")
        parts = self.case["items"].split(";")
        for part in parts:
            key, qty = part.split(":")
            item, qty = self.cfg["items"][key], int(qty)
            kind, price = item["kind"], float(item["price"])
            if kind in ("med", "supply"):
                if not self.in_stock(key, qty):
                    continue
                self.k.emit("stock", picks=fefo(self.k.state, key, qty, self.day()))
            if kind == "supply":
                price = round(price * self.eco["supply_markup"], 2)
            self.charge(kind, key.replace("_", " "), qty, price)
        self.k.emit("note", f"{len(parts)} item lines issued (pharmacy, stores, lab)")

    def start_oxygen(self):
        if "o2" in self.done or not self.case["o2"]:
            return
        self.done.add("o2")
        flows, hours = self.case["o2"].split(":")
        flow = self.rng.randint(*map(int, flows.split("-")))
        self.k.emit("note", f"oxygen started at {flow} L/min")
        self.o2 = (flow, self.k.now)
        self.k.after(int(hours) * 60, self.stop_oxygen)

    def stop_oxygen(self):
        if not self.o2:
            return
        (flow, start), self.o2 = self.o2, None
        minutes = self.k.now - start
        litres = flow * minutes
        if not self.in_stock("oxygen", litres):
            return
        self.k.emit("stock", picks=fefo(self.k.state, "oxygen", litres, self.day()))
        rate = round(float(self.cfg["items"]["oxygen"]["price"]) * self.eco["supply_markup"], 2)
        self.charge("oxygen", f"{flow} L/min for {span(minutes)} (litres)", litres, rate)
        self.k.emit("oxygen", f"oxygen stopped, {litres} L used",
                    litres=litres, flow=flow, minutes=minutes)

    def occupy(self, bed_type):
        bed = free_bed(self.k.state, bed_type)
        isolate = self.case["isolate"] == "1"
        self.k.emit("bed", bed=bed, to="Reserved")
        self.k.emit("bed", bed=bed, to="Isolated" if isolate else "Occupied")
        self.stays += 1
        self.stay = f"{self.id}-S{self.stays}"
        self.k.emit("stay_start", f"moved into {bed} ({bed_type}{', isolation' if isolate else ''})",
                    stay=self.stay, encounter=self.id, bed=bed)

    def vacate(self):
        if not self.stay:
            return
        stay = self.k.state["stays"][self.stay]
        bed, minutes = stay["bed"], self.k.now - stay["start"]
        kind = self.k.state["beds"][bed]["type"]
        if kind == "ER":
            self.charge("emergency", f"ER bay {bed}, {span(minutes)}", 1,
                        billing.er_charge(minutes, self.eco))
        else:
            self.charge("room", f"{kind} {bed}, {span(minutes)} (12h cycles)",
                        billing.room_cycles(minutes, self.eco), self.eco["room_rate"][kind])
        stay_id, self.stay = self.stay, None
        self.k.emit("stay_end", f"left {bed} after {span(minutes)}", stay=stay_id)
        self.clean(stay_id)

    def clean(self, stay_id):
        bed = self.k.state["stays"][stay_id]["bed"]
        if self.k.org:  # a housekeeping agent has to send the cleaner first
            self.k.org.assign("Patient Operations/Housekeeping", f"clean {bed}",
                              lambda: self.start_cleaning(bed), priority=1)
        else:
            self.start_cleaning(bed)

    def start_cleaning(self, bed):
        info = self.k.state["beds"][bed]
        minutes = (self.eco["deep_clean_minutes"] if info["state"] == "Isolated"
                   else self.eco["cleaning_minutes"][info["type"]])
        self.k.emit("bed", f"{bed} cleaning started", bed=bed, to="Cleaning")
        self.k.after(minutes, lambda: self.k.emit("bed", f"{bed} vacant again", bed=bed, to="Vacant"))

    def fee(self, doctor):
        return self.eco["consult_fee"][doctor["grade"]]

    def visit(self, doctor, label):
        self.charge("doctor", f"{label}, {doctor['name']}", 1, self.fee(doctor), doctor=doctor["id"],
                    role="primary" if doctor is self.doctor else "consultant")
        self.k.emit("note", f"{label.lower()} by {doctor['name']} ({doctor['specialty']})")

    def opd(self):
        self.visit(self.doctor, "OPD consult")
        if self.bed_type:
            self.k.after(30, self.admit)
        else:
            self.issue()
            self.k.after(45, self.discharge)

    def er(self):
        if not self.has_bed("ER"):
            return self.discharge()
        self.occupy("ER")
        self.start_oxygen()
        self.issue()
        minutes = self.rng.randint(60, 240)
        if not self.bed_type and self.case["o2"]:
            minutes = max(minutes, int(self.case["o2"].split(":")[1]) * 60)
        self.k.after(minutes, self.er_done)

    def er_done(self):
        next_step = self.admit if self.bed_type else self.discharge
        if self.bed_type or self.surgery:
            self.vacate()
        if self.surgery:
            self.operate(next_step)
        else:
            next_step()

    def day_care(self):
        self.issue()
        self.operate(lambda: self.k.after(120, self.discharge))

    def operate(self, then):
        minutes = round(OT_MINUTES[self.surgery] * self.rng.uniform(0.8, 1.2))
        self.k.emit("note", f"surgery started by {self.doctor['name']}")

        def finish():
            self.charge("ot", f"Operation theatre, {span(minutes)}", 1,
                        billing.ot_charge(minutes, self.eco))
            self.charge("surgeon", f"Surgeon fee, level {self.surgery}", 1,
                        self.eco["ot"]["surgeon_fee"][self.surgery],
                        doctor=self.doctor["id"], role="surgeon")
            self.k.emit("note", "surgery finished")
            then()

        self.k.after(minutes, finish)

    def admit(self):
        if self.k.org:
            self.k.org.assign("Patient Operations/Bed Management",
                              f"admit {self.case['name']} to a {self.bed_type} bed",
                              self.do_admit, priority=0 if self.level <= 2 else 1,
                              reject=self.refer)
        else:
            self.do_admit()

    def refer(self):
        self.k.emit("referred", "admission refused, referred out", bed_type=self.bed_type)
        self.discharge()

    def do_admit(self):
        if not self.has_bed(self.bed_type):
            return self.discharge()
        self.occupy(self.bed_type)
        self.start_oxygen()
        self.issue()
        end = self.k.now + self.los
        brain = self.k.brain
        if brain:
            self.admitted = self.k.now
            self.predicted = brain.predict_hours(self.key, int(self.case["los_h"]))
            brain.expected[self.stay] = self.k.now + round(self.predicted * 60)
        for when in range(self.k.now, end, 1440):
            self.k.at(when, self.visit, self.doctor, "Doctor round")
        if self.consultant:
            self.k.after(min(240, self.los // 2), self.visit, self.consultant, "Consultant visit")
        if self.surgery and self.case["channel"] != "ER":
            self.k.after(min(120, self.los // 4), self.operate, lambda: None)
        if self.transfer:
            self.k.after(round(self.transfer[0] * 60), self.move, self.transfer[1])
        self.k.at(end, self.discharge)

    def move(self, bed_type):
        self.vacate()
        self.occupy(bed_type)

    def discharge(self):
        stay = self.k.state["stays"].get(self.stay)
        if self.k.org and stay and self.k.state["beds"][stay["bed"]]["type"] != "ER":
            self.k.org.assign("Clinical/Case Allocation", f"discharge clearance for {self.id}",
                              self.do_discharge, priority=1, reject=self.keep)
        else:
            self.do_discharge()

    def keep(self):
        self.visit(self.doctor, "Doctor round")
        self.k.after(1440, self.discharge)

    def do_discharge(self):
        brain = self.k.brain
        if brain:
            for doctor in (self.doctor, self.consultant):
                if doctor:
                    brain.load[doctor["id"]] -= 1
            if hasattr(self, "admitted"):
                hours = (self.k.now - self.admitted) / 60
                brain.learn_hours(self.key, hours)
                self.k.emit("stay_learned", error=abs(hours - self.predicted))
        self.stop_oxygen()  # a referred patient may leave while still on oxygen
        self.vacate()
        bill = billing.total(c for c in self.k.state["charges"] if c[0] == self.id)
        self.k.emit("discharged", f"discharged, bill Rs {bill:,.2f}", encounter=self.id)


def simulate(case=None, seed=1, tier=None, transfer=None, cfg=None):
    cfg = cfg or load_config()
    state = initial_state(cfg)
    initial = json.dumps(state)
    kernel = Kernel(state, apply, seed)
    if case is None:  # random arrival, weighted by how common each case is
        weights = [int(c["weight"]) for c in cfg["cases"].values()]
        case = kernel.rng.choices(list(cfg["cases"]), weights)[0]
    visit = Visit(kernel, cfg, case, tier, transfer)
    visit.schedule()
    kernel.run()
    return {"cfg": cfg, "seed": seed, "case": cfg["cases"][case], "id": visit.id,
            "initial": json.loads(initial), "state": state, "events": kernel.log,
            "total": billing.total(state["charges"])}


def clock(t):
    return f"Day {t // 1440 + 1:>2} {t % 1440 // 60:02}:{t % 60:02}"


def render(result):
    state = result["state"]
    p = state["patients"][state["encounters"][result["id"]]["mrn"]]
    out = [f"MellowMed | {result['case']['name']} | seed {result['seed']}",
           f"{p['name']} ({p['mrn']}), {p['age']}{p['sex']}, blood {p['blood']}", "", "TIMELINE"]
    out += [f"  {clock(e['t'])}  {e['msg']}" for e in result["events"] if e["msg"]]
    merged = {}
    for _, category, text, qty, rate, amount in state["charges"]:
        row = merged.setdefault((category, text, rate), [0, 0])
        row[0] += qty
        row[1] += amount
    out += ["", "INVOICE (Rs)"]
    out += [f"  {c:<9} {t:<44} {q:>7g} x {r:>10,.2f} = {a:>12,.2f}"
            for (c, t, r), (q, a) in merged.items()]
    out.append(f"  {'TOTAL':<77}{result['total']:>12,.2f}")
    return "\n".join(out)
