"""Writes config/hospital_layout.json: rooms, bed IDs and the corridor graph."""
import json
from pathlib import Path

# type, beds, beds per room, floor, id prefix
PLAN = [("ER", 10, 10, 0, "ER"), ("ICU", 15, 15, 1, "ICU"), ("HDU", 12, 8, 1, "HDU"),
        ("General", 62, 8, 2, "GEN"), ("Executive", 30, 1, 3, "EXE"),
        ("VIP", 20, 1, 4, "VIP"), ("VVIP", 5, 1, 4, "VVIP")]
SERVICES = [("Reception", 0), ("OPD", 0), ("Pharmacy", 0), ("Doctors chambers", 1),
            ("OT-1", 1), ("OT-2", 1), ("Central Store", 0)]

rooms, slots = [], [0] * 5
edges = [[f"F{i}", f"F{i + 1}", 8] for i in range(4)]  # lift

def add(room_id, kind, floor, beds):
    n = slots[floor]
    slots[floor] += 1
    rooms.append({"id": room_id, "label": room_id, "type": kind, "floor": floor,
                  "pos": [(n // 2) * 6, 4 if n % 2 else -4], "beds": beds})
    edges.append([room_id, f"F{floor}", (n // 2) * 6 + 4])

for name, floor in SERVICES:
    add(name, "service", floor, [])
for kind, count, per, floor, prefix in PLAN:
    for r, start in enumerate(range(0, count, per), 1):
        add(f"{prefix}-R{r:02}", kind, floor,
            [f"{prefix}-{i + 1:03}" for i in range(start, min(start + per, count))])

out = Path(__file__).resolve().parents[1] / "config" / "hospital_layout.json"
out.write_text(json.dumps({"version": 1, "rooms": rooms, "edges": edges}, indent=1))
