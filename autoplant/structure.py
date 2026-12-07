"""Access platforms, ladders and stairs for hand valves whose handwheel is out of reach from grade (see `pipework.valve_operability`).

Generation (deterministic, rule-based, all dimensions placeholders in standards.py):
 1. every hand valve with its handwheel centre above `max_operable_height_mm` is an access point (the stem direction comes from `pipework.valve_stems`);
 2. access points that are close in plan (<= 3 m) and in elevation (<= 1.5 m) are grouped;
 3. one deck per group: elevation = lowest handwheel centre - `platform_stand_below_hw_mm` (rounded down to 250 mm), plan = the points plus `platform_margin_mm`, at least
    `platform_min_size_mm` each way; handrail 1100 mm all round; toe board; an opening is not modelled;
 4. support: four columns to grade - unless the deck lies over the pipe-rack lane, where it is carried by brackets from the rack beams (no columns in the lane);
 5. access from grade: caged vertical ladder up to `ladder_max_height_mm`, stair above it (38 degrees, `stair_width_mm`), on the side that is clear of equipment, steel and other pipes.
Output per platform: id, deck box, columns, handrail boxes, access box, served valves, weights; they are exported to IFC / DXF / STEP / viewer / GA and priced in the MTO.
Not modelled: stair landings and intermediate platforms above 12 m, kick-plates, gates, davits for removable valves, platform at equipment manways / instruments, load paths into rack steel."""
from __future__ import annotations
import math
from .model import Project, QCItem
from .standards import Profile
from . import rack as rackmod, pipework as pw

COL = 200.0
RAIL_H = 1100.0
DECK_T = 60.0


def _overlap(a, b, m=0.0):
    return all(a[0][k] < b[1][k] + m and b[0][k] < a[1][k] + m for k in range(3))


from . import levels as _lv


def _access_points(prj, routes, std, stems):
    pts = []
    for ln in prj.lines:
        rt = routes.get(ln.id)
        if rt is None or rt.status != "routed" or ln.id not in stems:
            continue
        for (vt, pos), (stem, ok, hit) in zip(rt.valve_positions, stems[ln.id]):
            if vt in pw.NO_HANDWHEEL:
                continue
            hw_z = pos[2] + (std.valve_stem_base_mm + std.valve_stem_per_nps_mm * ln.nps if stem == "up" else 0.0)
            if hw_z - _lv.floor_z(prj, pos) > max(std.max_operable_height_mm, std.platform_min_height_mm):
                pts.append({"line": ln.id, "valve": vt, "pos": pos, "hw_z": hw_z, "r": prj.dims(ln).rc})
    return pts


def _groups(pts):
    groups = []
    for p in sorted(pts, key=lambda q: (q["hw_z"], q["pos"][0], q["pos"][1])):
        for g in groups:
            if any(abs(p["hw_z"] - q["hw_z"]) <= 1500 and math.hypot(p["pos"][0] - q["pos"][0], p["pos"][1] - q["pos"][1]) <= 3000 for q in g):
                g.append(p)
                break
        else:
            groups.append([p])
    return groups


def members(prj: Project) -> list[tuple[str, tuple, tuple]]:
    """Platform solids as (name, lo, hi) boxes: deck, columns, handrail rails/posts, ladder / stair."""
    out = []
    for p in prj.platforms:
        out.append((f"{p['id']}-DECK", tuple(p["deck"][0]), tuple(p["deck"][1])))
        for c in p.get("columns", []):
            out.append((c["id"], tuple(c["lo"]), tuple(c["hi"])))
        for k, (lo, hi) in enumerate(p.get("rails", [])):
            out.append((f"{p['id']}-RAIL{k + 1}", tuple(lo), tuple(hi)))
        a = p.get("access")
        if a:
            out.append((f"{p['id']}-{a['type'].upper()}", tuple(a["lo"]), tuple(a["hi"])))
    from . import levels as _lv
    out += _lv.members(prj)                                       # multi-storey structure
    for fr in prj.support_steel:                                  # steel under off-grade pipe supports
        for c in fr["columns"]:
            out.append((c["id"], tuple(c["lo"]), tuple(c["hi"])))
        for b in fr["beams"]:
            out.append((b["id"], tuple(b["lo"]), tuple(b["hi"])))
    return out


def _build_platform(prj, std, pid, g, solids, lines, mL, mR, mB, mT, deck_z):
    """One candidate platform for access group g with the given deck margins (-x, +x, -y, +y) and deck elevation. -> (platform dict, conflicts list)."""
    r_ = prj.rack
    xs = [q["pos"][0] for q in g]
    ys = [q["pos"][1] for q in g]
    x0, x1, y0, y1 = min(xs) - mL, max(xs) + mR, min(ys) - mB, max(ys) + mT
    if x1 - x0 < std.platform_min_size_mm or y1 - y0 < std.platform_min_size_mm:
        return None, ["too small"]
    deck = ((x0, y0, deck_z - DECK_T), (x1, y1, deck_z))
    over_rack = r_.active and not (y1 < r_.y_center - r_.width / 2 or y0 > r_.y_center + r_.width / 2) and deck_z >= rackmod.tier_z(prj)[0] - 2500
    cols = []
    if not over_rack:
        for k, (cx, cy) in enumerate(((x0 + COL / 2, y0 + COL / 2), (x1 - COL / 2, y0 + COL / 2), (x1 - COL / 2, y1 - COL / 2), (x0 + COL / 2, y1 - COL / 2))):
            cols.append({"id": f"{pid}-C{k + 1}", "lo": (cx - COL / 2, cy - COL / 2, 0.0), "hi": (cx + COL / 2, cy + COL / 2, deck_z - DECK_T)})
    t = 40.0
    rails = [(lo, hi) for lo, hi in (((x0, y0 - t, deck_z), (x1, y0, deck_z + RAIL_H)), ((x0, y1, deck_z), (x1, y1 + t, deck_z + RAIL_H)),
                                     ((x0 - t, y0, deck_z), (x0, y1, deck_z + RAIL_H)), ((x1, y0, deck_z), (x1 + t, y1, deck_z + RAIL_H)))]
    H = deck_z
    kind = "ladder" if H <= std.ladder_max_height_mm else "stair"
    wid = 600.0 if kind == "ladder" else std.stair_width_mm
    run = 400.0 if kind == "ladder" else H / math.tan(math.radians(std.stair_angle_deg))
    served = {q["line"] for q in g}
    zone = ((x0, y0, deck_z - DECK_T), (x1, y1, deck_z + std.platform_headroom_mm))
    hits = [nm for nm, b in solids if _overlap(zone, b)]
    hits += ["line " + lid for lid, b in lines if lid not in served and _overlap(zone, b)]
    for c in cols:
        cb = (c["lo"], c["hi"])
        hits += [nm for nm, b in solids if _overlap(cb, b)] + ["line " + lid for lid, b in lines if _overlap(cb, b)]
    access = None
    cx_, cy_ = (x0 + x1) / 2, (y0 + y1) / 2
    for side in ("-y", "+y", "-x", "+x"):
        if side == "-y":
            box = ((cx_ - wid / 2, y0 - t - run, 0.0), (cx_ + wid / 2, y0 - t, deck_z))
        elif side == "+y":
            box = ((cx_ - wid / 2, y1 + t, 0.0), (cx_ + wid / 2, y1 + t + run, deck_z))
        elif side == "-x":
            box = ((x0 - t - run, cy_ - wid / 2, 0.0), (x0 - t, cy_ + wid / 2, deck_z))
        else:
            box = ((x1 + t, cy_ - wid / 2, 0.0), (x1 + t + run, cy_ + wid / 2, deck_z))
        blocked = [nm for nm, b in solids if _overlap(box, b)] + [("line " + lid) for lid, b in lines if _overlap(box, b)]
        if not blocked:
            access = {"type": kind, "side": side, "lo": box[0], "hi": box[1], "height": H, "width": wid}
            break
    if access is None:
        box = ((cx_ - wid / 2, y0 - t - run, 0.0), (cx_ + wid / 2, y0 - t, deck_z))
        access = {"type": kind, "side": "-y", "lo": box[0], "hi": box[1], "height": H, "width": wid, "blocked": True}
        hits.append("no clear side for the access")
    area = (x1 - x0) * (y1 - y0) / 1e6
    perim = 2 * ((x1 - x0) + (y1 - y0)) / 1000
    weight = area * 45.0 + perim * 12.0 + (H / 1000.0) * (8.0 if kind == "ladder" else 60.0)               # grating + handrail + access, kg (indicative)
    return ({"id": pid, "deck": [list(deck[0]), list(deck[1])], "el_mm": deck_z, "columns": cols, "rails": [[list(a), list(b)] for a, b in rails],
             "access": {**access, "lo": list(access["lo"]), "hi": list(access["hi"])}, "over_rack": bool(over_rack), "area_m2": round(area, 2),
             "rail_m": round(perim, 1), "weight_kg": round(weight, 0),
             "serves": [{"line": q["line"], "valve": q["valve"], "hw_el": round(q["hw_z"]), "pos": [round(v, 1) for v in q["pos"]]} for q in g]}, hits)


def generate(prj: Project, routes: dict, std: Profile, stems: dict | None):
    """Platforms are searched, not just placed: the deck margins and elevation are varied (smallest change first) until deck, columns and access are clear
    of equipment, rack steel and the other lines; when no clear platform exists the valves get a chainwheel instead (prj.chainwheels) - common practice for
    valves inside a pipe rack, where a platform cannot fit between the tiers."""
    prj.platforms = []
    prj.chainwheels = []
    if not (std.platforms_enabled and prj.platforms_auto) or not stems:
        return
    pts = _access_points(prj, routes, std, stems)
    # handwheels above reach but below the platform threshold get a chainwheel (no platform)
    for ln in prj.lines:
        rt = routes.get(ln.id)
        if rt is None or rt.status != "routed" or ln.id not in stems:
            continue
        for (vt, pos), (stem, ok, hit) in zip(rt.valve_positions, stems[ln.id]):
            if vt in pw.NO_HANDWHEEL:
                continue
            hw_z = pos[2] + (std.valve_stem_base_mm + std.valve_stem_per_nps_mm * ln.nps if stem == "up" else 0.0)
            if std.max_operable_height_mm < hw_z - _lv.floor_z(prj, pos) <= max(std.max_operable_height_mm, std.platform_min_height_mm):
                prj.chainwheels.append({"line": ln.id, "valve": vt, "pos": [round(v, 1) for v in pos], "hw_el": round(hw_z), "stem": stem, "reason": "handwheel above reach, below the platform threshold"})
    if not pts:
        return
    solids = ([("equipment " + e.id, e.box()) for e in prj.equipment] + [("rack steel", (lo, hi)) for _, lo, hi in rackmod.boxes(prj)]
              + [("support steel " + n, (lo, hi)) for n, lo, hi in members(prj) if n.startswith("SS-")])
    lines = []
    for ln in prj.lines:
        rt = routes.get(ln.id)
        if rt is not None and rt.status == "routed":
            r = prj.dims(ln).rc
            lines += [(ln.id, pw._seg_box(a, b, r)) for a, b in zip(rt.points, rt.points[1:])]
    m0 = std.platform_margin_mm
    margins = sorted({500.0, m0, 1400.0, 2000.0, 3000.0})
    n = 0
    for g in sorted(_groups(pts), key=lambda g: (min(q["hw_z"] for q in g), min(q["pos"][0] for q in g))):
        hw = min(q["hw_z"] for q in g)
        base_z = max(math.floor((hw - std.platform_stand_below_hw_mm) / 250.0) * 250.0, 500.0)
        lowest_pipe_bottom = min(q["pos"][2] - q["r"] for q in g)
        base_z = min(base_z, math.floor((lowest_pipe_bottom - 150.0) / 250.0) * 250.0)
        cands = []
        for dz in (0.0, -250.0, 250.0, -500.0, -750.0, -1000.0):
            z = base_z + dz
            if z < 500.0 or z > hw - 600.0 or z > math.floor((lowest_pipe_bottom - 150.0) / 250.0) * 250.0:
                continue
            for mL in margins:
                for mR in margins:
                    for mB in margins:
                        for mT in margins:
                            cost = abs(mL - m0) + abs(mR - m0) + abs(mB - m0) + abs(mT - m0) + 3.0 * abs(dz)
                            cands.append((cost, mL, mR, mB, mT, z))
        cands.sort()
        n_try = n + 1
        pid = f"PL-{n_try:02d}"
        chosen, first, shown = None, None, None
        for cost, mL, mR, mB, mT, z in cands:
            plat, hits = _build_platform(prj, std, pid, g, solids, lines, mL, mR, mB, mT, z)
            if plat is None:
                continue
            if first is None:
                first = (plat, hits)
            if not hits:
                chosen = (plat, cost)
                break
        if chosen is not None:
            n = n_try
            plat, cost = chosen
            if cost > 0:
                prj.notes.append(f"platform {pid} moved/resized by the clash search (cost {cost:.0f} mm) to clear equipment, steel and other lines")
            prj.platforms.append(plat)
        else:                                                           # no clear platform exists: chainwheels instead
            why = sorted(set(first[1]))[:3] if first else []
            for q in g:
                prj.chainwheels.append({"line": q["line"], "valve": q["valve"], "pos": [round(v, 1) for v in q["pos"]], "hw_el": round(q["hw_z"]),
                                        "stem": "", "reason": "no platform fits (" + ", ".join(why) + ")" if why else "no platform fits"})


def check(prj: Project, routes: dict, std: Profile) -> list[QCItem]:
    items: list[QCItem] = []

    def add(check_, sev, subj, msg, at=None):
        items.append(QCItem(check=check_, severity=sev, subject=subj, message=msg, at=None if at is None else tuple(round(v, 1) for v in at), key=f"{check_}|{subj}|{msg}"))
    solids = ([("equipment " + e.id, e.box()) for e in prj.equipment] + [("rack steel", (lo, hi)) for _, lo, hi in rackmod.boxes(prj)]
              + [("support steel " + n, (lo, hi)) for n, lo, hi in members(prj) if n.startswith("SS-")])
    for p in prj.platforms:
        served = {s["line"] for s in p["serves"]}
        deck = tuple(map(tuple, p["deck"]))
        zone = ((deck[0][0], deck[0][1], deck[0][2]), (deck[1][0], deck[1][1], deck[1][2] + std.platform_headroom_mm))
        hits = [nm for nm, b in solids if _overlap(zone, b)]
        for ln in prj.lines:
            rt = routes.get(ln.id)
            if rt is None or rt.status != "routed" or ln.id in served:
                continue
            r = prj.dims(ln).rc
            if any(_overlap(zone, pw._seg_box(a, b, r)) for a, b in zip(rt.points, rt.points[1:])):
                hits.append("line " + ln.id)
        for c in p["columns"]:
            cb = (tuple(c["lo"]), tuple(c["hi"]))
            hits += [nm for nm, b in solids if _overlap(cb, b)]
            for ln in prj.lines:
                rt = routes.get(ln.id)
                if rt is not None and rt.status == "routed" and any(_overlap(cb, pw._seg_box(a, b, prj.dims(ln).rc)) for a, b in zip(rt.points, rt.points[1:])):
                    hits.append("line " + ln.id)
        if hits:
            add("platform_clash", "warning", p["id"], f"platform {p['id']} (EL {p['el_mm']:.0f}) conflicts with " + ", ".join(sorted(set(hits))[:5]) + (" ..." if len(set(hits)) > 5 else "")
                + " - move it, or re-route the line", tuple((deck[0][k] + deck[1][k]) / 2 for k in range(3)))
        if p["access"].get("blocked"):
            add("platform_access", "warning", p["id"], f"no clear side for the {p['access']['type']} to platform {p['id']} (EL {p['el_mm']:.0f}) - the first option is shown but obstructed",
                tuple((p["access"]["lo"][k] + p["access"]["hi"][k]) / 2 for k in range(3)))
        if p["access"]["type"] == "stair" and p["el_mm"] > 12000:
            add("platform_access", "warning", p["id"], f"platform {p['id']} is {p['el_mm'] / 1000:.1f} m above grade: add landings (not modelled)")
    return items
