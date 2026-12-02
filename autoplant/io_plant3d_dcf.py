"""Read the 3D piping model database of a Plant 3D project (``Piping.dcf``, a SQLite file) as data.

Gives the as-built reference to compare the generator against: every equipment item with its position, the
piping networks (components joined through the connector table, never through equipment) with their end
equipment, pipe length, fittings, sizes and spec, and each equipment's nozzles.  Plant 3D stores lengths and
positions in inches; everything returned is in mm.
"""
from __future__ import annotations
import collections, sqlite3

IN = 25.4
PIPING = {"Pipe", "Elbow", "Tee", "Valve", "Flange", "Reducer", "Olet", "Cap", "Plug", "Gasket", "InlineInstrument", "Nipple", "SpectacleBlind",
          "BlindFlange", "OrificePlate", "Swage", "P3dConnector", "Support"}
EQUIP = {"Tank", "Pump", "Vessel", "HeatExchanger", "Columns", "MiscEquipment"}
FITTING = ("Elbow", "Tee", "Valve", "Flange", "Reducer", "Olet", "Cap", "Plug", "InlineInstrument", "SpectacleBlind", "BlindFlange", "OrificePlate", "Swage")


def read_dcf(path: str) -> dict:
    c = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    q = lambda s: c.execute(s).fetchall()
    try:
        cls = dict(q("select PnPID,PnPClassName from PnPBase"))
        ei = {r[0]: r[1:] for r in q('select PnPID,"Position X","Position Y","Position Z",NominalDiameter,PartSizeLongDesc,Spec,PressureClass,PartFamilyLongDesc from EngineeringItems')}
    except sqlite3.Error as e:
        raise ValueError(f"not a Plant 3D project database ({e})")
    pos = lambda i: tuple(round(v * IN, 1) for v in ei[i][:3]) if i in ei and None not in ei[i][:3] else None
    eq_rows = {r[0]: r[1:] for r in q("select PnPID,Tag,Type from Equipment")}
    owner = {}
    for o, n in q("select Owner,Owned from AssetOwnership"):
        if cls.get(n) == "Nozzle":
            owner[n] = o
    equipment = {}
    for i, k in cls.items():
        if k in EQUIP:
            tag = eq_rows.get(i, (None, None))[0] or f"{k}-{i}"
            equipment[i] = {"id": i, "tag": tag, "class": k, "kind": (ei.get(i) or [None] * 9)[4] or "", "position": pos(i), "nozzles": []}
    for n, o in owner.items():
        if o in equipment and pos(n):
            nz = q(f"select Number,Length from Nozzle where PnPID={n}")[0]
            equipment[o]["nozzles"].append({"id": n, "number": nz[0], "position": pos(n), "nps": ei[n][3], "rating": ei[n][6]})
    adj = collections.defaultdict(set)
    for _, _, _, a, b, _, _ in q("select * from P3dPartConnection"):
        adj[a].add(b)
        adj[b].add(a)
    seen, networks = set(), []
    for s in adj:
        if s in seen or cls.get(s) not in PIPING:
            continue
        stack, comp, ends, touch = [s], [], set(), []
        seen.add(s)
        while stack:
            x = stack.pop()
            comp.append(x)
            for y in adj[x]:
                if cls.get(y) in EQUIP:
                    ends.add(y)
                    for w in adj[x]:
                        if w != y and cls.get(w) in PIPING and cls.get(w) != "P3dConnector" and pos(w):
                            touch.append((y, pos(w)))
                elif y not in seen and cls.get(y) in PIPING:
                    seen.add(y)
                    stack.append(y)
        plen = {i: q(f"select Length from Pipe where PnPID={i}")[0][0] or 0.0 for i in comp if cls[i] == "Pipe"}
        cnt = collections.Counter(cls[i] for i in comp if cls[i] in FITTING)
        pts = [pos(i) for i in comp if cls[i] == "Pipe" and pos(i)]
        networks.append({"components": len(comp), "ends": sorted(equipment[e]["tag"] for e in ends if e in equipment), "pipe_length_mm": round(sum(plen.values()) * IN, 1),
                         "pipes": len(plen), "touch": [(equipment[e]["tag"], p) for e, p in touch if e in equipment], "fittings": dict(cnt), "nps": sorted({ei[i][3] for i in comp if i in ei and ei[i][3]}),
                         "specs": sorted({ei[i][5] for i in comp if i in ei and ei[i][5]}), "bbox": [min(p[k] for p in pts) for k in range(3)] + [max(p[k] for p in pts) for k in range(3)] if pts else None})
    networks.sort(key=lambda n: -n["components"])
    return {"equipment": sorted(equipment.values(), key=lambda e: e["tag"]), "networks": networks}
