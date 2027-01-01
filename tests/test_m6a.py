import unittest

from mellowmed.ai import Forecaster
from mellowmed.hospital import report, simulate_month


class M6aForecasting(unittest.TestCase):
    def test_learns_demand(self):
        f = Forecaster()
        for day in range(30):
            f.observe("x", 50)
            f.close_day()
        mean, point = f.reorder_point("x", 3, 0)
        self.assertAlmostEqual(mean, 50)
        self.assertAlmostEqual(point, 150)  # no error seen, so no buffer

    def test_hospital_uses_it(self):
        run = simulate_month(seed=1, agents=True, ai=True)
        self.assertTrue([e for e in run["events"] if e["type"] == "ai"])
        self.assertEqual(sum(run["state"]["accounts"].values()), 0)
        self.assertIn("forecaster", report(run))
