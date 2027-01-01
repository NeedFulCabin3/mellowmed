import json
import tempfile
import unittest
from collections import Counter
from pathlib import Path

from mellowmed.db import load_config, replay, save
from mellowmed.hospital import report, simulate_month
from mellowmed.org import chart

CFG = load_config()
RUN = simulate_month(seed=1, cfg=CFG, agents=True)
TASKS = [e["data"] for e in RUN["events"] if e["type"] == "task"]


class M3Agents(unittest.TestCase):
    def test_hierarchy(self):
        levels = Counter(p[3] for people in chart(CFG).values() for p in people)
        self.assertEqual(levels, {"head": 6, "sub-head": 34, "member": 68})

    def test_154_beds_with_12_hdu(self):
        types = Counter(b["type"] for b in RUN["state"]["beds"].values())
        self.assertEqual((sum(types.values()), types["HDU"], types["General"]), (154, 12, 62))

    def test_every_unit_works(self):
        worked = {t["desk"].split(":")[0] for t in TASKS}
        units = {f"{d}/{u}" for d, us in CFG["org"]["departments"].items() for u in us}
        self.assertFalse(units - worked)

    def test_autopilot_month_runs_the_money(self):
        state = RUN["state"]
        self.assertEqual(sum(state["accounts"].values()), 0)
        self.assertEqual(sum(state["pools"].values()), state["accounts"]["Cash"])
        self.assertTrue(state["payslips"] and state["pos"] and state["claims"])

    def test_orders_are_approved_at_the_right_level(self):
        desks = Counter(t["desk"] for t in TASKS
                        if t["title"].startswith("approve PO") and not t["mistake"])
        levels = Counter(po["approver"] for po in RUN["state"]["pos"])
        self.assertEqual(desks["Finance/PO Approvals:sub"], levels["Sub-head"])
        self.assertEqual(desks["Finance:head"], levels["Head"] + levels["Boss"])
        self.assertEqual(desks["Boss"], 0)

    def test_same_seed_same_month(self):
        self.assertEqual(report(RUN), report(simulate_month(seed=1, cfg=CFG, agents=True)))

    def test_replay(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "m3.db"
            save(path, RUN)
            self.assertEqual(replay(path), json.loads(json.dumps(RUN["state"])))

    def test_boss_can_still_hold_payroll(self):
        result = simulate_month(seed=1, cfg=CFG, agents=True, approve=lambda question: False)
        self.assertEqual((result["state"]["payslips"], result["state"]["pos"]), ([], []))
