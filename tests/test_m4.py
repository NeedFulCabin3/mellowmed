import tempfile
import unittest
from pathlib import Path

from mellowmed.auth import ROLES, Auth
from mellowmed.db import load_config
from mellowmed.session import Session

CFG = load_config()


def run_to(session, day):
    """Keeps running past alerts and approvals, the way a player would."""
    for _ in range(100):
        if session.day() >= day:
            return
        session.command("boss", f"run {day - session.day()}")


class M4Control(unittest.TestCase):
    def balanced(self, s):
        self.assertEqual(sum(s.k.state["accounts"].values()), 0)
        self.assertEqual(sum(s.k.state["pools"].values()), s.k.state["accounts"]["Cash"])

    def test_password_opens_one_role_and_locks(self):
        with tempfile.TemporaryDirectory() as folder:
            now = [1000.0]
            auth = Auth(Path(folder) / "u.json", clock=lambda: now[0])
            auth.set_passwords({role: f"{role}-secret" for role in ROLES})
            self.assertEqual(auth.login("hr-secret"), "hr")
            self.assertNotIn("hr-secret", auth.path.read_text())
            for _ in range(3):
                self.assertIsNone(auth.login("nope"))
            with self.assertRaises(PermissionError):
                auth.login("hr-secret")
            now[0] += 61
            self.assertEqual(auth.login("boss-secret"), "boss")
            with self.assertRaises(ValueError):
                auth.set_passwords(dict.fromkeys(ROLES, "same-secret"))

    def test_access_rules(self):
        s = Session(cfg=CFG)
        s.command("boss", "run 2")
        for role, command in [("hr", "beds"), ("stores", "salaries"), ("finance", "history MM-1"),
                              ("hr", "view finance"), ("operations", "stock")]:
            self.assertIn("Access denied", s.command(role, command))
        self.assertIn("cannot control", s.command("hr", "take finance"))
        self.assertIn("PROFIT", s.command("finance", "status"))
        mrn = next(iter(s.k.state["patients"]))
        self.assertIn("via", s.command("clinical", f"history {mrn}"))

    def test_take_over_one_department_then_hand_back(self):
        s = Session(cfg=CFG)
        s.command("boss", "take finance")
        s.command("boss", "freeze off")
        s.command("boss", "run 3")
        desks = {d[0] for d in s.org.inbox.values()}
        self.assertTrue(desks)
        self.assertTrue(all(d.startswith("Finance") or d == "Boss" for d in desks))
        self.assertEqual(s.command("hr", "inbox"), "Nothing is waiting for you.")
        s.command("boss", "resume finance")
        self.assertFalse([d for d in s.org.inbox.values() if d[0].startswith("Finance")])
        s.command("boss", "run 3")
        self.balanced(s)

    def test_take_all_freezes_at_each_decision(self):
        s = Session(cfg=CFG)
        s.command("boss", "take all")
        s.command("boss", "run 5")
        self.assertEqual((len(s.org.inbox), s.day()), (1, 1))
        for _ in range(60):
            s.command("boss", "reject all" if s.k.now % 7 == 0 else "approve all")
            s.command("boss", "run 1")
        self.balanced(s)
        s.command("boss", "resume all")
        s.command("boss", "dial 3")
        s.command("boss", "run 30")
        self.balanced(s)
        self.assertTrue(s.k.state["payslips"])

    def test_boss_releases_payroll_in_supervised_mode(self):
        s = Session(cfg=CFG)
        s.command("boss", "freeze off")
        run_to(s, 31)
        ticket = next(n for n, d in s.org.inbox.items() if d[1] == "release payroll")
        self.assertFalse(s.k.state["payslips"])
        s.command("boss", f"approve {ticket}")
        self.assertTrue(s.k.state["payslips"])
        self.balanced(s)

    def test_rejected_reorder_is_not_asked_again_at_once(self):
        s = Session(cfg=CFG)
        s.command("boss", "take stores")
        s.command("boss", "run 30")
        number, decision = next(iter(s.org.inbox.items()))
        self.assertIn("requisition", decision[1])
        item = decision[1].split()[-1]
        s.command("boss", f"reject {number}")
        s.money.reorder(item)
        self.assertFalse([d for d in s.org.inbox.values() if d[1].endswith(f" {item}")])

    def test_full_autopilot_needs_nothing(self):
        s = Session(cfg=CFG)
        s.command("boss", "dial 3")
        run_to(s, 32)
        self.assertEqual((s.org.inbox, s.day() >= 32), ({}, True))
        self.assertTrue(s.k.state["payslips"])
