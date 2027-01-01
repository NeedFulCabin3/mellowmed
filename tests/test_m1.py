import json
import tempfile
import unittest
from pathlib import Path

from mellowmed import billing
from mellowmed.db import load_config, replay, save
from mellowmed.sim import render, simulate

CFG = load_config()


def oxygen_left(state):
    return sum(b["qty"] for b in state["stock"].values() if b["item"] == "oxygen")


class M1Acceptance(unittest.TestCase):
    def test_1_timeline_and_invoice(self):
        out = render(simulate("stroke", 42))
        self.assertIn("TIMELINE", out)
        self.assertIn("TOTAL", out)

    def test_2_same_seed_same_output(self):
        self.assertEqual(render(simulate("stroke", 42)), render(simulate("stroke", 42)))

    def test_3_twelve_hour_cycles(self):
        for minutes, cycles in [(1230, 2), (780, 1), (781, 1.5), (1080, 1.5), (1081, 2)]:
            self.assertEqual(billing.room_cycles(minutes, CFG["economy"]), cycles, minutes)

    def test_4_transfer_splits_bill(self):
        result = simulate("pneumonia", 7, transfer=(8, "ICU"))
        first, second = result["state"]["stays"].values()
        self.assertEqual(first["end"] - first["start"], 480)
        self.assertEqual(second["start"], first["end"])
        self.assertEqual([c[4] for c in result["state"]["charges"] if c[1] == "room"], [750, 6000])

    def test_5_cleaning_then_vacant_with_history(self):
        result = simulate("stroke", 42)
        stay_id, stay = list(result["state"]["stays"].items())[-1]
        moves = [e["data"]["to"] for e in result["events"]
                 if e["type"] == "bed" and e["data"]["bed"] == stay["bed"]]
        self.assertEqual(moves, ["Reserved", "Occupied", "Cleaning", "Vacant"])
        self.assertEqual(result["state"]["beds"][stay["bed"]]["previous_stay"], stay_id)

    def test_6_replay_matches_live_run(self):
        result = simulate("fracture_rta", 3)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "run.db"
            save(path, result)
            self.assertEqual(replay(path), json.loads(json.dumps(result["state"])))

    def test_7_oxygen_is_flow_times_minutes(self):
        result = simulate("stroke", 42)
        data = next(e["data"] for e in result["events"] if e["type"] == "oxygen")
        self.assertEqual(data["litres"], data["flow"] * data["minutes"])
        self.assertEqual(oxygen_left(result["initial"]) - oxygen_left(result["state"]), data["litres"])

    def test_all_45_cases_finish_and_free_their_beds(self):
        self.assertEqual(len(CFG["cases"]), 45)
        for key in CFG["cases"]:
            for seed in range(20):
                with self.subTest(case=key, seed=seed):
                    result = simulate(key, seed, cfg=CFG)
                    self.assertGreater(result["total"], 0)
                    self.assertEqual({b["state"] for b in result["state"]["beds"].values()}, {"Vacant"})


if __name__ == "__main__":
    unittest.main()
