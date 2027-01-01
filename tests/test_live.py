import unittest

from mellowmed.session import Session


class LiveClock(unittest.TestCase):
    def test_ten_times_real_time(self):
        s, now = Session(), [0.0]
        s.timer = lambda: now[0]
        s.tick()
        now[0] = 600  # ten real minutes
        s.tick()
        self.assertEqual(s.k.now, 100)
        s.command("boss", "pause")
        now[0] = 1200
        s.tick()
        self.assertEqual(s.k.now, 100)
        self.assertIn("only the boss", s.command("hr", "speed 600"))
