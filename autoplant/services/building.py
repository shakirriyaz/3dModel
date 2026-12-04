"""Substation / control building: placed outside the process area at a safe distance, with its rooms and doors.  Rule-based, nominal geometry."""
from __future__ import annotations
import math
from .common import Space, box, plant_extent

BLD_L, BLD_W, BLD_H = 14000.0, 8000.0, 4500.0
SAFE_DIST = 15000.0              # non-hazardous-area building to the nearest process equipment (placeholder; replace with the project's hazardous-area drawing)
YARD = 4000.0                    # clear yard around the building (AHU pad, access)


def place(prj, space: Space, std) -> dict:
    lo, hi = plant_extent(prj)
    cy0 = prj.rack.y_center if prj.rack.active else (lo[1] + hi[1]) / 2
    cands = []
    for side, x_edge in (("west", lo[0]), ("east", hi[0])):
        for dy in (0.0, 3000.0, -3000.0, 6000.0, -6000.0, 9000.0, -9000.0):
            for extra in (0.0, 4000.0, 8000.0):
                cx = (x_edge - SAFE_DIST - extra - BLD_L / 2) if side == "west" else (x_edge + SAFE_DIST + extra + BLD_L / 2)
                cands.append((abs(dy) + extra + (0 if side == "west" else 500), side, cx, cy0 + dy))
    for _, side, cx, cy in sorted(cands):
        b = box((cx - BLD_L / 2, cy - BLD_W / 2, 0.0), (cx + BLD_L / 2, cy + BLD_W / 2, BLD_H))
        yard = box((b[0][0] - YARD, b[0][1] - YARD, 0.0), (b[1][0] + YARD, b[1][1] + YARD, BLD_H))
        if space.clear(yard):
            dmin = min(math.dist((cx, cy), e.position) - max(e.size[0], e.size[1]) / 2 for e in prj.equipment)
            door_x = b[1][0] if side == "west" else b[0][0]               # the door faces the plant
            room_split = cx - BLD_L / 2 + BLD_L * 0.6
            return {"id": "SUB-01", "lo": list(b[0]), "hi": list(b[1]), "side": side, "centre": [cx, cy], "height": BLD_H,
                    "rooms": [{"name": "switchgear / MCC room", "lo": [b[0][0], b[0][1], 0.0], "hi": [room_split, b[1][1], BLD_H]},
                              {"name": "control / instrument room", "lo": [room_split, b[0][1], 0.0], "hi": [b[1][0], b[1][1], BLD_H]}],
                    "cable_entry": [door_x, cy, 0.0], "distance_to_process_m": round(dmin / 1000, 1)}
    return {}
