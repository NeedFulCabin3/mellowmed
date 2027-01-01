"""Learns daily demand per item. For each item it keeps three smoothing models and
uses whichever has made the smallest recent error."""
import random
from collections import Counter
from math import log, sqrt
from statistics import mean, pstdev

ALPHAS = (0.1, 0.3, 0.5)
WARMUP_DAYS = 7  # before this, the fixed rule decides


class Forecaster:
    def __init__(self):
        self.days, self.today, self.models = 0, {}, {}

    def observe(self, item, qty):
        self.today[item] = self.today.get(item, 0) + qty

    def close_day(self):
        self.days += 1
        for item in {*self.models, *self.today}:
            actual = self.today.get(item, 0)
            if item not in self.models:  # an item first seen late had zero use until now
                start = actual / self.days
                self.models[item] = [[start, 0.0] for _ in ALPHAS]
                continue
            for alpha, model in zip(ALPHAS, self.models[item]):
                error = actual - model[0]
                model[1] = 0.8 * model[1] + 0.2 * error * error
                model[0] += alpha * error
        self.today = {}

    def reorder_point(self, item, lead_days, floor):
        """Expected use over the lead time, plus a buffer sized by how wrong it has been."""
        if self.days < WARMUP_DAYS or item not in self.models:
            return None
        average, squared = min(self.models[item], key=lambda m: m[1])
        return average, average * lead_days + 2.33 * sqrt(squared * lead_days) + floor


# (mean, spread) of heart rate, oxygen saturation, systolic pressure, temperature by urgency
VITALS = {1: ((125, 12), (87, 3), (88, 10), (38.6, .7)), 2: ((110, 10), (92, 2), (100, 10), (38.2, .6)),
          3: ((96, 9), (95, 1.5), (115, 9), (37.9, .6)), 4: ((85, 8), (97, 1), (122, 8), (37.2, .4)),
          5: ((76, 7), (98, .8), (120, 7), (36.9, .3))}


def vitals(level, rng):
    return [rng.gauss(mean, spread) for mean, spread in VITALS[level]]


class Triage:
    """Gaussian naive Bayes, trained on synthetic patients."""
    def __init__(self, samples=400):
        rng = random.Random(7)
        self.stats = {}
        for level in VITALS:
            columns = zip(*(vitals(level, rng) for _ in range(samples)))
            self.stats[level] = [(mean(c), pstdev(c)) for c in columns]

    def predict(self, values):
        def score(level):
            return sum(-log(s) - (v - m) ** 2 / (2 * s * s) for v, (m, s) in zip(values, self.stats[level]))
        return max(self.stats, key=score)


class Brain:
    def __init__(self, seed):
        self.rng = random.Random(seed + 2000)
        self.triage = Triage()
        self.load = Counter()  # current patients per doctor
        self.stay_hours = {}   # case -> (discharges seen, average hours)
        self.expected = {}     # stay id -> predicted leaving time in minutes

    def assign(self, doctors):
        doctor = min(doctors, key=lambda d: (self.load[d["id"]], d["id"]))
        self.load[doctor["id"]] += 1
        return doctor

    def predict_hours(self, case, default):
        return self.stay_hours.get(case, (0, default))[1]

    def learn_hours(self, case, hours):
        n, average = self.stay_hours.get(case, (0, 0))
        self.stay_hours[case] = (n + 1, average + (hours - average) / (n + 1))
