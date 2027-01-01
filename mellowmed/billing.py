"""Pure billing rules. Rates come from config/economy.yaml."""
from math import ceil


def room_cycles(minutes, eco):
    full, rest = divmod(minutes, eco["cycle_hours"] * 60)
    if rest <= eco["grace_hours"] * 60:
        return full
    return full + (0.5 if rest <= eco["half_hours"] * 60 else 1)


def er_charge(minutes, eco):
    return eco["er"]["base"] + eco["er"]["per_hour"] * ceil(max(0, minutes - 60) / 60)


def ot_charge(minutes, eco):
    return ceil(minutes / 30) * eco["ot"]["per_30min"]


def total(charges):
    return round(sum(line[-1] for line in charges), 2)
