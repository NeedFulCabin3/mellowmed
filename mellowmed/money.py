"""Money engine: double-entry ledger, cash pools, payers, payroll and purchasing.
It listens to hospital events and posts journal events, so replay rebuilds the books."""
from math import ceil

from .ai import Forecaster


def paise(rupees):
    return round(rupees * 100)


class Finance:
    def __init__(self, kernel, cfg, payday=30, approve=None, org=None, ai=False):
        self.ai = Forecaster() if ai else None
        self.k, self.rng, self.cfg, self.m = kernel, kernel.rng, cfg, cfg["money"]
        self.payday, self.approve, self.org = payday, approve, org
        self.rushing = set()
        self.payer, self.deposit, self.bill, self.addon, self.used = {}, {}, {}, {}, {}
        self.ordering, self.declined, self.payroll_open = set(), {}, False
        self.payroll_due = False
        self.last_paid_day, self.negative_days, self.bankrupt_day = 0, 0, None
        self.reputation, self.po_no, self.surgeries = 70.0, 0, 0
        for kind, handler in [("registered", self.on_registered), ("stay_start", self.on_stay),
                              ("charge", self.on_charge), ("discharged", self.on_discharge),
                              ("stock", self.on_stock), ("referred", lambda e: self.rate(-1.5)),
                              ("stockout", self.on_stockout)]:
            kernel.on(kind, handler)

    # ---- ledger and pools ----
    def balance(self, account):
        return self.k.state["accounts"].get(account, 0)

    def post(self, memo, lines, pools=None):
        self.k.emit("journal", memo=memo, lines=lines, pools=pools or {})

    def move(self, memo, debit, credit, amount):
        if amount:
            self.post(memo, [[debit, amount], [credit, -amount]])

    def split(self, amount):
        shares = {p: amount * pct // 100 for p, pct in self.m["pools"].items()}
        shares["Reserve"] += amount - sum(shares.values())  # rounding remainder
        return shares

    def collect(self, memo, amount, credit):
        if amount:
            self.post(memo, [["Cash", amount], [credit, -amount]], self.split(amount))

    def pay(self, memo, amount, debit, pool):
        """Pays from one pool; a shortfall is borrowed from Reserve, then idle pools, then credit."""
        if not amount:
            return
        pools = self.k.state["pools"]
        short = amount - max(pools[pool], 0)
        for lender in ("Reserve", "Capex", "Procurement", "Operating"):
            take = min(short, max(pools[lender], 0))
            if lender != pool and take > 0:
                self.post(f"{lender} lends to {pool}", [], {lender: -take, pool: take})
                short -= take
        room = paise(self.m["credit_limit"]) + self.balance("Loan")
        if short > 0 and room > 0:
            draw = min(short, room)
            self.post(f"credit line draw for {pool}", [["Cash", draw], ["Loan", -draw]], {pool: draw})
        self.post(memo, [[debit, amount], ["Cash", -amount]], {pool: -amount})

    # ---- stock ----
    def cost(self, item):
        info = self.cfg["items"][item]
        ratio = self.m["med_cost_ratio"] if info["kind"] == "med" else 1
        return paise(float(info["price"]) * ratio)

    def open_books(self):
        units = self.m["opening_units"]
        for batch in self.k.state["stock"].values():  # realistic opening quantities
            if batch["item"] != "oxygen":
                costly = self.cost(batch["item"]) >= paise(units["costly_above"])
                batch["qty"] = units["costly" if costly else "normal"]
        for n in range(40, 100):  # a month-long hospital needs a bigger oxygen store
            self.k.state["stock"][f"O2-J{n:02}"] = {"item": "oxygen", "qty": 7000, "expiry": 99999}
        cash = paise(self.m["opening_cash"])
        stock = sum(b["qty"] * self.cost(b["item"]) for b in self.k.state["stock"].values())
        self.k.state["accounts"].update(Cash=cash, Inventory=stock, Equity=-(cash + stock))
        self.k.state["pools"].update(self.split(cash))

    def on_stock(self, event):
        data, expired = event["data"], event["data"].get("expired", False)
        for batch, qty in data["picks"]:
            item = self.k.state["stock"][batch]["item"]
            if not expired:
                self.used[item] = self.used.get(item, 0) + qty
                if self.ai:
                    self.ai.observe(item, qty)
            self.move(f"{'expired' if expired else 'used'} {item}",
                      "Wastage" if expired else "COGS", "Inventory", qty * self.cost(item))
        for item in {self.k.state["stock"][b]["item"]: 0 for b, _ in data["picks"]}:
            self.reorder(item)

    def on_stockout(self, event):
        self.rate(-0.5)
        self.reorder(event["data"]["item"])

    def reorder(self, item):
        if item in self.ordering or item in self.declined:
            return
        day = self.k.now // 1440 + 1
        daily = self.used.get(item, 0) / max(self.k.now / 1440, 1)
        lead = self.rng.randint(*self.m["lead_days"])
        gas = item == "oxygen"
        safety = 200000 if gas else 5 if self.cost(item) >= paise(5000) else 60 + 2 * daily
        on_hand = sum(b["qty"] for b in self.k.state["stock"].values()
                      if b["item"] == item and b["expiry"] > day)
        longest = self.m["lead_days"][1]
        point = daily * longest + safety  # the fixed rule
        floor = 200000 if gas else 4 if self.cost(item) >= paise(5000) else 40
        learned = self.ai and self.ai.reorder_point(item, longest, floor)
        if learned:
            daily, point = learned
        if on_hand > point:
            return
        if learned:
            self.k.emit("ai", method="ML", item=item, forecast=round(daily, 1), point=round(point))
        qty = ceil(max(daily * 14, 140000 if gas else safety * 2))
        if gas:
            qty = ceil(qty / 7000) * 7000
        value = qty * self.cost(item)
        limits = self.m["po_limits"]
        approver = ("Sub-head" if value <= paise(limits["sub_head"])
                    else "Head" if value <= paise(limits["head"]) or gas else "Boss")  # oxygen cannot wait
        self.ordering.add(item)
        question = f"Day {day}: reorder {qty} {item} for Rs {value / 100:,.0f}? ({on_hand} left)"
        order = lambda: self.place(item, qty, value, approver, lead, question)
        if not self.org:
            return order()
        desk = {"Sub-head": "Finance/PO Approvals:sub", "Head": "Finance:head", "Boss": "Finance:head"}[approver]
        buyer = "Pharmacy/Dispensing" if self.cfg["items"][item]["kind"] == "med" else "Stores/Procurement"
        skip = lambda: self.snooze(item)
        advice = f"approve, {on_hand} left"
        self.org.assign(buyer, f"requisition {qty} {item}", lambda: self.org.assign(
            desk, f"approve PO for {item}, Rs {value / 100:,.0f}", order, priority=0, minutes=15,
            reject=skip, advice=advice), priority=0, reject=skip, advice=advice)

    def snooze(self, item):
        self.ordering.discard(item)
        self.declined[item] = self.k.now // 1440 + 4  # not asked again for 3 days

    def place(self, item, qty, value, approver, lead, question):
        if self.approve and not self.approve(question):
            self.snooze(item)
            return
        day = self.k.now // 1440 + 1
        self.po_no += 1
        number = f"PO-{self.po_no:04}"
        self.k.emit("po", row={"id": number, "day": day, "item": item, "qty": qty,
                               "value": value / 100, "approver": approver})
        self.k.after(lead * 1440, self.deliver, number, item, qty)

    def urgent(self, item):
        """One-click order: arrives in 4 hours and costs 25% extra."""
        if item in self.rushing:
            raise ValueError("an urgent order is already on the way")
        self.rushing.add(item)
        qty = 140000 if item == "oxygen" else 15 if self.cost(item) >= paise(5000) else 200
        value = qty * self.cost(item)
        self.po_no += 1
        number = f"PO-{self.po_no:04}"
        self.k.emit("po", row={"id": number, "day": self.k.now // 1440 + 1, "item": item,
                               "qty": qty, "value": value / 100, "approver": "Urgent"})
        self.pay(f"urgent fee {number}", value // 4, "Overheads", "Procurement")
        self.k.after(240, self.deliver, number, item, qty, True)
        return qty

    def deliver(self, number, item, qty, urgent=False):
        day = self.k.now // 1440 + 1
        sizes = [7000] * (qty // 7000) if item == "oxygen" else [qty]
        expiry = 99999 if item == "oxygen" else day + 365
        self.k.emit("receive", batches=[[f"{number}-{i}", {"item": item, "qty": q, "expiry": expiry}]
                                        for i, q in enumerate(sizes)])
        value = qty * self.cost(item)
        self.move(f"{number} received", "Inventory", "AP", value)
        (self.rushing if urgent else self.ordering).discard(item)
        self.k.after(self.m["vendor_terms_days"] * 1440, self.pay,
                     f"{number} vendor paid", value, "AP", "Procurement")

    # ---- patients and payers ----
    def rate(self, delta):
        self.reputation = min(100.0, max(0.0, self.reputation + delta))

    def on_registered(self, event):
        payers = self.m["payers"]
        self.payer[event["data"]["encounter"]["id"]] = self.rng.choices(
            list(payers), list(payers.values()))[0]

    def on_stay(self, event):
        who = event["data"]["encounter"]
        kind = self.k.state["beds"][event["data"]["bed"]]["type"]
        if kind != "ER" and self.payer[who] == "self" and who not in self.deposit:
            self.deposit[who] = paise(self.m["deposit"][kind])
            self.collect(f"deposit {who}", self.deposit[who], "Deposits")

    def on_charge(self, event):
        data = event["data"]
        who, category, _, _, rate, amount = data["line"]
        amount = paise(amount)
        tax, rule = 0, self.m["room_tax"]
        if category == "room" and rate > rule["above_per_cycle"]:
            tax = amount * rule["percent"] // 100
        self.move(f"{category} {who}", "Unbilled", "Revenue", amount)
        self.move(f"room tax {who}", "Unbilled", "TaxPayable", tax)
        self.bill[who] = self.bill.get(who, 0) + amount + tax
        if "doctor" in data:
            self.earn(data["doctor"], data["role"], amount)
            if data["role"] == "surgeon":
                self.surgeries += 1
                self.earn(f"DR{41 + self.surgeries % 2}", "anaesthetist", amount)

    def earn(self, doctor, role, fee):
        night = not 480 <= self.k.now % 1440 < 1200
        share = self.m["share"][role] * (1 + (self.m["night_bonus"] if night else 0))
        self.addon[doctor] = self.addon.get(doctor, 0) + round(fee * share)

    def on_discharge(self, event):
        who = event["data"]["encounter"]
        total = self.bill.pop(who, 0)
        self.move(f"invoice {who}", "AR", "Unbilled", total)
        deposit = self.deposit.pop(who, 0)
        used = min(deposit, total)
        self.move(f"deposit used {who}", "Deposits", "AR", used)
        refund = deposit - used
        if refund:
            boss = refund > paise(self.m["refund_boss_above"])
            self.refund(who, refund, boss)
        due, payer = total - used, self.payer[who]
        self.rate(0.02)
        if not due:
            return
        if payer == "self":
            if self.rng.random() < 0.05:
                discount = due // 10
                self.move(f"discount {who}", "Discounts", "AR", discount)
                due -= discount
            self.collect_from_patient(who, due)
            return
        if payer == "corporate":
            discount = due // 20
            self.move(f"panel discount {who}", "Discounts", "AR", discount)
            due -= discount
        self.move(f"claim {who}", "ClaimsAR", "AR", due)
        if self.org:
            self.ask_claim(who, payer, due)
        else:
            self.file_claim(who, payer, due)

    def file_claim(self, who, payer, due):
        days = self.rng.randint(5, 20) if payer == "insurance" else self.rng.randint(10, 15)
        self.k.after(days * 1440, self.settle, who, payer, due)

    def refund(self, who, amount, large):
        pay = lambda: self.pay(f"refund {who}", amount, "Deposits", "Operating")
        if large and self.org:
            self.org.assign("Finance:head", f"refund Rs {amount / 100:,.0f} to {who}", pay, priority=0,
                            reject=lambda: self.k.after(1440, self.refund, who, amount, large))
        else:
            pay()

    def ask_claim(self, who, payer, due):
        self.org.assign("Finance/Billing and Claims", f"file claim {who}, Rs {due / 100:,.0f}",
                        lambda: self.file_claim(who, payer, due), priority=1, minutes=20,
                        reject=lambda: self.k.after(1440, self.ask_claim, who, payer, due))

    def settle(self, who, payer, amount):
        roll = self.rng.random() if payer == "insurance" else 0
        if roll < 0.7:
            outcome, paid = "approved", amount
        elif roll < 0.9:
            outcome, paid = "partial", round(amount * self.rng.uniform(0.6, 0.9))
        else:
            outcome, paid = "rejected", 0
        self.collect(f"claim paid {who}", paid, "ClaimsAR")
        self.k.emit("claim", row={"encounter": who, "payer": payer, "amount": amount / 100,
                                  "outcome": outcome, "paid": paid / 100})
        if amount - paid:
            self.move(f"claim shortfall {who}", "AR", "ClaimsAR", amount - paid)
            self.collect_from_patient(who, amount - paid)

    def collect_from_patient(self, who, amount):
        if self.rng.random() < 0.9:
            self.collect(f"payment {who}", amount, "AR")
        elif self.rng.random() < 0.8:
            self.k.after(self.rng.randint(3, 14) * 1440, self.collect, f"late payment {who}", amount, "AR")
        else:
            self.k.after(15 * 1440, self.move, f"write-off {who}", "BadDebt", "AR", amount)

    # ---- payroll and daily close ----
    def payslips(self, day):
        part = (day - self.last_paid_day) / 30
        rows = [(d["id"], paise(self.m["salary"][d["grade"]] * part), self.addon.get(d["id"], 0))
                for d in self.cfg["doctors"]]
        rows += [(name, paise(count * pay * part), 0) for name, (count, pay) in self.m["staff"].items()]
        return rows

    def payroll(self, day):
        rows = self.payslips(day)
        total = sum(fixed + extra for _, fixed, extra in rows)
        if self.approve and not self.approve(f"Day {day}: release payroll of Rs {total / 100:,.0f}?"):
            self.rate(-5)
            return False
        self.move(f"payroll day {day}: HR certified, Finance approved", "Salaries", "SalaryPayable", total)
        self.pay(f"payroll day {day} released by Boss", total, "SalaryPayable", "Payroll")
        for payee, fixed, extra in rows:
            self.k.emit("payslip", row={"day": day, "payee": payee, "fixed": fixed / 100,
                                        "addon": extra / 100, "total": (fixed + extra) / 100})
        self.addon, self.last_paid_day = {}, day
        return True

    def payroll_check(self, day):
        self.payroll_due = self.payroll_due or day % 30 == self.payday % 30
        if not self.payroll_due or self.payroll_open:
            return
        if not self.org:
            return self.release(day)
        self.payroll_open = True
        release = lambda: self.org.assign("Boss", "release payroll", self.release, priority=0,
                                          minutes=10, reject=self.hold)
        approve = lambda: self.org.assign("Finance/Payroll Payout:sub", "approve payroll", release,
                                          priority=0, minutes=30, reject=self.hold)
        self.org.assign("HR/Compensation", "compute payroll", approve, priority=0, minutes=60,
                        reject=self.hold)

    def hold(self):
        self.payroll_open = False  # asked again tomorrow
        self.rate(-5)

    def release(self, day=None):
        self.payroll_open = False
        if self.payroll(day or self.k.now // 1440 + 1):
            self.payroll_due = False

    def close_day(self, day):
        if self.ai:
            self.ai.close_day()
        self.declined = {item: until for item, until in self.declined.items() if until > day + 1}
        for batch, info in list(self.k.state["stock"].items()):
            if info["qty"] and info["expiry"] <= day:
                self.k.emit("stock", picks=[[batch, info["qty"]]], expired=True)
        self.pay(f"overheads day {day}", paise(self.m["overheads_per_month"] / 30), "Overheads", "Operating")
        if not self.org:
            self.payroll_check(day)
        if day % 30 == 0:
            self.pay(f"tax remitted day {day}", -self.balance("TaxPayable"), "TaxPayable", "Operating")
        repay = min(max(self.k.state["pools"]["Capex"], 0), -self.balance("Loan"))
        self.pay("credit line repaid", repay, "Loan", "Capex")
        self.negative_days = self.negative_days + 1 if self.balance("Cash") < 0 else 0
        if self.negative_days >= 7 and not self.bankrupt_day:
            self.bankrupt_day = day

    def finish(self, day):
        """Books salaries earned but not yet released, so profit is complete."""
        owed = sum(fixed + extra for _, fixed, extra in self.payslips(day))
        self.move("salaries accrued, not released", "Salaries", "SalaryPayable", owed)
