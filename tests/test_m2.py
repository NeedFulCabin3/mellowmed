import json
import tempfile
import unittest
from pathlib import Path

from mellowmed.db import load_config, replay, save
from mellowmed.hospital import report, simulate_month

CFG = load_config()
RUN = simulate_month(seed=1, cfg=CFG)


class M2Money(unittest.TestCase):
    def test_books_balance(self):
        state = RUN["state"]
        self.assertEqual(sum(state["accounts"].values()), 0)
        self.assertEqual(sum(state["pools"].values()), state["accounts"]["Cash"])

    def test_inventory_account_matches_shelves(self):
        value = sum(b["qty"] * RUN["finance"].cost(b["item"]) for b in RUN["state"]["stock"].values())
        self.assertEqual(value, RUN["state"]["accounts"]["Inventory"])

    def test_same_seed_same_month(self):
        self.assertEqual(report(RUN), report(simulate_month(seed=1, cfg=CFG)))

    def test_replay_rebuilds_the_books(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "month.db"
            save(path, RUN)
            self.assertEqual(replay(path), json.loads(json.dumps(RUN["state"])))

    def test_payroll_and_purchasing_happen(self):
        self.assertEqual(len(RUN["state"]["payslips"]), 44)  # 42 doctors + 2 staff groups
        self.assertEqual(RUN["state"]["accounts"]["SalaryPayable"], 0)
        self.assertTrue(RUN["state"]["pos"])

    def test_open_bills_and_deposits_match_the_ledger(self):
        finance, state = RUN["finance"], RUN["state"]
        self.assertEqual(state["accounts"]["Unbilled"], sum(finance.bill.values()))
        self.assertEqual(-state["accounts"]["Deposits"], sum(finance.deposit.values()))
        self.assertFalse([e for e in finance.bill if state["encounters"][e]["discharged"] is not None])

    def test_you_can_hold_payroll_and_orders(self):
        result = simulate_month(seed=1, cfg=CFG, approve=lambda question: False)
        self.assertEqual(result["state"]["payslips"], [])
        self.assertEqual(result["state"]["pos"], [])
        self.assertLess(result["state"]["accounts"]["SalaryPayable"], 0)
        self.assertEqual(sum(result["state"]["accounts"].values()), 0)

    def test_no_money_leads_to_bankruptcy(self):
        cfg = load_config()
        cfg["money"].update(opening_cash=0, credit_limit=0)
        result = simulate_month(seed=2, per_day=1, payday=1, cfg=cfg)
        self.assertIsNotNone(result["finance"].bankrupt_day)
