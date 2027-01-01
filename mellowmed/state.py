"""State changes. Every change goes through apply(), so the event log can be replayed."""
import heapq

BED_MOVES = {
    "Vacant": {"Reserved", "Maintenance"},
    "Reserved": {"Occupied", "Isolated", "Vacant"},
    "Occupied": {"Cleaning"},
    "Isolated": {"Cleaning"},
    "Cleaning": {"Vacant", "Maintenance"},
    "Maintenance": {"Vacant"},
}


def apply(state, event):
    kind, data, t = event["type"], event["data"], event["t"]
    if kind == "registered":
        state["patients"][data["patient"]["mrn"]] = dict(data["patient"])
        state["encounters"][data["encounter"]["id"]] = dict(data["encounter"])
    elif kind == "bed":
        bed = state["beds"][data["bed"]]
        if data["to"] not in BED_MOVES[bed["state"]]:
            raise ValueError(f"{data['bed']}: {bed['state']} -> {data['to']} not allowed")
        bed["state"] = data["to"]
    elif kind == "stay_start":
        state["stays"][data["stay"]] = {"encounter": data["encounter"], "bed": data["bed"],
                                        "start": t, "end": None}
        state["beds"][data["bed"]]["stay"] = data["stay"]
    elif kind == "stay_end":
        stay = state["stays"][data["stay"]]
        stay["end"] = t
        state["beds"][stay["bed"]].update(stay=None, previous_stay=data["stay"])
    elif kind == "stock":
        for batch, qty in data["picks"]:
            state["stock"][batch]["qty"] -= qty
    elif kind == "charge":
        state["charges"].append(list(data["line"]))
    elif kind == "oxygen":
        state["o2_litres"] += data["litres"]
    elif kind == "journal":
        if sum(amount for _, amount in data["lines"]) != 0:
            raise ValueError(f"unbalanced entry: {data['memo']}")
        for account, amount in data["lines"]:  # paise; debit +, credit -
            state["accounts"][account] = state["accounts"].get(account, 0) + amount
        for pool, amount in data["pools"].items():
            state["pools"][pool] = state["pools"].get(pool, 0) + amount
    elif kind == "receive":
        for batch, info in data["batches"]:
            state["stock"][batch] = dict(info)
    elif kind in ("po", "claim", "payslip"):
        state[kind + "s"].append(dict(data["row"]))
    elif kind == "discharged":
        state["encounters"][data["encounter"]]["discharged"] = t


def free_bed(state, bed_type):
    free = [i for i, b in state["beds"].items()
            if b["type"] == bed_type and b["state"] == "Vacant"]
    if not free:
        raise RuntimeError(f"no vacant {bed_type} bed")
    return min(free)


def available(state, item, day):
    return sum(b["qty"] for b in state["stock"].values()
               if b["item"] == item and b["expiry"] > day)


def fefo(state, item, qty, day):
    """First-expiry-first-out: a min-heap of usable batches keyed by expiry day."""
    heap = [(b["expiry"], i) for i, b in state["stock"].items()
            if b["item"] == item and b["qty"] > 0 and b["expiry"] > day]
    heapq.heapify(heap)
    picks = []
    while qty > 0:
        if not heap:
            raise RuntimeError(f"out of stock: {item}")
        _, batch = heapq.heappop(heap)
        take = min(qty, state["stock"][batch]["qty"])
        picks.append([batch, take])
        qty -= take
    return picks
