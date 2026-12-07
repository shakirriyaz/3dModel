"""Multi-storey structure: a steel tower of decks that carries equipment (vessels, exchangers, ...) above grade.

Input : `Project.levels` (id + deck-top elevation) and `Equipment.level` (the deck an item stands on).
Layout: the equipment of each level is packed in rows on that deck; all decks share one plan footprint (a real tower), placed beside the rest of the plant
        (beyond the pipe-rack lane when there is one). Equipment of grade level is laid out as before, after the tower.
Steel : perimeter columns on every storey (spacing <= `tower_bay`), perimeter deck beams, a deck plate, handrail and one stair per storey on the +y face.
        Columns and beams are obstacles for the router and the pipe supports stand on the deck below the pipe, not on grade.
Checks: equipment that passes through the deck above, pipe runs inside a deck slab, and the schedule of floor openings (pipe / equipment penetrations).
Not modelled (PLACEHOLDER): interior columns, braced bays, stair landings, grating panels and openings in the deck plate, equipment hung from beams, vessel skirts / supports,
crane and monorail beams, lateral stability of the tower (use steel_detail for bracing of the platforms only)."""
from __future__ import annotations
import math
from .model import Project, QCItem, Level

COL = 300.0
BEAM_D = 300.0
DECK_T = 60.0
RAIL_H = 1100.0
MARGIN = 1500.0            # walkway between equipment and the deck edge, and between rows
STAIR_W = 900.0


def _snap(v, p):
    return round(v / p) * p


def level_map(prj: Project) -> dict:
    return {l.id: l for l in prj.levels if l.elevation > 0}


def elevation_of(prj: Project, e) -> float | None:
    lv = level_map(prj).get(e.level) if e.level else None
    return None if lv is None else _snap(lv.elevation, prj.grid_pitch)


def in_tower(prj: Project, pos, m: float = 600.0) -> bool:
    T = prj.tower
    return bool(T) and T["x0"] - m <= pos[0] <= T["x1"] + m and T["y0"] - m <= pos[1] <= T["y1"] + m and pos[2] > 0


def _decks_sorted(prj: Project):
    return sorted(prj.level_decks, key=lambda d: d["el_mm"])


def floor_z(prj: Project, pos) -> float:
    """Top of the deck a point stands above (0 = grade): the highest deck whose plan contains the point and lies at least 150 mm below it."""
    best = 0.0
    for d in prj.level_decks:
        (x0, y0, _), (x1, y1, _) = d["deck"]
        if x0 <= pos[0] <= x1 and y0 <= pos[1] <= y1 and d["el_mm"] <= pos[2] - 150.0 and d["el_mm"] > best:
            best = d["el_mm"]
    return best


def place(prj: Project, std):
    """Fix the position of the equipment standing on decks and reserve the tower footprint. Call after apply_templates (sizes known), before the grade layout."""
    prj.level_decks, prj.tower = [], {}
    lv = level_map(prj)
    if not lv:
        return
    by: dict[str, list] = {}
    for e in prj.equipment:
        if e.level in lv and e.position is None:
            by.setdefault(e.level, []).append(e)
    if not by:
        return
    p = prj.grid_pitch
    gap = max(MARGIN, std.equip_spacing)
    Wt = max([prj.tower_width] + [e.size[0] + 2 * MARGIN for es in by.values() for e in es])
    layouts, depth = {}, 0.0
    for lid, es in by.items():
        x = y = MARGIN
        row_d = 0.0
        pos = {}
        for e in es:
            sx, sy, _ = e.size
            if x + sx > Wt - MARGIN + 1e-6 and x > MARGIN:
                x, y, row_d = MARGIN, y + row_d + gap, 0.0
            pos[e.id] = (x + sx / 2, y + sy / 2)
            x += sx + gap
            row_d = max(row_d, sy)
        layouts[lid] = pos
        depth = max(depth, y + row_d + MARGIN)
    fixed = [e for e in prj.equipment if e.position is not None]
    x0 = max((e.box()[1][0] for e in fixed), default=0.0) + (std.equip_spacing if fixed else 0.0)
    from . import rack as rackmod
    if rackmod.wanted(prj):
        y0 = prj.rack.y_center + rackmod.lane_half(prj, std.equip_clearance) + std.equip_spacing + 2000.0
    else:
        y0 = -depth / 2
    x0, y0 = _snap(x0, p), _snap(y0, p)
    for lid, pos in layouts.items():
        for e in by[lid]:
            cx, cy = pos[e.id]
            e.position = (_snap(x0 + cx, p), _snap(y0 + cy, p))
    prj.tower = {"x0": x0, "x1": x0 + Wt, "y0": y0, "y1": y0 + depth, "levels": sorted(by, key=lambda k: lv[k].elevation)}
    _build(prj, std, lv)


def _axis_points(a, b, bay):
    n = max(1, math.ceil((b - a - COL) / bay))
    return [a + COL / 2 + (b - a - COL) * k / n for k in range(n + 1)]


def _build(prj: Project, std, lv):
    T = prj.tower
    X0, X1, Y0, Y1 = T["x0"], T["x1"], T["y0"], T["y1"]
    used = [lv[k] for k in T["levels"]]
    top_used = max(l.elevation for l in used)
    # every defined deck up to the highest one in use is built (a deck without equipment is still a floor)
    decks_z = sorted({_snap(l.elevation, prj.grid_pitch) for l in lv.values() if l.elevation <= top_used})
    xs, ys = _axis_points(X0, X1, prj.tower_bay), _axis_points(Y0, Y1, prj.tower_bay)
    perim = [(x, ys[0]) for x in xs] + [(x, ys[-1]) for x in xs] + [(xs[0], y) for y in ys[1:-1]] + [(xs[-1], y) for y in ys[1:-1]]
    names = {_snap(l.elevation, prj.grid_pitch): (l.name or l.id) for l in lv.values()}
    out, prev = [], 0.0
    t = 40.0
    for k, z in enumerate(decks_z):
        pid = f"DK-{k + 1:02d}"
        cols = [{"id": f"{pid}-C{j + 1}", "lo": [cx - COL / 2, cy - COL / 2, prev], "hi": [cx + COL / 2, cy + COL / 2, z - DECK_T - BEAM_D]} for j, (cx, cy) in enumerate(perim)]
        bz0, bz1 = z - DECK_T - BEAM_D, z - DECK_T
        beams = [{"id": f"{pid}-B{j + 1}", "lo": lo, "hi": hi} for j, (lo, hi) in enumerate((
            ([X0, Y0, bz0], [X1, Y0 + COL, bz1]), ([X0, Y1 - COL, bz0], [X1, Y1, bz1]),
            ([X0, Y0, bz0], [X0 + COL, Y1, bz1]), ([X1 - COL, Y0, bz0], [X1, Y1, bz1])))]
        rails = [[[X0, Y0 - t, z], [X1, Y0, z + RAIL_H]], [[X0, Y1, z], [X1, Y1 + t, z + RAIL_H]],
                 [[X0 - t, Y0, z], [X0, Y1, z + RAIL_H]], [[X1, Y0, z], [X1 + t, Y1, z + RAIL_H]]]
        rise = z - prev
        run = rise / math.tan(math.radians(std.stair_angle_deg))
        sx0 = X0 + 1000.0
        access = {"type": "stair", "side": "+y", "lo": [sx0, Y1 + t, prev], "hi": [sx0 + STAIR_W, Y1 + t + run, z], "height": rise, "width": STAIR_W}
        area = (X1 - X0) * (Y1 - Y0) / 1e6
        perim_m = 2 * ((X1 - X0) + (Y1 - Y0)) / 1000
        weight = area * 45.0 + perim_m * 12.0 + (rise / 1000.0) * 60.0
        out.append({"id": pid, "kind": "level_deck", "level": names.get(z, pid), "deck": [[X0, Y0, z - DECK_T], [X1, Y1, z]], "el_mm": z, "columns": cols, "beams": beams, "rails": rails,
                    "access": access, "over_rack": False, "area_m2": round(area, 2), "rail_m": round(perim_m, 1), "weight_kg": round(weight, 0), "serves": []})
        prev = z
    prj.level_decks = out


def obstacles(prj: Project):
    """(name, lo, hi) solids the router must avoid: columns, deck beams and stairs (the deck plate is crossed by pipes through openings)."""
    out = []
    for d in prj.level_decks:
        for c in d["columns"]:
            out.append((c["id"], tuple(c["lo"]), tuple(c["hi"])))
        for b in d["beams"]:
            out.append((b["id"], tuple(b["lo"]), tuple(b["hi"])))
        a = d["access"]
        out.append((f"{d['id']}-STAIR", tuple(a["lo"]), tuple(a["hi"])))
    return out


def members(prj: Project):
    out = []
    for d in prj.level_decks:
        out.append((f"{d['id']}-DECK", tuple(d["deck"][0]), tuple(d["deck"][1])))
        for c in d["columns"]:
            out.append((c["id"], tuple(c["lo"]), tuple(c["hi"])))
        for b in d["beams"]:
            out.append((b["id"], tuple(b["lo"]), tuple(b["hi"])))
        for k, (lo, hi) in enumerate(d["rails"]):
            out.append((f"{d['id']}-RAIL{k + 1}", tuple(lo), tuple(hi)))
        a = d["access"]
        out.append((f"{d['id']}-STAIR", tuple(a["lo"]), tuple(a["hi"])))
    return out


def _inside(d, x, y, m=0.0):
    (x0, y0, _), (x1, y1, _) = d["deck"]
    return x0 - m <= x <= x1 + m and y0 - m <= y <= y1 + m


def openings(prj: Project, routes: dict) -> list[dict]:
    """Floor openings: each pipe that crosses a deck plane inside the deck plan, and each equipment item that passes through the deck above its own."""
    rows = []
    decks = _decks_sorted(prj)
    for ln in prj.lines:
        rt = routes.get(ln.id)
        if rt is None or rt.status != "routed":
            continue
        r = prj.dims(ln).rc
        for a, b in zip(rt.points, rt.points[1:]):
            if abs(a[0] - b[0]) > 1 or abs(a[1] - b[1]) > 1:
                continue
            lo, hi = sorted((a[2], b[2]))
            for d in decks:
                z = d["el_mm"]
                if lo < z - DECK_T and hi > z and _inside(d, a[0], a[1]):
                    rows.append({"deck": d["id"], "el_mm": z, "item": ln.id, "kind": "pipe", "x": round(a[0]), "y": round(a[1]), "size_mm": round(2 * r + 200)})
    for e in prj.equipment:
        if e.position is None:
            continue
        (lo, hi) = e.box()
        for d in decks:
            z = d["el_mm"]
            if lo[2] < z - 1 and hi[2] > z + 1 and abs(lo[2] - z) > 1 and _inside(d, e.position[0], e.position[1]):
                rows.append({"deck": d["id"], "el_mm": z, "item": e.id, "kind": "equipment", "x": round(e.position[0]), "y": round(e.position[1]),
                             "size_mm": round(max(e.size[0], e.size[1]) + 400)})
    return rows


def check(prj: Project, routes: dict, std) -> list[QCItem]:
    items: list[QCItem] = []

    def add(chk, sev, subj, msg, at=None):
        items.append(QCItem(check=chk, severity=sev, subject=subj, message=msg, at=None if at is None else tuple(round(v, 1) for v in at), key=f"{chk}|{subj}|{msg}"))
    if not (prj.levels or prj.level_decks):
        return items
    lv = level_map(prj)
    for e in prj.equipment:
        if e.level and e.level not in lv:
            add("levels", "error", e.id, f"equipment is on level {e.level!r} which is not defined (or is at grade)")
    placed = {d["el_mm"]: d for d in prj.level_decks}
    for e in prj.equipment:
        z = elevation_of(prj, e)
        if z is not None and e.elevation is not None and abs(e.elevation - z) > 1:
            add("levels", "error", e.id, f"base elevation {e.elevation:.0f} differs from level {e.level} deck top {z:.0f}")
        if z is not None and z not in placed:
            add("levels", "warning", e.id, f"no deck built for level {e.level} (EL {z:.0f})")
    for o in openings(prj, routes):
        if o["kind"] == "equipment":
            add("levels", "warning", o["item"], f"equipment passes through deck {o['deck']} (EL {o['el_mm']:.0f}): a {o['size_mm']} mm opening and a vessel support / skirt detail are needed", (o["x"], o["y"], o["el_mm"]))
    # pipe runs inside a deck slab or its beams
    for ln in prj.lines:
        rt = routes.get(ln.id)
        if rt is None or rt.status != "routed":
            continue
        r = prj.dims(ln).rc
        hits = set()
        for a, b in zip(rt.points, rt.points[1:]):
            if abs(a[2] - b[2]) > 1:
                continue
            for d in prj.level_decks:
                z = d["el_mm"]
                if z - DECK_T - BEAM_D - r < a[2] < z + r and (_inside(d, a[0], a[1]) or _inside(d, b[0], b[1])):
                    hits.add(d["id"])
        if hits:
            add("levels", "warning", ln.id, f"horizontal run inside the slab / beam depth of deck {', '.join(sorted(hits))} - re-route or raise / lower the line")
    # vertical clearance under the deck above
    decks_z = sorted(placed)
    for e in prj.equipment:
        if e.position is None:
            continue
        lo, hi = e.box()
        above = [z for z in decks_z if z > lo[2] + 1 and z > hi[2] - 1]
        if above and elevation_of(prj, e) is not None and above[0] - DECK_T - BEAM_D - hi[2] < 300.0 and above[0] - DECK_T - BEAM_D - hi[2] > -1:
            add("levels", "warning", e.id, f"only {above[0] - DECK_T - BEAM_D - hi[2]:.0f} mm between the top of the equipment and the deck framing above (EL {above[0]:.0f})")
    # equipment stand-off from the deck edge
    for e in prj.equipment:
        z = elevation_of(prj, e)
        d = placed.get(z) if z is not None else None
        if d is not None and e.position is not None:
            lo, hi = e.box()
            (x0, y0, _), (x1, y1, _) = d["deck"]
            if lo[0] < x0 + 600 or hi[0] > x1 - 600 or lo[1] < y0 + 600 or hi[1] > y1 - 600:
                add("levels", "warning", e.id, f"equipment is closer than 600 mm to the edge of deck {d['id']}")
    return items


def steel_rows(prj: Project, std) -> list[dict]:
    """Steel design rows for the decks: deck beams per storey, and each column length carries every deck above it."""
    from .design.steel import design_beam, design_column, mass_per_m
    rows = []
    decks = _decks_sorted(prj)
    q = (std.platform_live_load_kpa + std.platform_dead_load_kpa) * 1e-3
    eq_n = {}
    for e in prj.equipment:
        z = elevation_of(prj, e)
        if z is not None:
            eq_n[z] = eq_n.get(z, 0.0) + 5.0 * (e.size[0] * e.size[1] * e.size[2] / 1e9) * 1000.0 * 9.81 * 0.35   # operating weight: 35 % of the envelope as water (PLACEHOLDER)
    loads = []
    for d in decks:
        (x0, y0, z0), (x1, y1, z1) = d["deck"]
        short, long_ = sorted((x1 - x0, y1 - y0))
        spacing = min(1000.0, long_ / 2)
        eqw = eq_n.get(d["el_mm"], 0.0) / max((x1 - x0) * (y1 - y0), 1.0)           # equipment weight as an extra uniform load (N/mm2)
        w = (q + eqw) * spacing
        name, u, gov, RA, RB = design_beam(short, [], std, w=w)
        nb = max(2, int(math.ceil(long_ / spacing)) + 1)
        rows.append({"member": f"{d['id']}-DECK", "kind": "tower deck beams", "section": name or "NONE", "length_mm": short, "util": round(u, 2), "governing": gov,
                     "load_kN": round((q + eqw) * short * long_ / 1000, 1), "mass_kg": round(nb * mass_per_m(name) * short / 1000, 1) if name else 0.0, "count": nb})
        loads.append((q + eqw) * short * long_)
    for k, d in enumerate(decks):
        ncol = max(len(d["columns"]), 1)
        above = sum(loads[k:])
        Nc = above / ncol * 1.15                                                                   # 15 % for framing, rails, stairs
        for c in d["columns"]:
            H = c["hi"][2] - c["lo"][2] + BEAM_D
            name, u = design_column(Nc, 0.005 * Nc + std.platform_horizontal_kn * 1000.0 * (len(decks) - k) / ncol, H, 2.0, std)
            rows.append({"member": c["id"], "kind": "tower column", "section": name or "NONE", "length_mm": round(H), "util": round(u, 2), "governing": "axial + bending",
                         "load_kN": round(Nc / 1000, 1), "mass_kg": round(mass_per_m(name) * H / 1000, 1) if name else 0.0, "count": 1})
    return rows


# ------------------------------------------------------------------ automatic level assignment (process logic)
UTILITY = {"RELIEF", "VENT", "GAS", "N", "WS", "WDM", "FL", "AC", "A", "IA", "PA", "CW", "CWS", "CWR", "LS", "MS", "SC", "DR", "VT", "FW", "FG"}
GRADE_KINDS = {"pump", "tank"}                    # always at grade (rotating / very heavy / ground-supported)
MIN_DECK_GAP = 4500.0
HEADROOM_UNDER_DECK = 2500.0                      # clear height under the framing for the equipment standing below, plus access


def auto_assign(prj: Project, max_decks: int = 4):
    """Choose the decks and the deck of every item that has no `level` yet, from the flow sheet:
    * pumps and tanks stand at grade; so does everything with no gravity link;
    * a line that joins two items WITHOUT a pump in between (process service, not utility / vent) is a gravity link: the sending item must stand above the receiver -
      items are ranked by the longest chain of gravity links below them (rank 0 = no gravity receiver below = grade);
    * deck k is high enough to leave the headroom under it for the tallest item standing on the deck below.
    Items with `level` or a fixed `elevation` are left as given. Loops (recycles) are cut at the back edge. Assumes the P&ID line direction is the flow direction.
    The result is a PROCESS-BASED first arrangement, not a validated design: NPSH, relief, drainage falls, maintenance cranes and the layout of the real unit still need the engineer."""
    from .model import split_ref
    eqs = {e.id: e for e in prj.equipment}
    free = [e for e in prj.equipment if e.level is None and e.elevation is None and e.position is None]
    if not free or prj.levels:
        return
    fid = {e.id for e in free}
    out: dict[str, set] = {i: set() for i in fid}
    why: dict[tuple, str] = {}
    for ln in prj.lines:
        a, b = split_ref(ln.from_)[0], (split_ref(ln.to)[0] if not ln.to.startswith("@") else None)
        if a not in eqs or b not in eqs or a == b:
            continue
        if (ln.service or "").upper() in UTILITY:
            continue
        if eqs[a].kind == "pump" or eqs[b].kind == "pump":
            continue                                           # pumped: the pump decides the head, not the elevation
        if a in fid and b in fid:
            out[a].add(b)
            why[(a, b)] = ln.id
    # cut loops (DFS back edges), then rank = longest path of gravity links below the item
    state, rank = {}, {}

    def visit(n):
        state[n] = 1
        for m in sorted(out[n]):
            if state.get(m) == 1:
                out[n].discard(m)
            elif state.get(m) is None:
                visit(m)
        state[n] = 2
    for n in sorted(fid):
        if state.get(n) is None:
            visit(n)

    def r(n):
        if n not in rank:
            rank[n] = 0 if not out[n] else 1 + max(r(m) for m in out[n])
        return rank[n]
    for n in fid:
        r(n)
    for e in free:
        if e.kind in GRADE_KINDS:
            rank[e.id] = 0
    top = min(max(rank.values(), default=0), max_decks)
    if top == 0:
        return
    h = lambda i: eqs[i].size[2] if eqs[i].size else 3000.0     # sizes may still be unset (templates run after): fall back to a typical height
    elev, base_of = {0: 0.0}, {}
    for k in range(1, top + 1):
        below = [i for i in fid if min(rank[i], top) == k - 1]
        need = max([h(i) for i in below], default=0.0) + HEADROOM_UNDER_DECK
        elev[k] = elev[k - 1] + max(MIN_DECK_GAP, math.ceil(need / 500.0) * 500.0)
    prj.levels = [Level(id=f"L{k}", elevation=elev[k], name=f"Deck {k}") for k in range(1, top + 1)]
    prj.level_basis = []
    for e in free:
        k = min(rank[e.id], top)
        if k > 0:
            e.level = f"L{k}"
        recv = sorted(out[e.id])
        why_ = (f"feeds {', '.join(recv)} by gravity (line {', '.join(why[(e.id, m)] for m in recv[:3])}) - stands above them" if recv else
                ("pump / tank: at grade" if e.kind in GRADE_KINDS else "no gravity receiver below it: at grade"))
        prj.level_basis.append({"item": e.id, "level": e.level or "grade", "elevation_mm": elev[k] if k else 0.0, "rank": rank[e.id], "basis": why_})
    prj.notes = list(prj.notes) + [f"levels derived from the flow sheet (gravity links, pumps at grade): {top} deck(s) at EL " + ", ".join(f"{elev[k]:.0f}" for k in range(1, top + 1))
                                    + " - process-based first arrangement, to be confirmed by the process / piping engineer"]
