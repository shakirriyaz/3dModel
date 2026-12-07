"""Pipework design rules that are not geometry-of-routing: vents and drains, valve stem orientation / access / operability, pump suction straight length,
maintenance clearances around pumps and exchangers, line slope realised by the supports.

Everything here is a deterministic post-processing of the routed model (it does not change the routes): `finalize` fills `Route.vents_drains`,
`Route.valve_stems` and the support shims; `check` returns the QC items. All dimensions are placeholder design rules (`standards.py`)."""
from __future__ import annotations
import math
from .model import Project, QCItem, Route
from .standards import Profile
from . import supports as sup, rack as rackmod
from .design import hydraulics as hy
from .drawing.spools import point_at

NO_HANDWHEEL = {"check", "relief"}


def _unit(a, b):
    d = [b[i] - a[i] for i in range(3)]
    n = math.sqrt(sum(x * x for x in d))
    return [x / n for x in d] if n > 0 else [0, 0, 0]


def _vd_nps(std: Profile, nps: float) -> float:
    return std.vent_drain_nps_small if nps <= 6 else (1.0 if nps <= 14 else 1.5)


def high_low_points(pts) -> list[dict]:
    """Interior horizontal runs (at one elevation) between two vertical legs that are higher / lower than both neighbours."""
    runs = []                                       # [z, i0, i1] of consecutive horizontal legs
    i = 0
    n = len(pts) - 1
    legs = [(pts[k], pts[k + 1]) for k in range(n)]
    vert = [abs(b[2] - a[2]) > 1e-6 for a, b in legs]
    while i < n:
        if vert[i]:
            runs.append(("v", i, i, pts[i + 1][2] - pts[i][2]))
            i += 1
            continue
        j = i
        while j + 1 < n and not vert[j + 1]:
            j += 1
        runs.append(("h", i, j, pts[i][2]))
        i = j + 1
    out = []
    for k in range(1, len(runs) - 1):
        kind, i0, i1, z = runs[k]
        if kind != "h":
            continue
        before, after = runs[k - 1], runs[k + 1]
        if before[0] != "v" or after[0] != "v":
            continue
        up_in, down_out = before[3] > 0, after[3] < 0
        down_in, up_out = before[3] < 0, after[3] > 0
        if up_in and down_out:
            out.append({"kind": "high", "i0": i0, "i1": i1, "z": z})
        elif down_in and up_out:
            out.append({"kind": "low", "i0": i0, "i1": i1, "z": z})
    return out


def _vents_drains(prj: Project, rt: Route, ln, std: Profile) -> list[dict]:
    if rt.status != "routed" or len(rt.points) < 4:
        return []
    from .drawing.spools import _cum
    cum = _cum(rt.points)
    liquid = hy.phase(ln.service) == "liquid"
    out = []
    for hp in high_low_points(rt.points):
        if hp["kind"] == "high" and not liquid:
            continue                                  # gas lines: no vent at the high point (drains at the low points only)
        legs = range(hp["i0"], hp["i1"] + 1)
        best = max(legs, key=lambda k: cum[k + 1] - cum[k])
        length = cum[best + 1] - cum[best]
        s = (cum[best] + cum[best + 1]) / 2
        p = point_at(rt.points, cum, s)
        r = prj.dims(ln).r
        out.append({"kind": "vent" if hp["kind"] == "high" else "drain", "s": round(s, 1), "pos": [round(v, 1) for v in p],
                    "nps": _vd_nps(std, ln.nps), "tap_z": round(p[2] + (r if hp["kind"] == "high" else -r), 1),
                    "leg_mm": round(length, 1), "fits": length >= std.min_vent_drain_leg_mm})
    return out


def _stem_candidates(axis_dir):
    cands = ["up"]
    if abs(axis_dir[2]) > 0.9:                      # vertical pipe: stem sideways only
        return ["+x", "-x", "+y", "-y"]
    for name, v in (("+y", (0, 1, 0)), ("-y", (0, -1, 0)), ("+x", (1, 0, 0)), ("-x", (-1, 0, 0))):
        if abs(v[0] * axis_dir[0] + v[1] * axis_dir[1]) < 0.5:
            cands.append(name)
    return cands


def _envelope(pos, stem, nps, std: Profile):
    h = std.valve_stem_base_mm + std.valve_stem_per_nps_mm * nps
    w = std.handwheel_radius_base_mm + std.handwheel_radius_per_nps_mm * nps
    x, y, z = pos
    if stem == "up":
        return (x - w, y - w, z), (x + w, y + w, z + h)
    dx, dy = {"+x": (1, 0), "-x": (-1, 0), "+y": (0, 1), "-y": (0, -1)}[stem]
    lo = [x - w, y - w, z - w]
    hi = [x + w, y + w, z + w]
    if dx > 0:
        hi[0] = x + h
    elif dx < 0:
        lo[0] = x - h
    elif dy > 0:
        hi[1] = y + h
    else:
        lo[1] = y - h
    return tuple(lo), tuple(hi)


def _ov(a, b, margin=0.0):
    return all(a[0][k] < b[1][k] + margin and b[0][k] < a[1][k] + margin for k in range(3))


def _seg_box(a, b, r):
    return (tuple(min(a[k], b[k]) - r for k in range(3)), tuple(max(a[k], b[k]) + r for k in range(3)))


def _obstacles(prj: Project, routes: dict, skip_line: str | None):
    obs = [("equipment " + e.id, e.box()) for e in prj.equipment]
    obs += [("rack steel " + n, (lo, hi)) for n, lo, hi in rackmod.boxes(prj)]
    for ln in prj.lines:
        if ln.id == skip_line:
            continue
        rt = routes.get(ln.id)
        if rt is None or rt.status != "routed":
            continue
        r = prj.dims(ln).rc
        for a, b in zip(rt.points, rt.points[1:]):
            obs.append(("line " + ln.id, _seg_box(a, b, r)))
    return obs


def valve_stems(prj: Project, routes: dict, std: Profile) -> dict:
    """Choose the stem direction of every valve with a handwheel: first clear option of up, +y, -y, +x, -x. Returns {line: [(stem, clear, hit)]}."""
    out = {}
    obs_all = None
    for ln in prj.lines:
        rt = routes.get(ln.id)
        if rt is None or rt.status != "routed" or not rt.valve_positions:
            continue
        if obs_all is None:
            obs_all = _obstacles(prj, routes, None)
        res = []
        for vt, pos in rt.valve_positions:
            if vt in NO_HANDWHEEL:
                res.append(("up", True, ""))
                continue
            # pipe axis direction at the valve
            best = None
            leg = min(range(len(rt.points) - 1), key=lambda k: _dseg(pos, rt.points[k], rt.points[k + 1]))
            axis = _unit(rt.points[leg], rt.points[leg + 1])
            for stem in _stem_candidates(axis):
                env = _envelope(pos, stem, ln.nps, std)
                hit = next((nm for nm, bx in obs_all if not nm.endswith(" " + ln.id) and _ov(env, bx)), None)
                if hit is None:
                    best = (stem, True, "")
                    break
                if best is None:
                    best = (stem, False, hit)
            res.append(best)
        out[ln.id] = res
    return out


def _dseg(p, a, b):
    ab = [b[i] - a[i] for i in range(3)]
    ap = [p[i] - a[i] for i in range(3)]
    d = sum(x * x for x in ab)
    t = 0.0 if d == 0 else max(0.0, min(1.0, sum(ap[i] * ab[i] for i in range(3)) / d))
    q = [a[i] + t * ab[i] for i in range(3)]
    return math.dist(p, q)


def apply_slopes(prj: Project, routes: dict):
    """Support heights realise the fall: shim = -slope x horizontal distance from the line start (the pipe model itself stays orthogonal)."""
    by = {l.id: l for l in prj.lines}
    for s in prj.supports:
        ln = by.get(s.line)
        s.shim_mm = 0.0
        if ln is None or not ln.slope_pct or s.kind == "snubber":
            continue
        rt = routes.get(ln.id)
        if rt is None or rt.status != "routed":
            continue
        from .drawing.spools import _cum
        cum = _cum(rt.points)
        h = 0.0
        for k in range(len(rt.points) - 1):
            seg = cum[k + 1] - cum[k]
            hz = seg if abs(rt.points[k + 1][2] - rt.points[k][2]) < 1e-6 else 0.0
            if s.s >= cum[k + 1]:
                h += hz
            else:
                h += hz * max(0.0, (s.s - cum[k]) / seg) if seg > 0 else 0.0
                break
        s.shim_mm = round(-ln.slope_pct / 100.0 * h, 1)
        if s.mounting in ("stanchion", "sleeper"):
            s.height = round(max(s.height + s.shim_mm, 0.0), 1)
        tag = f"SLOPE {ln.slope_pct:g} %: support {'height' if s.mounting in ('stanchion', 'sleeper') else 'shim'} {s.shim_mm:+.0f} mm"
        s.note = (s.note + " | " if s.note and "SLOPE" not in s.note else "") + tag if "SLOPE" not in s.note else s.note


def finalize(prj: Project, routes: dict, std: Profile):
    stems = valve_stems(prj, routes, std)
    for ln in prj.lines:
        rt = routes.get(ln.id)
        if rt is None:
            continue
        rt.vents_drains = _vents_drains(prj, rt, ln, std)
        rt.valve_stems = [s[0] for s in stems.get(ln.id, [])]
    apply_slopes(prj, routes)
    return stems


def maintenance_boxes(e, std: Profile):
    """[(name, lo, hi, applies_to_connected_lines)] free-space volumes needed for maintenance."""
    (x0, y0, z0), (x1, y1, z1) = e.box()
    out = []
    if e.kind == "pump":
        out.append(("front clearance", (x0, y0 - std.pump_clearance_mm, z0), (x1, y0, z1), True))
        out.append(("lifting space", (x0, y0, z1), (x1, y1, z1 + std.pump_lift_clearance_mm), False))
    elif e.kind == "exchanger":
        L = (x1 - x0) * std.exchanger_pull_factor
        out.append(("tube bundle pull-out", (x1, y0 - 300, z0 - 300), (x1 + L, y1 + 300, z1 + 300), True))
    return out


def check(prj: Project, routes: dict, std: Profile, stems: dict | None = None) -> list[QCItem]:
    items: list[QCItem] = []

    def add(check_, sev, subj, msg, at=None):
        items.append(QCItem(check=check_, severity=sev, subject=subj, message=msg, at=None if at is None else tuple(round(v, 1) for v in at), key=f"{check_}|{subj}|{msg}"))
    by = {l.id: l for l in prj.lines}
    stems = stems if stems is not None else valve_stems(prj, routes, std)
    # vents and drains
    for ln in prj.lines:
        rt = routes.get(ln.id)
        if rt is None:
            continue
        for vd in rt.vents_drains:
            if not vd["fits"]:
                add("vent_drain", "warning", ln.id, f"{vd['kind']} at s={vd['s'] / 1000:.1f} m: the {'high' if vd['kind'] == 'vent' else 'low'}-point leg is only {vd['leg_mm']:.0f} mm "
                    f"(minimum {std.min_vent_drain_leg_mm:.0f} mm) - no room for the tapping", vd["pos"])
    # valve stems
    bad_clear, high = [], []
    for ln in prj.lines:
        rt = routes.get(ln.id)
        if rt is None or ln.id not in stems:
            continue
        for k, ((vt, pos), (stem, ok, hit)) in enumerate(zip(rt.valve_positions, stems[ln.id])):
            if vt in NO_HANDWHEEL:
                continue
            if not ok:
                bad_clear.append((ln.id, vt, hit, pos))
            hw_z = pos[2] + (std.valve_stem_base_mm + std.valve_stem_per_nps_mm * ln.nps if stem == "up" else 0.0)
            from . import levels as _lv
            if hw_z - _lv.floor_z(prj, pos) > std.max_operable_height_mm and not any(c["line"] == ln.id and math.dist(c["pos"], pos) < 1.0 for c in prj.chainwheels) \
                    and not any(sv["line"] == ln.id and math.dist(sv["pos"], pos) < 1.0 for pl in prj.platforms for sv in pl["serves"]):
                high.append((ln.id, vt, hw_z, pos))
    for lid, vt, hit, pos in bad_clear:
        add("valve_access", "warning", lid, f"{vt} valve: no clear stem/handwheel direction (up, sideways) - blocked by {hit}; move the valve or re-route", pos)
    if high:
        add("valve_operability", "warning", "valves", f"{len(high)} hand valve(s) have the handwheel above {std.max_operable_height_mm:.0f} mm "
            f"(e.g. {high[0][0]} {high[0][1]} at EL {high[0][2]:.0f}): fit a chainwheel, or a platform where the handwheel is above {std.platform_min_height_mm:.0f} mm (see the platform schedule)", high[0][3])
    # pump suction
    for ln in prj.lines:
        rt = routes.get(ln.id)
        if rt is None or rt.status != "routed" or ln.to.startswith("@"):
            continue
        eid = ln.to.split(".")[0]
        eq = next((e for e in prj.equipment if e.id == eid), None)
        if eq is None or eq.kind != "pump":
            continue
        dm = prj.dims(ln)
        last = math.dist(rt.points[-1], rt.points[-2])
        free = last - (dm.takeoff if len(rt.points) > 2 else 0.0)
        need = std.pump_suction_straight_d * dm.od
        if free < need:
            add("pump_suction", "warning", ln.id, f"straight pipe before the suction flange of {ln.to} is {max(free, 0):.0f} mm, less than {std.pump_suction_straight_d:g} D = {need:.0f} mm "
                f"(flow distortion at the impeller)", rt.points[-1])
    # maintenance clearances
    for e in prj.equipment:
        zones = maintenance_boxes(e, std)
        if not zones:
            continue
        connected = {l.id for l in prj.lines for ref in (l.from_, l.to) if not ref.startswith("@") and ref.split(".")[0] == e.id}
        for name, lo, hi, applies_to_connected in zones:
            hits = []
            for o in prj.equipment:
                if o.id != e.id and _ov((lo, hi), o.box()):
                    hits.append("equipment " + o.id)
            for n_, blo, bhi in rackmod.boxes(prj):
                if _ov((lo, hi), (blo, bhi)):
                    hits.append("rack steel")
                    break
            for ln in prj.lines:
                rt = routes.get(ln.id)
                if rt is None or rt.status != "routed" or (ln.id in connected and not applies_to_connected):
                    continue
                r = prj.dims(ln).rc
                if any(_ov((lo, hi), _seg_box(a, b, r)) for a, b in zip(rt.points, rt.points[1:])):
                    hits.append("line " + ln.id)
            if hits:
                add("maintenance_clearance", "warning", e.id, f"{name} of {e.id} is obstructed by " + ", ".join(sorted(set(hits))[:5]) + (" ..." if len(set(hits)) > 5 else ""), tuple((lo[k] + hi[k]) / 2 for k in range(3)))
    # slopes
    for ln in prj.lines:
        if not ln.slope_pct:
            continue
        rt = routes.get(ln.id)
        if rt is None or rt.status != "routed":
            continue
        low = [s for s in prj.supports if s.line == ln.id and s.mounting in ("stanchion", "sleeper") and s.height + s.shim_mm < -1e-6]
        sh = [s.shim_mm for s in prj.supports if s.line == ln.id]
        if sh and min(sh) < -300.0:
            add("slope", "warning", ln.id, f"the {ln.slope_pct:g} % fall needs {abs(min(sh)):.0f} mm of support height change along the line - the end nozzle must be that much lower than the start")
        if any(s.height <= 0 and s.mounting in ("stanchion", "sleeper") for s in prj.supports if s.line == ln.id and s.shim_mm < 0):
            add("slope", "warning", ln.id, f"the fall brings a support down to the grade: raise the line or reduce the slope")
    # insulated surface gaps
    ins_lines = [l for l in prj.lines if l.insulation_mm]
    if ins_lines:
        for l1 in ins_lines:
            r1 = routes.get(l1.id)
            if r1 is None or r1.status != "routed":
                continue
            d1 = prj.dims(l1)
            for l2 in prj.lines:
                r2 = routes.get(l2.id)
                if l2.id <= l1.id and l2.insulation_mm or r2 is None or r2.status != "routed" or l2.id == l1.id or l1.id in (l2.branch_of,) or l2.id in (l1.branch_of,):
                    continue
                d2 = prj.dims(l2)
                need = d1.rc + d2.rc + std.pipe_gap_insulated
                for a, b in zip(r1.points, r1.points[1:]):
                    ba = _seg_box(a, b, need)
                    if any(_ov(ba, _seg_box(c, d, 0.0)) and _seg_dist(a, b, c, d) < need - 1e-6 for c, d in zip(r2.points, r2.points[1:])):
                        add("insulation_clearance", "warning", f"{l1.id}/{l2.id}", f"gap between the insulated surfaces is below {std.pipe_gap_insulated:.0f} mm")
                        break
    return items


def _seg_dist(p1, q1, p2, q2) -> float:
    """Exact minimum distance between segments p1-q1 and p2-q2 (Ericson, Real-Time Collision Detection)."""
    d1 = [q1[i] - p1[i] for i in range(3)]
    d2 = [q2[i] - p2[i] for i in range(3)]
    r = [p1[i] - p2[i] for i in range(3)]
    a = sum(x * x for x in d1)
    e = sum(x * x for x in d2)
    f = sum(d2[i] * r[i] for i in range(3))
    eps = 1e-9
    if a <= eps and e <= eps:
        return math.dist(p1, p2)
    if a <= eps:
        s, t_ = 0.0, max(0.0, min(1.0, f / e))
    else:
        c = sum(d1[i] * r[i] for i in range(3))
        if e <= eps:
            t_, s = 0.0, max(0.0, min(1.0, -c / a))
        else:
            b = sum(d1[i] * d2[i] for i in range(3))
            den = a * e - b * b
            s = max(0.0, min(1.0, (b * f - c * e) / den)) if den > eps else 0.0
            t_ = (b * s + f) / e
            if t_ < 0.0:
                t_, s = 0.0, max(0.0, min(1.0, -c / a))
            elif t_ > 1.0:
                t_, s = 1.0, max(0.0, min(1.0, (b - c) / a))
    c1 = [p1[i] + d1[i] * s for i in range(3)]
    c2 = [p2[i] + d2[i] * t_ for i in range(3)]
    return math.dist(c1, c2)
