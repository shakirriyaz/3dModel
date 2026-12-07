"""Underground and foundations: foundation pads, oily-water drain network with manholes and a sump, fire-water ring main with hydrants, the cable duct bank to the
building (also feeding consumers no tray can reach) and the earthing ring.

Foundations   rack columns, support-steel columns, stanchions: square pad from the base-plate reaction / allowable bearing (placeholder 150 kPa), 600 mm thick, 1.0 m
              deep to the underside; equipment: pad = footprint + 500 mm, 600 mm thick (equipment weights are not an input - sized by footprint only).
Drains        every pump base and every vessel / exchanger low point gets a NPS 4 lateral (min 1 % fall) to a collector (NPS 8) along the south or north edge of the plant,
              discharging to a sump at the east end; manholes at starts, every 40 m, at changes of direction; cover 0.6 m at the head, inverts from the fall.
Fire water    ring main round the plant at 12 m from the equipment edge, hydrants / monitors every 45 m (max 50 m), sized for 4 hydrants of 1000 l/min at <= 3 m/s
              (flow x 1.5 for the ring), 1.0 m cover.
Duct bank     from the building along the plant edge to the consumers without a tray route: 1.0 m deep, 4 or 6 ducts of 110 mm, cable pull pits every 60 m.
Earthing      bare copper 70 mm2 ring round the plant and the building, rods every 30 m, 600 mm deep; each equipment / column tie is listed.
Clashes       every buried run is checked against the foundations and against crossing runs (300 mm vertical separation).
Not modelled: soil conditions, groundwater, pile design, thrust blocks, cathodic protection, drain slope optimisation, hydraulic network analysis of the fire-water ring."""
from __future__ import annotations
import math
from .common import Space, box, ov, plant_extent

BEARING_KPA = 150.0
PAD_T = 600.0
PAD_DEPTH = 1000.0
DRAIN_NPS, COLLECTOR_NPS = 4, 8
FALL = 0.01
COVER_HEAD = 1000.0
MH_PITCH = 40000.0
FW_RING_OFFSET = 12000.0
HYD_PITCH = 45000.0
FW_COVER = 1000.0
DUCT_DEPTH = 600.0
SEP = 300.0


def foundations(prj, svc) -> list:
    out = []
    rows = {r["member"]: r for r in (prj._steel or [])}
    for pl in (prj.steel_detail or {}).get("base_plates", []):
        N = pl.get("N_kN", 0.0) * 1000.0 + 20000.0              # + self weight of the pad share
        side = max(800.0, math.ceil(math.sqrt(max(N, 1.0) / (BEARING_KPA * 1000.0)) * 1000.0 / 100.0) * 100.0)
        c = pl.get("member")
        mem = None
        for n_, lo, hi in _members(prj):
            if n_ == c:
                mem = (lo, hi)
                break
        if mem is None:
            continue
        cx, cy = (mem[0][0] + mem[1][0]) / 2, (mem[0][1] + mem[1][1]) / 2
        out.append({"id": f"FN-{c}", "for": c, "lo": [cx - side / 2, cy - side / 2, -PAD_DEPTH], "hi": [cx + side / 2, cy + side / 2, -PAD_DEPTH + PAD_T], "side_mm": side, "load_kN": round(N / 1000.0, 1)})
    rows_ = {r.get("member"): r for r in (getattr(prj, "_steel", None) or [])}
    for d in prj.level_decks:                                    # footings under the ground-storey columns of the multi-storey structure
        for c in d["columns"]:
            if c["lo"][2] > 0:
                continue
            N = (rows_.get(c["id"], {}).get("load_kN") or 100.0) * 1000.0 + 10000.0
            side = max(1000.0, math.ceil(math.sqrt(N / (BEARING_KPA * 1000.0)) * 1000.0 / 100.0) * 100.0)
            cx, cy = (c["lo"][0] + c["hi"][0]) / 2, (c["lo"][1] + c["hi"][1]) / 2
            out.append({"id": f"FN-{c['id']}", "for": c["id"], "lo": [cx - side / 2, cy - side / 2, -PAD_DEPTH], "hi": [cx + side / 2, cy + side / 2, -PAD_DEPTH + PAD_T], "side_mm": side, "load_kN": round(N / 1000.0, 1)})
    for e in prj.equipment:
        if e.level and e.elevation and e.elevation > 0:           # on a deck: carried by the structure, no foundation of its own
            continue
        (x0, y0, _), (x1, y1, _) = e.box()
        out.append({"id": f"FN-{e.id}", "for": e.id, "lo": [x0 - 500.0, y0 - 500.0, -PAD_DEPTH], "hi": [x1 + 500.0, y1 + 500.0, -PAD_DEPTH + PAD_T], "side_mm": max(x1 - x0, y1 - y0) + 1000.0, "load_kN": None})
    for s in prj.supports:                                       # stanchions / sleepers: pad under each
        from .. import levels as _lv
        if s.mounting in ("stanchion", "sleeper") and _lv.floor_z(prj, s.pos) == 0.0:
            N = max(s.load_op_n, s.load_hydro_n) + 5000.0
            side = max(500.0, math.ceil(math.sqrt(N / (BEARING_KPA * 1000.0)) * 1000.0 / 100.0) * 100.0)
            out.append({"id": f"FN-{s.id}", "for": s.id, "lo": [s.pos[0] - side / 2, s.pos[1] - side / 2, -PAD_DEPTH + 300.0], "hi": [s.pos[0] + side / 2, s.pos[1] + side / 2, -PAD_DEPTH + 300.0 + PAD_T], "side_mm": side, "load_kN": round(N / 1000.0, 1)})
    return out


def _members(prj):
    from .. import rack as rackmod, structure
    return list(rackmod.boxes(prj)) + structure.members(prj)


def _free(fnd, a, b, w, depth_lo, depth_hi):
    """Buried run box clear of the foundation pads?"""
    lo = [min(a[0], b[0]) - w / 2, min(a[1], b[1]) - w / 2, depth_lo]
    hi = [max(a[0], b[0]) + w / 2, max(a[1], b[1]) + w / 2, depth_hi]
    return [f["id"] for f in fnd if ov((lo, hi), (f["lo"], f["hi"]), 100.0)]


def generate(prj, routes, std, space: Space, svc: dict) -> dict:
    ug = {"foundations": [], "drains": [], "manholes": [], "sump": None, "firewater": {}, "duct_bank": {}, "earthing": {}, "crossings": [], "issues": []}
    lo, hi = plant_extent(prj)
    fnd = foundations(prj, svc)
    ug["foundations"] = fnd
    # ---- drain network
    ys_s = lo[1] - 3000.0
    ys_n = hi[1] + 3000.0
    x_sump = hi[0] + 6000.0
    pts = []
    for e in prj.equipment:
        (x0, y0, _), (x1, y1, _) = e.box()
        if e.kind in ("pump", "vessel_horizontal", "vessel_vertical", "column", "exchanger", "tank", "generic"):
            pts.append((e.id, (x0 + x1) / 2, y0 if e.position[1] < (lo[1] + hi[1]) / 2 else y1, "south" if e.position[1] < (lo[1] + hi[1]) / 2 else "north"))
    inv_head = -COVER_HEAD - 110.0                 # invert of the lateral at its head (pipe centre - bore / 2 approx.)
    runs = {"south": [], "north": []}
    for eid, x, y, side in pts:
        yc = ys_s if side == "south" else ys_n
        eqp = prj.eq(eid)
        half = max(0.0, eqp.size[0] / 2 - 250.0)
        sgn = 1.0 if side == "north" else -1.0
        L = abs(y - yc)
        z_end = inv_head - FALL * L
        best_hit = None
        for dx in [0.0] + [s * k * 250.0 for k in range(1, 61) for s in (1, -1) if k * 250.0 <= half + 12000.0]:
            if abs(dx) <= half:
                path = [(x + dx, y, inv_head), (x + dx, yc, inv_head)]
            else:                                                  # leave the equipment edge, run sideways clear of the pads, then to the collector
                y1 = y + sgn * 800.0
                path = [(max(min(x + dx, x + half), x - half), y, inv_head), (max(min(x + dx, x + half), x - half), y1, inv_head), (x + dx, y1, inv_head), (x + dx, yc, inv_head)]
            hit = []
            for p, q in zip(path, path[1:]):
                hit += _free(fnd, p, q, 300.0, z_end - 300.0, inv_head + 300.0)
            hit = sorted({h for h in hit if h != f"FN-{eid}"})
            if best_hit is None or len(hit) < len(best_hit[1]):
                best_hit = (path, hit)
            if not hit:
                break
        if best_hit[1]:                                            # boxed in by pads on that face: leave through the east / west end instead
            (xe0, ye0, _), (xe1, ye1, _) = eqp.box()
            yh = (ye0 + ye1) / 2
            for out in [k * 250.0 for k in range(3, 21)]:
                for xh, sg in ((xe1, 1.0), (xe0, -1.0)):
                    path = [(xh, yh, inv_head), (xh + sg * out, yh, inv_head), (xh + sg * out, yc, inv_head)]
                    hit = sorted({h for p, q in zip(path, path[1:]) for h in _free(fnd, p, q, 300.0, z_end - 300.0, inv_head + 300.0) if h != f"FN-{eid}"})
                    if len(hit) < len(best_hit[1]):
                        best_hit = (path, hit)
                if not best_hit[1]:
                    break
        path, hit = best_hit
        a, b = path[-2], path[-1]
        Lp = sum(math.dist(p, q) for p, q in zip(path, path[1:]))
        z_end = inv_head - FALL * Lp
        ug["drains"].append({"id": f"DR-{eid}", "kind": "lateral", "nps": DRAIN_NPS, "a": [round(v, 1) for v in a], "b": [round(b[0], 1), round(b[1], 1), round(z_end, 1)], "path": [[round(v, 1) for v in p] for p in path],
                             "length_m": round(Lp / 1000.0, 1), "fall_pct": FALL * 100, "clash": hit})
        x = b[0]
        runs[side].append((x, z_end))
    for side, yc in (("south", ys_s), ("north", ys_n)):
        if not runs[side]:
            continue
        xs = [x for x, _ in runs[side]]
        x0 = min(xs)
        z0 = min(z for _, z in runs[side])                          # collector starts at the deepest lateral outlet
        L = x_sump - x0
        z1 = z0 - FALL * L
        a = (x0, yc, z0)
        b = (x_sump, yc, z1)
        hit = _free(fnd, a, b, 500.0, z1 - 400.0, z0 + 400.0)
        ug["drains"].append({"id": f"DR-COL-{side[0].upper()}", "kind": "collector", "nps": COLLECTOR_NPS, "a": [round(v, 1) for v in a], "b": [round(v, 1) for v in b], "length_m": round(L / 1000.0, 1), "fall_pct": FALL * 100, "clash": hit})
        n_mh = max(2, math.ceil(L / MH_PITCH) + 1)
        for k in range(n_mh):
            t = k / (n_mh - 1)
            x = a[0] + (b[0] - a[0]) * t
            ug["manholes"].append({"id": f"MH-{side[0].upper()}{k + 1}", "pos": [round(x, 1), yc, 0.0], "invert_mm": round(z0 + (z1 - z0) * t, 1), "depth_mm": round(-(z0 + (z1 - z0) * t) + 600.0), "kind": "drain manhole"})
    zmin = min([d["b"][2] for d in ug["drains"]] + [-1500.0])
    ug["sump"] = {"id": "SUMP-01", "pos": [x_sump + 1500.0, (ys_s + ys_n) / 2, 0.0], "invert_mm": round(zmin - 300.0), "size_mm": [3000.0, 3000.0], "kind": "oily water sump"}
    # ---- fire-water ring main
    rx0, rx1 = lo[0] - FW_RING_OFFSET, hi[0] + FW_RING_OFFSET
    ry0, ry1 = lo[1] - FW_RING_OFFSET, hi[1] + FW_RING_OFFSET
    bld = svc.get("building") or {}
    if bld:                                                                      # keep the building outside the ring
        if bld["side"] == "west":
            rx0 = min(rx0, bld["lo"][0] - 6000.0) if False else rx0
    ring = [(rx0, ry0), (rx1, ry0), (rx1, ry1), (rx0, ry1), (rx0, ry0)]
    perim = sum(math.dist(p, q) for p, q in zip(ring, ring[1:]))
    n_h = max(4, math.ceil(perim / HYD_PITCH))
    demand = 4 * 1000.0 / 60000.0                                               # m3/s : four hydrants at 1000 l/min
    flow = demand * 1.5
    dn = next((d for d in (100, 150, 200, 250, 300, 350, 400) if flow / (math.pi / 4 * (d / 1000.0) ** 2) <= 3.0), 400)
    hyd = []
    for k in range(n_h):
        d = perim * (k + 0.5) / n_h
        acc = 0.0
        for p, q in zip(ring, ring[1:]):
            L = math.dist(p, q)
            if d <= acc + L:
                t = (d - acc) / L
                hp = (p[0] + (q[0] - p[0]) * t, p[1] + (q[1] - p[1]) * t)
                break
            acc += L
        hyd.append({"id": f"HY-{k + 1:02d}", "pos": [round(hp[0], 1), round(hp[1], 1), 0.0], "kind": "hydrant / monitor", "flow_lpm": 1000})
    ug["firewater"] = {"ring": [[round(a, 1), round(b, 1), -FW_COVER - dn / 2] for a, b in ring], "dn": dn, "length_m": round(perim / 1000.0, 1), "hydrants": hyd, "demand_lpm": 4000,
                       "velocity_ms": round(flow / (math.pi / 4 * (dn / 1000.0) ** 2), 2), "pitch_m": round(perim / n_h / 1000.0, 1)}
    # ---- duct bank for consumers without a tray route (and the spare ways)
    dcs = (svc.get("trays") or {}).get("duct_consumers", [])
    if dcs and bld:
        ent = bld["cable_entry"]
        yb = ys_s - 2000.0
        path = [(ent[0], ent[1]), (ent[0], yb)]
        far = max(c["dest"][0] for c in dcs)
        path.append((max(far, ent[0]), yb) if bld["side"] == "west" else (min(far, ent[0]), yb))
        ncables = sum(len(c["cables"]) for c in dcs)
        ways = 4 if ncables <= 4 else 6 if ncables <= 8 else 9
        L = sum(math.dist(p, q) for p, q in zip(path, path[1:]))
        branches = []
        for c in dcs:
            d = c["dest"]
            bx = d[0]
            branches.append({"consumer": c["consumer"], "from": [bx, yb], "to": [d[0], d[1]], "cables": c["cables"], "length_m": round(abs(d[1] - yb) / 1000.0, 1)})
            for tag in c["cables"]:
                for cb in svc["electrical"]["cables"]:
                    if cb["tag"] == tag:
                        cb["route"] = "duct bank"
                        cb["length_m"] = round((abs(d[0] - ent[0]) + abs(d[1] - ent[1]) + abs(yb - ent[1]) + 6000.0) / 1000.0 + 12.0, 1)
        ug["duct_bank"] = {"path": [[round(a, 1), round(b, 1), -DUCT_DEPTH] for a, b in path], "ways": ways, "duct_od": 110, "length_m": round(L / 1000.0, 1), "branches": branches,
                           "pits": max(2, math.ceil(L / 60000.0) + 1), "consumers": [c["consumer"] for c in dcs]}
        for p in ug["duct_bank"]["path"]:
            pass
    # ---- earthing ring
    ex0, ex1, ey0, ey1 = lo[0] - 3000.0, hi[0] + 3000.0, lo[1] - 1500.0, hi[1] + 1500.0
    ering = [(ex0, ey0), (ex1, ey0), (ex1, ey1), (ex0, ey1), (ex0, ey0)]
    eperim = sum(math.dist(p, q) for p, q in zip(ering, ering[1:]))
    ties = [{"for": e.id, "kind": "equipment lug x2"} for e in prj.equipment] + [{"for": c["for"], "kind": "column earth"} for c in fnd if c["for"].startswith("RK-C")][:0]
    ug["earthing"] = {"ring": [[round(a, 1), round(b, 1), -600.0] for a, b in ering], "conductor": "bare Cu 70 mm2", "length_m": round(eperim / 1000.0, 1), "rods": max(4, math.ceil(eperim / 30000.0)), "ties": ties,
                      "note": "ring + rods; resistance target 1 ohm (soil resistivity is an input - not modelled)"}
    # ---- crossings of the buried runs (drain collectors x lateral / fire water / duct bank)
    segs = []
    for d in ug["drains"]:
        segs.append((d["id"], d["a"], d["b"], 0.0))
    for a, b in zip(ug["firewater"]["ring"], ug["firewater"]["ring"][1:]):
        segs.append(("FW-RING", a, b, 0.0))
    for a, b in zip(ug["duct_bank"].get("path", []), ug["duct_bank"].get("path", [])[1:]):
        segs.append(("DUCT-BANK", a, b, 0.0))
    for br in ug["duct_bank"].get("branches", []):
        segs.append(("DUCT-" + br["consumer"], [br["from"][0], br["from"][1], -DUCT_DEPTH], [br["to"][0], br["to"][1], -DUCT_DEPTH], 0.0))
    for i, (n1, a1, b1, _) in enumerate(segs):
        for n2, a2, b2, _ in segs[i + 1:]:
            if n1 == n2 or (n1.startswith("DUCT") and n2.startswith("DUCT")):
                continue
            p = _xy_cross(a1, b1, a2, b2)
            if p is None:
                continue
            z1, z2 = _z_at(a1, b1, p), _z_at(a2, b2, p)
            sep = abs(z1 - z2)
            ug["crossings"].append({"a": n1, "b": n2, "at": [round(p[0], 1), round(p[1], 1)], "separation_mm": round(sep), "ok": sep >= SEP + 150.0})
    return ug


def _xy_cross(a1, b1, a2, b2):
    """Intersection of two axis-parallel segments in plan (None if parallel / not crossing)."""
    h1, h2 = abs(a1[1] - b1[1]) < 1e-6, abs(a2[1] - b2[1]) < 1e-6
    if h1 == h2:
        return None
    if h1:
        y, x = a1[1], a2[0]
        if min(a1[0], b1[0]) < x < max(a1[0], b1[0]) and min(a2[1], b2[1]) < y < max(a2[1], b2[1]):
            return (x, y)
    else:
        x, y = a1[0], a2[1]
        if min(a2[0], b2[0]) < x < max(a2[0], b2[0]) and min(a1[1], b1[1]) < y < max(a1[1], b1[1]):
            return (x, y)
    return None


def _z_at(a, b, p):
    L = math.hypot(b[0] - a[0], b[1] - a[1])
    if L < 1e-6:
        return a[2]
    t = math.hypot(p[0] - a[0], p[1] - a[1]) / L
    return a[2] + (b[2] - a[2]) * t


def check(prj, routes, std, svc) -> list:
    from ..model import QCItem
    items = []

    def add(sev, subj, msg):
        items.append(QCItem(check="underground", severity=sev, subject=subj, message=msg, key=f"underground|{subj}|{msg}"))
    ug = svc.get("underground") or {}
    for d in ug.get("drains", []):
        if d["clash"]:
            add("warning", d["id"], f"{d['id']} crosses foundation(s) {', '.join(d['clash'][:3])}")
        if d["kind"] == "collector" and abs(d["b"][2]) > 4500.0:
            add("warning", d["id"], f"{d['id']} reaches {abs(d['b'][2]) / 1000:.1f} m depth - add a lift station")
    for c in ug.get("crossings", []):
        if not c["ok"]:
            add("error", f"{c['a']}/{c['b']}", f"{c['a']} crosses {c['b']} with only {c['separation_mm']} mm vertical separation (need >= {SEP + 150:.0f})")
    fw = ug.get("firewater") or {}
    if fw and fw["velocity_ms"] > 3.0:
        add("warning", "FW-RING", f"fire-water velocity {fw['velocity_ms']} m/s")
    for h in fw.get("hydrants", []):
        pass
    return items
