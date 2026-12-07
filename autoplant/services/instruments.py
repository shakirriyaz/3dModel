"""Field instruments: derived from the equipment and the lines by rules (a P&ID rarely carries them), placed on the real pipe / vessel geometry where a person can
reach them, with straight-run rules for flow elements, junction boxes at grade and an instrument index.

Per rule:  pump        PT suction, PT + PI discharge, FT on the discharge line, vibration switch XS on the body
           vessel      LT + LG (level, side nozzles at 20 % / 80 % of the height), PT (top), TT (shell)           column: three TT, PT top, DPT
           exchanger   TI on every connected line near the nozzle
           line        FV (control valve positioner) for 'control' valves; PSV tag for relief lines; FT when the line has a flow and no pump flow element
Not modelled: loop diagrams, impulse-line routing and slope, orifice-plate bore calculation, analyser houses, fire & gas detectors, SIS architecture."""
from __future__ import annotations
import math
from .common import Space, box, ov

BODY = 150.0                 # transmitter body half-size (mm)
STRAIGHT_UP_D, STRAIGHT_DOWN_D = 10.0, 5.0      # flow element straight run, in pipe diameters (orifice, beta 0.5-0.7, after a single 90 degree bend)
JB_RADIUS = 18000.0          # instruments within this plan distance share a junction box
STEP = 250.0

LETTER = {"PT": "pressure transmitter", "PI": "pressure gauge", "TT": "temperature transmitter", "TI": "thermometer", "FT": "flow transmitter (orifice)",
          "LT": "level transmitter", "LG": "level gauge", "DPT": "differential pressure transmitter", "XS": "vibration switch", "FV": "control valve positioner", "PSV": "pressure safety valve"}
ELECTRICAL = {"PT", "TT", "FT", "LT", "DPT", "XS", "FV"}       # these need a cable; gauges and PSVs do not


def _sample(points, step=STEP):
    """[(point, direction unit, seg index, dist to seg start, dist to seg end)] along the polyline."""
    out = []
    for i, (a, b) in enumerate(zip(points, points[1:])):
        L = math.dist(a, b)
        if L < 1e-6:
            continue
        u = [(b[k] - a[k]) / L for k in range(3)]
        n = max(1, int(L // step))
        for j in range(n + 1):
            t = min(L, j * L / n)
            out.append(([a[k] + u[k] * t for k in range(3)], u, i, t, L - t))
    return out


def _bend_free(points, i, t, L_after, up_need, down_need):
    """Straight pipe available upstream and downstream of position t on segment i (summing collinear segments is not needed: the router merges them)."""
    return t >= up_need and L_after >= down_need


def _mount(space: Space, p, u, rc, ignore):
    """First clear body position round the pipe at p: above, then either side.  Returns (centre, box, side) or None."""
    ups = [(0, 0, 1)]
    if abs(u[2]) < 0.9:
        h = (-u[1], u[0], 0.0)
        ups += [h, (-h[0], -h[1], 0.0)]
    else:
        ups += [(1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0)]
    for d in ups:
        c = [p[k] + d[k] * (rc + 80.0 + BODY) for k in range(3)]
        b = box((c[0] - BODY, c[1] - BODY, c[2] - BODY), (c[0] + BODY, c[1] + BODY, c[2] + BODY))
        if space.clear(b, 40.0, ignore=ignore):
            return c, b, d
    return None


def _access(prj, std, c):
    """grade (reachable from the ground) | platform (reachable from a deck) | none."""
    from .. import levels as _lv
    if c[2] - BODY - _lv.floor_z(prj, c) <= std.max_operable_height_mm:
        return "grade"
    for pl in list(prj.platforms) + list(prj.level_decks):
        (x0, y0, z0), (x1, y1, z1) = pl["deck"]
        if x0 - 600 <= c[0] <= x1 + 600 and y0 - 600 <= c[1] <= y1 + 600 and 0 <= c[2] - z1 <= std.max_operable_height_mm:
            return "platform"
    return "none"


def _place_on_line(prj, routes, std, space, ln, rule, near=None, straight=False):
    """Choose the position on a line.  rule: 'near_end' (within 3 m of the given end point `near`), 'flow' (straight-run rules), 'any'."""
    rt = routes.get(ln.id)
    if rt is None or rt.status != "routed":
        return None
    dm = prj.dims(ln)
    D = dm.od
    pts = rt.points
    valves = [v[1] for v in rt.valve_positions]
    cands = []
    levels = [(STRAIGHT_UP_D, STRAIGHT_DOWN_D, "")] + ([(5.0, 3.0, "flow conditioner (straightening vanes) fitted: 5 D / 3 D straight run"),
                                                              (3.0, 2.0, "in-line magnetic / Coriolis meter instead of an orifice (3 D / 2 D) - the line is too short for an orifice run")] if straight else [])
    for p, u, i, t, rest in _sample(pts):
        if near is not None and math.dist(p, near) > 3000.0:
            continue
        if any(math.dist(p, v) < 400.0 for v in valves):
            continue
        lvl = next((k for k, (u_, d_, _) in enumerate(levels) if t >= u_ * D and rest >= d_ * D), None) if straight else 0
        ok_straight = lvl is not None
        m = _mount(space, p, u, dm.rc, ignore=(f"line {ln.id}",))
        if m is None:
            continue
        acc = _access(prj, std, m[0])
        cands.append(({"grade": 0, "platform": 1, "none": 2}[acc], (lvl if lvl is not None else 9), abs(p[2]), p, m, acc, ok_straight, levels[lvl][2] if lvl is not None else ""))
    if not cands:
        return None
    if straight:                                                    # straight run first (it is a metering requirement), then reachability
        cands.sort(key=lambda c: (c[1], c[0], c[2]))
    else:
        cands.sort(key=lambda c: (c[0], c[2]))
    c = cands[0]
    return {"p": c[3], "centre": c[4][0], "body": c[4][1], "access": c[5], "straight_ok": c[6], "remote": False, "extra_note": c[7]}


def _tag_number(ln_or_eq):
    s = ln_or_eq.id.split("-")[-1]
    return "".join(ch for ch in s if ch.isalnum())


def generate(prj, routes, std, space: Space) -> list[dict]:
    inst: list[dict] = []
    used: dict[str, int] = {}

    def tag(kind, owner):
        base = f"{kind}-{_tag_number(owner)}"
        n = used.get(base, 0)
        used[base] = n + 1
        return base if n == 0 else base + "ABCDEFGH"[min(n, 7)]

    def add(kind, owner, owner_id, line, placed, note="", service=""):
        if placed is None:
            inst.append({"tag": tag(kind, owner), "type": kind, "desc": LETTER[kind], "owner": owner_id, "line": line, "pos": None, "access": "none", "electrical": kind in ELECTRICAL,
                         "straight_ok": True, "note": "no clear position near the pipe / equipment" + (f"; {note}" if note else "")})
            return
        inst.append({"tag": tag(kind, owner), "type": kind, "desc": LETTER[kind], "owner": owner_id, "line": line, "pos": [round(v, 1) for v in placed["centre"]],
                     "tap": [round(v, 1) for v in placed["p"]], "body": [[round(v, 1) for v in placed["body"][0]], [round(v, 1) for v in placed["body"][1]]],
                     "access": placed["access"], "electrical": kind in ELECTRICAL, "straight_ok": placed["straight_ok"],
                     "note": note + ("; mounted at reach height, impulse line / thermowell head to the tap above" if placed.get("remote") else "") + (("; " + placed["extra_note"]) if placed.get("extra_note") else ""), "service": service})
        space.add(f"instrument {inst[-1]['tag']}", placed["body"])

    lines = {l.id: l for l in prj.lines}

    def nozzle_of(ref):
        e = prj.eq(ref.split(".")[0])
        nz = next((n for n in e.nozzles if n.id == ref.split(".", 1)[1]), None) if "." in ref else None
        return e, (e.nozzle_pos(nz) if nz is not None and nz.offset is not None else None)

    for e in prj.equipment:
        (x0, y0, z0), (x1, y1, z1) = e.box()
        if e.kind == "pump":
            for ln in prj.lines:
                if ln.to.startswith(e.id + ".") or ln.to == e.id:
                    _, np_ = nozzle_of(ln.to) if ln.to.startswith(e.id) else (e, None)
                    add("PT", ln, ln.id and e.id, ln.id, _place_on_line(prj, routes, std, space, ln, "near_end", near=np_), "suction pressure", ln.service)
                if ln.from_.startswith(e.id + ".") or ln.from_ == e.id:
                    _, np_ = nozzle_of(ln.from_) if ln.from_.startswith(e.id) else (e, None)
                    add("PT", ln, e.id, ln.id, _place_on_line(prj, routes, std, space, ln, "near_end", near=np_), "discharge pressure", ln.service)
                    add("PI", ln, e.id, ln.id, _place_on_line(prj, routes, std, space, ln, "near_end", near=np_), "local discharge gauge", ln.service)
                    add("FT", ln, e.id, ln.id, _place_on_line(prj, routes, std, space, ln, "flow", straight=True), "discharge flow", ln.service)
            c = ((x0 + x1) / 2, (y0 + y1) / 2, z1 + 50.0)
            b = box((c[0] - 100, c[1] - 100, c[2] - 100), (c[0] + 100, c[1] + 100, c[2] + 100))
            add("XS", e, e.id, "", {"p": c, "centre": c, "body": b, "access": "grade", "straight_ok": True}, "bearing housing vibration")
        elif e.kind in ("vessel_vertical", "vessel_horizontal", "column", "tank", "generic"):
            cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
            R = max(x1 - x0, y1 - y0) / 2
            H = z1 - z0
            vertical = e.kind in ("vessel_vertical", "column", "tank")

            def shell(zf, ang_deg, kind, note):
                a = math.radians(ang_deg)
                remote = []
                zc = (z0 + z1) / 2
                for da in (0, 25, -25, 50, -50, 75, -75, 100, -100, 125, -125, 150, -150):       # rotate round the shell until the position is clear
                    aa = a + math.radians(da)
                    ca, sa = math.cos(aa), math.sin(aa)
                    if vertical:
                        p = (cx + ca * R, cy + sa * R, z0 + H * zf)
                        n = (ca, sa, 0.0)
                    elif e.size[0] >= e.size[1]:
                        Rh = min(e.size[1], e.size[2]) / 2
                        p = (x0 + (x1 - x0) * zf, cy + ca * Rh, zc + sa * Rh)
                        n = (0.0, ca, sa)
                    else:
                        Rh = min(e.size[0], e.size[2]) / 2
                        p = (cx + ca * Rh, y0 + (y1 - y0) * zf, zc + sa * Rh)
                        n = (ca, 0.0, sa)
                    c = (p[0] + n[0] * (BODY + 80), p[1] + n[1] * (BODY + 80), p[2] + n[2] * (BODY + 80))
                    from .. import levels as _lv
                    fz_ = _lv.floor_z(prj, c)
                    if kind in ("PT", "TT", "LT", "DPT", "LG") and c[2] - BODY - fz_ > std.max_operable_height_mm:
                        c = (c[0], c[1], fz_ + std.max_operable_height_mm - BODY - 100.0)             # transmitter / gauge at reach height, impulse line or thermowell head to the tap above
                        remote.append(kind)
                    b = box((c[0] - BODY, c[1] - BODY, c[2] - BODY), (c[0] + BODY, c[1] + BODY, c[2] + BODY))
                    if space.clear(b, 40.0, ignore=(f"equipment {e.id}",)):
                        return {"p": p, "centre": c, "body": b, "access": _access(prj, std, c), "straight_ok": True, "remote": bool(remote)}
                return None
            add("LT", e, e.id, "", shell(0.20, 90 if vertical else 0, "LT", ""), "level, lower tap 20 % of height")
            add("LG", e, e.id, "", shell(0.35 if vertical else 0.30, 90 if vertical else 0, "LG", ""), "level gauge, same nozzles")
            add("PT", e, e.id, "", shell(0.85 if vertical else 0.5, 270 if vertical else 90, "PT", ""), "vessel pressure")
            if e.kind == "column":
                for k, zf in enumerate((0.25, 0.5, 0.75)):
                    add("TT", e, e.id, "", shell(zf, 0 + 40 * k, "TT", ""), f"tray temperature {k + 1}")
                add("DPT", e, e.id, "", shell(0.4, 180, "DPT", ""), "column differential pressure")
            else:
                add("TT", e, e.id, "", shell(0.5, 0 if vertical else 180, "TT", ""), "shell temperature")
        elif e.kind == "exchanger":
            for ln in prj.lines:
                for ref in (ln.from_, ln.to):
                    if ref.startswith(e.id + "."):
                        _, np_ = nozzle_of(ref)
                        add("TI", ln, e.id, ln.id, _place_on_line(prj, routes, std, space, ln, "near_end", near=np_), "nozzle temperature", ln.service)
    for ln in prj.lines:
        rt = routes.get(ln.id)
        if rt is None or rt.status != "routed":
            continue
        for v, pos in rt.valve_positions:
            if v == "control":
                c = [pos[k] + (0, 0, 1)[k] * (prj.dims(ln).rc + 250.0) for k in range(3)]
                b = box((c[0] - BODY, c[1] - BODY, c[2] - BODY), (c[0] + BODY, c[1] + BODY, c[2] + BODY))
                ok = space.clear(b, 40.0, ignore=(f"line {ln.id}",))
                add("FV", ln, ln.id, ln.id, {"p": pos, "centre": c, "body": b, "access": _access(prj, std, c), "straight_ok": True} if ok else None, "control valve positioner", ln.service)
        if ln.relief:
            for v, pos in rt.valve_positions:
                if v in ("psv", "relief", "prv"):
                    c = list(pos)
                    add("PSV", ln, ln.id, ln.id, {"p": pos, "centre": c, "body": box((c[0] - 100, c[1] - 100, c[2]), (c[0] + 100, c[1] + 100, c[2] + 300)), "access": _access(prj, std, c), "straight_ok": True}, "set pressure from the relief data", ln.service)
    return inst


def junction_boxes(prj, space: Space, inst: list[dict], building: dict) -> list[dict]:
    """Greedy clustering of the electrical instruments by plan distance; one junction box at grade (Ex e) near each cluster centre."""
    pending = sorted([i for i in inst if i["electrical"] and i["pos"]], key=lambda i: (i["pos"][0], i["pos"][1]))
    boxes = []
    while pending:
        seed = pending[0]
        group = [i for i in pending if math.dist(i["pos"][:2], seed["pos"][:2]) <= JB_RADIUS]
        for i in group:
            pending.remove(i)
        cx = sum(i["pos"][0] for i in group) / len(group)
        cy = sum(i["pos"][1] for i in group) / len(group)
        placed = None
        for r in range(0, 40):                                   # spiral of free spots, 1 m grid, on a pedestal
            for dx, dy in sorted({(a, b) for a in range(-r, r + 1) for b in range(-r, r + 1) if max(abs(a), abs(b)) == r}):
                x, y = round(cx / 1000) * 1000 + dx * 1000.0, round(cy / 1000) * 1000 + dy * 1000.0
                b = box((x - 300, y - 150, 0.0), (x + 300, y + 150, 1500.0))
                if space.clear(b, 300.0):
                    placed = (x, y, b)
                    break
            if placed:
                break
        n = len(boxes) + 1
        jb = {"id": f"JB-{n:02d}", "pos": [placed[0], placed[1], 1000.0] if placed else [cx, cy, 1000.0], "ok": placed is not None, "instruments": [i["tag"] for i in group],
              "pairs": len(group), "ex": "Ex e", "body": [list(placed[2][0]), list(placed[2][1])] if placed else None,
              "multicable_pairs": next(p for p in (6, 12, 24, 36, 48) if p >= len(group) * 1.2) if len(group) * 1.2 <= 48 else 48}
        if placed:
            space.add(jb["id"], placed[2])
        boxes.append(jb)
        for i in group:
            i["jb"] = jb["id"]
    return boxes


def check(prj, routes, std, svc) -> list:
    from ..model import QCItem
    items = []

    def add(sev, subj, msg, at=None):
        items.append(QCItem(check="instruments", severity=sev, subject=subj, message=msg, at=at, key=f"instruments|{subj}|{msg}"))
    for i in svc.get("instruments", []):
        if i["pos"] is None:
            add("warning", i["tag"], f"{i['tag']} ({i['desc']}) on {i['owner']}: {i['note']}")
            continue
        if i["type"] == "FT" and not i["straight_ok"]:
            add("warning", i["tag"], f"{i['tag']}: no position with {STRAIGHT_UP_D:g} D upstream / {STRAIGHT_DOWN_D:g} D downstream straight pipe on {i['line']} - metering accuracy not assured (use a straightener or re-route)")
        if i["access"] == "none" and i["type"] != "PSV":
            add("warning", i["tag"], f"{i['tag']} ({i['desc']}) at EL {i['pos'][2]:.0f} is not reachable from grade or a platform")
    for jb in svc.get("junction_boxes", []):
        if not jb["ok"]:
            add("warning", jb["id"], f"{jb['id']}: no clear spot at grade near its instruments")
    return items
