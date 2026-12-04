"""Plant services: instruments, electrical, cable trays, HVAC and underground (foundations, drains, fire water, duct bank, earthing).

`generate(prj, routes, std)` runs after the steel is final and stores everything in `prj.services` (a plain dict, saved with the model); `check` gives the QC items.
All of it is RULE-BASED at hand-calculation level with placeholder inputs - see the module docstrings for the rules and what is not modelled."""
from __future__ import annotations
from .common import Space


def generate(prj, routes, std) -> dict:
    from . import building, instruments, electrical, trays, hvac, underground
    prj.services = {}
    if not prj.services_auto or not prj.equipment:
        return prj.services
    space = Space(prj, routes)
    svc = {}
    svc["building"] = building.place(prj, space, std)
    if svc["building"]:
        b = svc["building"]
        space.add("SUB-01", (tuple(b["lo"]), tuple(b["hi"])))
    svc["instruments"] = instruments.generate(prj, routes, std, space)
    svc["junction_boxes"] = instruments.junction_boxes(prj, space, svc["instruments"], svc["building"])
    svc["electrical"] = electrical.generate(prj, routes, std, space, svc["building"], svc["instruments"], svc["junction_boxes"])
    svc["trays"] = trays.plan(prj, routes, std, space, svc["building"], svc["electrical"].get("cables", []))
    svc["underground"] = underground.generate(prj, routes, std, space, svc)       # duct bank for the cables no tray reaches (sets their route / length)
    for c in svc["electrical"].get("cables", []):
        c.setdefault("length_m", 50.0)
    electrical.size_cables(svc["electrical"])
    prj.services = svc
    trays.finish(prj, svc)
    svc["hvac"] = hvac.generate(prj, std, space, svc["building"], svc["electrical"])
    return svc


def check(prj, routes, std) -> list:
    from . import instruments, electrical, trays, hvac, underground
    svc = prj.services or {}
    if not svc:
        return []
    items = []
    for mod in (instruments, electrical, trays, hvac, underground):
        items += mod.check(prj, routes, std, svc)
    return items
