"""Discrete-event kernel: clock, min-heap queue, seeded RNG, event bus, event log."""
import heapq
import random
from itertools import count


class Kernel:
    def __init__(self, state, reducer, seed):
        self.state, self.reducer = state, reducer
        self.rng = random.Random(seed)
        self.brain = None  # learned models, if AI is on
        self.org, self.stop = None, False  # department agents; interrupt flag
        self.now, self.log = 0, []  # time is in minutes from Day 1 00:00
        self._queue, self._order, self._subs = [], count(), {}

    def at(self, time, action, *args):
        if time < self.now:
            raise ValueError("cannot schedule in the past")
        # the counter keeps same-time actions in FIFO order (determinism)
        heapq.heappush(self._queue, (time, next(self._order), action, args))

    def after(self, delay, action, *args):
        self.at(self.now + delay, action, *args)

    def on(self, kind, handler):
        self._subs.setdefault(kind, []).append(handler)

    def emit(self, kind, msg=None, **data):
        event = {"seq": len(self.log), "t": self.now, "type": kind, "msg": msg, "data": data}
        self.reducer(self.state, event)
        self.log.append(event)
        for handler in self._subs.get(kind, []):
            handler(event)

    def run(self, until=None):
        self.stop = False
        while self._queue and not self.stop and (until is None or self._queue[0][0] <= until):
            self.now, _, action, args = heapq.heappop(self._queue)
            action(*args)
