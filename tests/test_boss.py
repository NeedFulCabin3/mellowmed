import unittest

from mellowmed.session import Session


class BossDesk(unittest.TestCase):
    def test_boss_calls_move_money_and_score(self):
        s = Session()
        s.command("boss", "dial 3")
        self.assertEqual(len(s.board.open), 3)
        self.assertIn("only the boss", s.command("finance", "decide 1 yes"))
        for n in list(s.board.open):
            s.command("boss", f"decide {n} yes")
        s.command("boss", "run 2")
        self.assertEqual(s.board.total, 3)
        self.assertEqual(sum(s.k.state["accounts"].values()), 0)
        self.assertIn("risk", s.score("boss"))
        self.assertIsNone(s.score("hr"))
