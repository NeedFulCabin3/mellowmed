import unittest

from mellowmed.session import Session


class M5bMapAndOrders(unittest.TestCase):
    def test_map_and_urgent_order(self):
        s = Session()
        s.command("boss", "run 2")
        rooms = s.map("boss")
        self.assertEqual(sum(len(r["beds"]) for r in rooms), 154)
        self.assertFalse([b for r in s.map("finance") for b in r["beds"] if b[2]])
        self.assertIn("cannot order", s.command("stores", "order paracetamol"))
        self.assertIn("Urgent order", s.command("stores", "order oxygen"))
        self.assertIn("already", s.command("boss", "order oxygen"))
        s.command("boss", "dial 3")
        s.command("boss", "run 1")
        self.assertNotIn("oxygen", s.money.rushing)
        self.assertEqual(sum(s.k.state["accounts"].values()), 0)
