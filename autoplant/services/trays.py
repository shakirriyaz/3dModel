"""Cable trays: power and instrument trunks along the pipe rack (outer face of the columns, on outrigger brackets) or at low level when there is no rack, branch trays
to every consumer by the shortest clear path (several heights and branch positions are tried, over the rack included), vertical drops, fill and span checks.

Segregation: power and instrument trunks run on opposite sides of the rack; branch trays of the two kinds keep 300 mm apart.
Sizing: ladder tray widths 150-900 mm, 40 % fill by area, load per metre against the bracket spacing (<= 3.0 m).  A consumer with no clear tray route falls back to the
underground duct bank (underground.py).
Cable classes (LV / MV power, IS signal, non-IS 24 V F&G-SIS, control) share a tray only with a longitudinal divider; covers on every tray; bend radius fitting (300 / 600 / 900 / 1200 mm)
chosen from the largest cable (12 D power, 8 D instrument); fire stops where the trunks enter the building; tray bill of quantities.
Not modelled: expansion joints in long runs, fitting sweep clash check, fire barriers along the rack, multicables that mix IS and non-IS pairs from one junction box."""
from __future__ import annotations
import math
from .common import Space, box, ov
from .. import rack as rackmod

WIDTHS = [150, 300, 450, 600, 900]
FILL_MAX = 0.40
SPAN_MAX = 3000.0
LEVEL_OFFSETS_BELOW = [0.0, 1000.0, 2000.0]
DEPTH = {"trunk": 150.0, "branch": 100.0}
NOMINAL_W = {"power": 600.0, "instrument": 450.0}
SEGREGATION = 300.0
POWER_KINDS = ("power", "lighting feeder", "heat trace feeder")
MIN_BEND_D = {"power": 12.0, "instrument": 8.0}      # minimum bend radius as a multiple of the cable outer diameter
FITTING_R = 300.0                                  # standard tray bend radius (mm)
XSHIFTS = [0, 500, -500, 1000, -1000, 1500, -1500, 2000, -2000, 3000, -3000, 4000, -4000, 6000, -6000, 8000, -8000]
SLACK_M = 6.0                 # at the two ends of every cable
BUILDING_RUN_M = 12.0         # inside the control building from the entry to the cabinet


def _tray_box(a, b, w, depth):
    lo = [min(a[k], b[k]) for k in range(3)]
    hi = [max(a[k], b[k]) for k in range(3)]
    for k in range(3):
        if abs(a[k] - b[k]) < 1e-6:
            if k == 2:
                lo[k] = a[k]
                hi[k] = a[k] + depth
            else:
                lo[k] -= w / 2
                hi[k] += w / 2
    return box(lo, hi)


def _drop_box(p, z0, z1, w=200.0):
    return box((p[0] - w / 2, p[1] - w / 2, min(z0, z1)), (p[0] + w / 2, p[1] + w / 2, max(z0, z1)))


def plan(prj, routes, std, space: Space, building: dict, cables: list) -> dict:
    out = {"trays": [], "supports": [], "cables_routed": 0, "duct_consumers": []}
    if not building or not cables:
        return out
    r = prj.rack
    entry = building["cable_entry"]
    lo = [min(e.box()[0][k] for e in prj.equipment) for k in range(2)]
    hi = [max(e.box()[1][k] for e in prj.equipment) for k in range(2)]
    if r.active:
        tz = rackmod.tier_z(prj)
        ya, yb = r.y_center - r.width / 2, r.y_center + r.width / 2
        z_trunk = tz[-1] - rackmod.BEAM_TOP_BELOW
        y_t = {"power": ya - 700.0, "instrument": yb + 600.0}
        y_alt = {"power": [ya - 700.0, ya - 1200.0, ya - 1700.0, ya - 2400.0], "instrument": [yb + 600.0, yb + 1100.0, yb + 1600.0, yb + 2300.0]}
        x_start, x_end = r.x0, r.x1
        over = tz[-1] + 700.0
        levels = [z_trunk, over] + [z_trunk - d for d in (1500.0, 2500.0)]
        rack_cols = [r.x0 + k * r.bay for k in range(int(round((r.x1 - r.x0) / r.bay)) + 1)]
    else:
        z_trunk = 1500.0
        y_t = {"power": lo[1] - 3000.0, "instrument": hi[1] + 3000.0}
        y_alt = {"power": [lo[1] - 3000.0, lo[1] - 3600.0, lo[1] - 4300.0], "instrument": [hi[1] + 3000.0, hi[1] + 3600.0, hi[1] + 4300.0]}
        x_start, x_end = lo[0] - 3000.0, hi[0] + 3000.0
        levels = [z_trunk, 3000.0, 2200.0]
        rack_cols = []
        ya = yb = 0.0
    id_n = {"power": 0, "instrument": 0}
    trays = out["trays"]

    def new_tray(kind, role, a, b, w=None, depth=None):
        id_n[kind] += 1
        t = {"id": f"TR-{kind[0].upper()}{id_n[kind]:03d}", "kind": kind, "role": role, "a": [round(v, 1) for v in a], "b": [round(v, 1) for v in b], "w": w or NOMINAL_W[kind] if role == "trunk" else (w or 300.0),
             "depth": depth or DEPTH[role if role in DEPTH else "branch"], "cables": []}
        trays.append(t)
        return t

    # ---- trunks: entry -> y_t along y at the building, then along x over the whole plant
    trunks = {}
    for kind in ("power", "instrument"):
        ey = entry[1] + (-1500.0 if kind == "power" else 1500.0)
        far = x_end if building["side"] == "west" else x_start
        near = x_start if building["side"] == "west" else x_end
        best = None
        for yy in y_alt[kind]:                                 # the first lateral offset at which the whole trunk is clear
            path = [(entry[0], ey, z_trunk)]
            if abs(ey - yy) > 1:
                path.append((entry[0], yy, z_trunk))
            path += [(near, yy, z_trunk), (far, yy, z_trunk)]
            blocked = 0
            for a, b in zip(path, path[1:]):
                if math.dist(a, b) > 1 and not space.clear(_tray_box(a, b, NOMINAL_W[kind], DEPTH["trunk"]), 50.0, ignore=tuple(x["id"] for x in trays if x["role"] == "trunk")):
                    blocked += 1
            if best is None or blocked < best[0]:
                best = (blocked, path, yy)
            if not blocked:
                break
        path = best[1]
        y_t[kind] = best[2]
        trunks[kind] = path
        for a, b in zip(path, path[1:]):
            if math.dist(a, b) < 1:
                continue
            tb = _tray_box(a, b, NOMINAL_W[kind], DEPTH["trunk"])
            mine = tuple(x["id"] for x in trays if x["role"] == "trunk")
            hit = sorted(set(space.hits(tb, 50.0, ignore=mine)))
            t = new_tray(kind, "trunk", a, b)
            t["clear"] = not hit
            if hit:
                t["blocked_by"] = hit[:3]
            space.add(t["id"], tb)
    # ---- trunk supports: outriggers on the rack columns / posts at grade, <= SPAN_MAX
    for kind in ("power", "instrument"):
        for a, b in zip(trunks[kind], trunks[kind][1:]):
            L = math.dist(a, b)
            if L < 1:
                continue
            n = max(1, math.ceil(L / SPAN_MAX))
            for j in range(n + 1):
                t_ = j / n
                p = [a[k] + (b[k] - a[k]) * t_ for k in range(3)]
                on_rack = r.active and ya - 1000 <= p[1] <= yb + 1000 and r.x0 - 1 <= p[0] <= r.x1 + 1
                if on_rack:
                    sy = 1 if p[1] > r.y_center else -1
                    edge = yb if sy > 0 else ya
                    lo_, hi_ = (p[0] - 60, min(edge, p[1]) - 0, p[2] - 100), (p[0] + 60, max(edge, p[1]) + 0, p[2])
                    out["supports"].append({"id": f"TS-{kind[0].upper()}{len(out['supports']) + 1:03d}", "kind": "outrigger bracket", "lo": list(lo_), "hi": list(hi_)})
                else:
                    out["supports"].append({"id": f"TS-{kind[0].upper()}{len(out['supports']) + 1:03d}", "kind": "post", "lo": [p[0] - 75, p[1] - 75, 0.0], "hi": [p[0] + 75, p[1] + 75, p[2]]})
    # ---- consumers: one branch per (consumer, kind)
    groups: dict = {}
    for c in cables:
        if c.get("local") or c.get("dest") is None:
            continue
        kind = "power" if c["kind"] in POWER_KINDS else "instrument"
        groups.setdefault((c["consumer"], kind), []).append(c)
    def dist_key(item):
        (cons, kind), cs = item
        d = cs[0]["dest"]
        return (kind, d[0], d[1])

    def is_trunk(name):
        return any(t["id"] == name and t["role"] == "trunk" for t in trays)

    for (cons, kind), cs in sorted(groups.items(), key=dist_key):
        T = cs[0]["dest"]
        ykind = y_t[kind]
        other = "instrument" if kind == "power" else "power"
        own = {f"equipment {cons}", cons, f"light mast {cons}"}
        def mine(h):
            return h in own or (h.startswith("instrument ") and cons.split("-")[-1] in h)
        foreign = [_tray_box(t["a"], t["b"], t["w"], t["depth"]) for t in trays if t["kind"] == other]
        best = None
        why: dict = {}
        for zb in levels:
            if zb < T[2] + 300.0 and zb != z_trunk:
                continue
            for dx in XSHIFTS:
                xb = T[0] + dx
                if not (x_start - 1 <= xb <= x_end + 1):
                    continue
                pts = [(xb, ykind, z_trunk)]
                if zb != z_trunk:
                    pts.append((xb, ykind, zb))
                if abs(T[1] - ykind) > 1:
                    pts.append((xb, T[1], zb))
                if abs(T[0] - xb) > 1:
                    pts.append((T[0], T[1], zb))
                L = sum(math.dist(p, q) for p, q in zip(pts, pts[1:])) + abs(zb - T[2])
                if best is not None and L >= best[0]:
                    continue
                boxes_, ok = [], True
                for p, q in zip(pts, pts[1:]):
                    if math.dist(p, q) < 1:
                        continue
                    bx = _drop_box(p, p[2], q[2], 250.0) if abs(p[2] - q[2]) > 1 else _tray_box(p, q, 300.0, DEPTH["branch"])
                    boxes_.append((p, q, bx))
                    hit = [h for h in space.hits(bx, 50.0) if not is_trunk(h) and not mine(h)]
                    if hit or any(ov(bx, f, SEGREGATION) for f in foreign):
                        for h in (hit or ["segregation from " + other + " tray"]):
                            why[h] = why.get(h, 0) + 1
                        ok = False
                        break
                if not ok:
                    continue
                drop = _drop_box(T, min(T[2], zb), zb, 250.0)
                dh = [h for h in space.hits(drop, 50.0) if not is_trunk(h) and not mine(h)]
                if dh or any(ov(drop, f, SEGREGATION) for f in foreign):
                    for h in (dh or ["segregation from " + other + " tray"]):
                        why["drop: " + h] = why.get("drop: " + h, 0) + 1
                    continue
                best = (L, pts, zb, xb, boxes_, drop)
        if best is None:
            for c in cs:
                c["route"] = "unrouted"
            out["duct_consumers"].append({"consumer": cons, "kind": kind, "dest": T, "cables": [c["tag"] for c in cs], "blocked_by": sorted(why, key=why.get, reverse=True)[:4]})
            continue
        L, pts, zb, xb, boxes_, drop = best
        bt = []
        for p, q, bx in boxes_:
            t = new_tray(kind, "branch", p, q, w=300.0, depth=DEPTH["branch"]) if abs(p[2] - q[2]) < 1 else new_tray(kind, "drop", p, q, w=250.0, depth=250.0)
            t["serves"] = cons
            bt.append(t)
            space.add(t["id"], bx)
        dt = new_tray(kind, "drop", (T[0], T[1], zb), (T[0], T[1], T[2]), w=250.0, depth=250.0)
        dt["serves"] = cons
        bt.append(dt)
        space.add(dt["id"], drop)
        trunk = trunks[kind]
        run = []
        for a_, b_ in zip(trunk, trunk[1:]):
            if abs(a_[1] - ykind) < 1 and abs(b_[1] - ykind) < 1 and min(a_[0], b_[0]) - 1 <= xb <= max(a_[0], b_[0]) + 1:
                run += [a_, (xb, ykind, z_trunk)]
                break
            run.append(a_)
        full = run + pts[1:] + [(T[0], T[1], T[2])]
        plen = sum(math.dist(p, q) for p, q in zip(full, full[1:]))
        for c in cs:
            c["route"] = [[round(v, 1) for v in p] for p in full]
            c["length_m"] = round(plen / 1000.0 + 2 * SLACK_M + BUILDING_RUN_M, 1)
            c["tray_path"] = "TRUNK-" + kind[0].upper() + " > " + " > ".join(t["id"] for t in bt)
            c["branch_x"] = xb
            out["cables_routed"] += 1
    # ---- trunk fill: cables that use the trunk at x between the entry and their branch point
    return out


def finish(prj, services: dict):
    """Fill, widths and span loads once the cables are sized."""
    from .electrical import size_cables
    cables = services["electrical"]["cables"]
    trays = services["trays"]["trays"]
    for t in trays:
        t["cables"] = []
    for c in cables:
        if c.get("local") or c.get("route") in (None, "unrouted", "duct bank"):
            continue
        pts = c["route"]
        for t in trays:
            if t["kind"] != ("power" if c["kind"] in POWER_KINDS else "instrument"):
                continue
            if t["role"] == "trunk":
                # the cable uses the trunk piece when it is on its route
                on = any(_seg_overlap(t["a"], t["b"], p, q) for p, q in zip(pts, pts[1:]))
            else:
                on = t.get("serves") == c["consumer"]
            if on:
                t["cables"].append(c["tag"])
    ods = {c["tag"]: c.get("od_mm", 20.0) for c in cables}
    for t in trays:
        area = sum(math.pi / 4 * ods[x] ** 2 for x in t["cables"])
        mass = sum(0.0026 * math.pi / 4 * ods[x] ** 2 for x in t["cables"])          # kg/m, copper + XLPE + armour, rough
        if t["role"] == "drop":
            t["fill_pct"] = 0.0
            t["load_kg_m"] = round(mass, 1)
            continue
        need = next((w for w in WIDTHS if area <= FILL_MAX * w * (t["depth"] - 20.0)), None)
        t["w"] = float(need or WIDTHS[-1] if t["role"] == "branch" else max(need or WIDTHS[-1], 300))
        t["fill_pct"] = round(area / (t["w"] * (t["depth"] - 20.0)) * 100, 1)
        t["overfull"] = need is None
        t["load_kg_m"] = round(mass + 0.012 * t["w"], 1)
        t["length_m"] = round(math.dist(t["a"], t["b"]) / 1000.0, 1)
        t["span_mm"] = SPAN_MAX
    return services


def _seg_overlap(a, b, p, q):
    """Collinear overlap of two axis-parallel segments (on the same line, positive length)."""
    for k in range(3):
        others = [j for j in range(3) if j != k]
        if all(abs(a[j] - b[j]) < 1 and abs(p[j] - q[j]) < 1 and abs(a[j] - p[j]) < 1 for j in others):
            return min(max(a[k], b[k]), max(p[k], q[k])) - max(min(a[k], b[k]), min(p[k], q[k])) > 1.0
    return False


def check(prj, routes, std, svc) -> list:
    from ..model import QCItem
    items = []

    def add(sev, subj, msg, at=None):
        items.append(QCItem(check="cable_trays", severity=sev, subject=subj, message=msg, at=at, key=f"cable_trays|{subj}|{msg}"))
    for t in svc.get("trays", {}).get("trays", []):
        if t.get("clear") is False:
            add("warning", t["id"], f"{t['kind']} trunk {t['id']} is blocked by {', '.join(t.get('blocked_by', []))}")
        if t.get("overfull"):
            add("error", t["id"], f"{t['id']}: {len(t['cables'])} cables do not fit the widest tray (900 mm) at 40 % fill")
        if t.get("fill_pct", 0) > FILL_MAX * 100 + 1e-6 and not t.get("overfull"):
            add("error", t["id"], f"{t['id']}: fill {t['fill_pct']} % > {FILL_MAX * 100:.0f} %")
    items += check_extra(prj, routes, std, svc)
    nd = len(svc.get("trays", {}).get("duct_consumers", []))
    if nd:
        add("warning", "trays", f"{nd} consumer(s) have no clear tray route and are fed through the underground duct bank")
    return items


# ---------------------------------------------------------------------------------------------- cable classes, covers, fittings, fire stops, BOM
def cable_class(c, itype):
    if c["kind"] == "power":
        return "MV power" if c.get("volt", 0) >= 1000 else "LV power"
    if c["kind"] in ("lighting feeder", "heat trace feeder"):
        return "LV power"
    if c["kind"] == "control cable":
        return "non-IS control 24 V"
    if c["kind"] == "instrument multicable":
        return "IS signal"
    return "non-IS 24 V (F&G / SIS)" if itype in ("GD", "FD", "MCP", "XV") else "IS signal"


def enhance(prj, routes, svc):
    """Cable classes with dividers, bend-radius check, fitting schedule, covers, fire stops at the building entry and the tray bill of quantities."""
    tr = svc.get("trays") or {}
    trays = tr.get("trays", [])
    if not trays:
        return
    cables = {c["tag"]: c for c in svc["electrical"]["cables"]}
    itype = {i["tag"]: i["type"] for i in svc.get("instruments", [])}
    for c in cables.values():
        c["class"] = cable_class(c, itype.get(c["from"], ""))
    for t in trays:
        cl = sorted({cables[x]["class"] for x in t["cables"] if x in cables})
        t["classes"] = cl
        t["dividers"] = max(0, len(cl) - 1)
        t["cover"] = "solid, stainless fixings" if t["kind"] == "power" else "louvred (instrument, sun shade)"
        bend = max([MIN_BEND_D[t["kind"]] * cables[x].get("od_mm", 20.0) for x in t["cables"] if x in cables], default=0.0)
        t["min_bend_mm"] = round(bend)
    # fittings: end points shared by several trays
    pts: dict = {}
    for t in trays:
        for end in (t["a"], t["b"]):
            pts.setdefault(tuple(round(v / 50.0) for v in end), []).append(t)
    fittings = []
    for k, ts in pts.items():
        if len(ts) < 2:
            continue
        n = len(ts)
        dirs = set()
        for t in ts:
            d = [t["b"][i] - t["a"][i] for i in range(3)]
            dirs.add(max(range(3), key=lambda i: abs(d[i])))
        if n == 2 and len(dirs) == 1:
            kind = "straight joint"
        elif n == 2:
            kind = "vertical riser bend" if 2 in dirs else "horizontal bend 90"
        elif n == 3:
            kind = "tee"
        else:
            kind = "cross"
        w = max(t["w"] for t in ts)
        need = max([t["min_bend_mm"] for t in ts] + [0])
        rad = next((r for r in (300.0, 600.0, 900.0, 1200.0) if r >= need), 1200.0) if kind in ("horizontal bend 90", "vertical riser bend") else 0.0
        fittings.append({"kind": kind, "at": [k_ * 50.0 for k_ in k], "width": w, "radius_mm": rad,
                         "trays": [t["id"] for t in ts], "radius_ok": rad == 0.0 or rad >= need})
    tr["fittings"] = fittings
    # fire stops where the trunks enter the building, and covers
    b = svc.get("building") or {}
    stops = []
    if b:
        ent = b["cable_entry"]
        for t in trays:
            if t["role"] == "trunk" and min(math.dist(t["a"][:2], ent[:2]), math.dist(t["b"][:2], ent[:2])) < 5000.0:
                stops.append({"tray": t["id"], "kind": "fire stop (MCT frame, 120 min)", "at": [ent[0], ent[1], t["a"][2]], "w": t["w"], "depth": t["depth"]})
    tr["fire_stops"] = stops
    # BOM
    bom: dict = {}
    for t in trays:
        if t["role"] == "drop":
            L = abs(t["a"][2] - t["b"][2]) / 1000.0
        else:
            L = math.dist(t["a"], t["b"]) / 1000.0
        key = (f"{t['kind']} ladder tray {t['w']:.0f} x {t['depth']:.0f}", "m")
        bom[key] = bom.get(key, 0.0) + L
        ck = (f"cover for {t['w']:.0f} mm tray ({t['cover'].split(',')[0]})", "m")
        bom[ck] = bom.get(ck, 0.0) + L
        if t["dividers"]:
            dk = ("longitudinal divider", "m")
            bom[dk] = bom.get(dk, 0.0) + L * t["dividers"]
    for f in fittings:
        k = (f"{f['kind']} {f['width']:.0f} mm, R{f['radius_mm']:.0f}" if f["radius_mm"] else (f"splice plate {f['width']:.0f} mm" if f["kind"] == "straight joint" else f"{f['kind']} {f['width']:.0f} mm"), "no")
        bom[k] = bom.get(k, 0.0) + 1
    for sp in tr.get("supports", []):
        k = (sp["kind"], "no")
        bom[k] = bom.get(k, 0.0) + 1
    for s in stops:
        k = (s["kind"], "no")
        bom[k] = bom.get(k, 0.0) + 1
    tr["bom"] = [{"item": a, "unit": u, "qty": round(q, 1)} for (a, u), q in sorted(bom.items())]


def check_extra(prj, routes, std, svc) -> list:
    from ..model import QCItem
    items = []
    for f in (svc.get("trays") or {}).get("fittings", []):
        if not f["radius_ok"]:
            items.append(QCItem(check="cable_trays", severity="warning", subject=f["trays"][0], message=f"{f['kind']} at {f['at'][:2]}: radius {f['radius_mm']:.0f} mm is less than the cable minimum bend radius - use a larger radius fitting",
                                key=f"cable_trays|bend|{f['trays'][0]}|{f['at']}"))
    return items
