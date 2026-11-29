"""Safety spacing between equipment (plot-plan rules).

Equipment categories: pump, vessel (vessels, columns, reactors), exchanger, storage (tanks), compressor, fired (heaters, furnaces), flare, building (control room, substation) -
from the equipment kind, or the `category` field. The minimum clear distance (edge to edge, plan, metres) for each pair comes from the table below; the values are **PLACEHOLDERS
in the order of magnitude of industry spacing tables (IOGP S-715, company standards)** - replace the whole table with yours via `project.spacing_table` ({"a|b": metres}, names
sorted alphabetically) or by editing this file. The check is a QC warning; the layout engine does not (yet) use the table to place equipment."""
from __future__ import annotations
import math
from ..model import Project, QCItem

KIND_CATEGORY = {"pump": "pump", "vessel_vertical": "vessel", "vessel_horizontal": "vessel", "column": "vessel", "exchanger": "exchanger", "tank": "storage", "generic": "vessel"}

DEFAULT_TABLE_M = {
    "pump|pump": 1.5, "pump|vessel": 3.0, "exchanger|pump": 3.0, "exchanger|exchanger": 1.5, "exchanger|vessel": 3.0, "vessel|vessel": 3.0,
    "compressor|pump": 7.5, "compressor|vessel": 7.5, "compressor|exchanger": 7.5, "compressor|compressor": 7.5,
    "fired|pump": 15.0, "fired|vessel": 15.0, "exchanger|fired": 15.0, "compressor|fired": 15.0, "fired|fired": 7.5,
    "pump|storage": 15.0, "storage|vessel": 15.0, "exchanger|storage": 15.0, "storage|storage": 10.0, "compressor|storage": 15.0, "fired|storage": 30.0,
    "building|pump": 15.0, "building|vessel": 15.0, "building|exchanger": 15.0, "building|compressor": 30.0, "building|fired": 30.0, "building|storage": 30.0,
    "flare|pump": 60.0, "flare|vessel": 60.0, "exchanger|flare": 60.0, "compressor|flare": 60.0, "fired|flare": 60.0, "flare|storage": 90.0, "building|flare": 90.0,
}


def category(e) -> str:
    return e.category or KIND_CATEGORY.get(e.kind, "vessel")


def required(prj: Project, a: str, b: str) -> float | None:
    key = "|".join(sorted((a, b)))
    if key in (prj.spacing_table or {}):
        return float(prj.spacing_table[key])
    return DEFAULT_TABLE_M.get(key, DEFAULT_TABLE_M.get("|".join(sorted((b, a)))))


def _gap(a, b) -> float:
    (ax0, ay0, _), (ax1, ay1, _) = a
    (bx0, by0, _), (bx1, by1, _) = b
    dx = max(bx0 - ax1, ax0 - bx1, 0.0)
    dy = max(by0 - ay1, ay0 - by1, 0.0)
    return math.hypot(dx, dy)


def check(prj: Project, std) -> list[QCItem]:
    items = []
    eq = prj.equipment
    for i, a in enumerate(eq):
        for b in eq[i + 1:]:
            ca, cb = category(a), category(b)
            req = required(prj, ca, cb)
            if req is None:
                continue
            gap = _gap(a.box(), b.box()) / 1000.0
            if gap + 1e-9 < req and req > std.equip_spacing / 1000.0 + 1e-9:                   # the plain layout spacing is already checked as `equipment_overlap`
                msg = f"{a.id} ({ca}) and {b.id} ({cb}) are {gap:.1f} m apart, the safety spacing table asks for {req:g} m"
                items.append(QCItem(check="safety_distance", severity="warning", subject=f"{a.id}/{b.id}", message=msg, key=f"safety_distance|{a.id}/{b.id}|{msg}"))
    return items
