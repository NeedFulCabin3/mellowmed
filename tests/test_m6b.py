import unittest

from mellowmed.hospital import report, simulate_month
from mellowmed.session import Session


class M6bModels(unittest.TestCase):
    def test_triage_assignment_and_stay_models(self):
        run = simulate_month(seed=1, agents=True, ai=True)
        data = [e["data"] for e in run["events"] if e["type"] == "ai"]
        triage = [d["correct"] for d in data if d.get("what") == "triage"]
        self.assertGreater(sum(triage) / len(triage), 0.7)
        self.assertTrue(any(d.get("what") == "assign" for d in data))
        self.assertIn("length-of-stay", report(run))

    def test_clock_passes_day_365(self):
        s = Session()
        s.command("boss", "dial 3")
        while s.day() < 400:
            s.command("boss", f"run {400 - s.day()}")
        before = len(s.k.state["encounters"])
        s.command("boss", "run 2")
        self.assertGreater(len(s.k.state["encounters"]), before)
