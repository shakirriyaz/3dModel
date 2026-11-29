"""Automatic expansion loops: when support changes cannot cure an expansion overstress, re-route the line with a U-loop.

A loop is inserted into a long straight horizontal leg: out by L, across by W, back by L.  Size starts from the guided-cantilever
leg  L = sqrt(3 E D d / SA)  and grows until the stress analysis passes.  On the pipe rack the two loop legs sit exactly on beams
(W = a multiple of the bay), so they are supported without new steel.  Every candidate is checked against equipment, rack steel,
other pipes, grade, the line itself, existing valves, tee branches and the minimum straight length between elbows; a candidate is
kept only if the re-generated supports + stress check say the network is OK."""
from __future__ import annotations
import math
from ..model import Project, Route
from ..standards import Profile
from .. import supports as sup, rack as rackmod
from . import analysis, loop as sloop, check as scheck

GROW = (1.0, 1.25, 1.5, 2.0, 2.5, 3.0)
MAX_LEG = 12000.0
MAX_LOOPS_PER_LINE = 2
STEP = 250.0


def _up(v, step=STEP):
    return math.ceil(v / step - 1e-9) * step


def _unit(a, b):
    L = math.dist(a, b)
    return tuple((b[i] - a[i]) / L for i in range(3)), L


def _boxes_hit(a, b, r, boxes, infl):
    ax = [i for i in range(3) if abs(b[i] - a[i]) > 1.0]
    k = [0.0 if (len(ax) == 1 and i == ax[0]) else r for i in range(3)]
    lo = [min(a[i], b[i]) - k[i] - infl for i in range(3)]
    hi = [max(a[i], b[i]) + k[i] + infl for i in range(3)]
    return any(all(lo[i] < bhi[i] and blo[i] < hi[i] for i in range(3)) for blo, bhi in boxes)


def _seg_seg(a, b, ra, c, d, rc, gap):
    """Axis-aligned segments closer than ra + rc + gap?  (inflated box overlap, like the QC clash test)"""
    def box(p, q, r, g):
        ax = [i for i in range(3) if abs(q[i] - p[i]) > 1.0]
        k = [0.0 if (len(ax) == 1 and i == ax[0]) else r + g for i in range(3)]
        return [min(p[i], q[i]) - k[i] for i in range(3)], [max(p[i], q[i]) + k[i] for i in range(3)]
    l1, h1 = box(a, b, ra, gap / 2)
    l2, h2 = box(c, d, rc, gap / 2)
    return all(l1[i] < h2[i] and l2[i] < h1[i] for i in range(3))


def _loop_points(pts, i, s_start, width, leg, dvec):
    a, b = pts[i], pts[i + 1]
    u, _ = _unit(a, b)
    S = tuple(round(a[k] + u[k] * s_start, 1) for k in range(3))
    E = tuple(round(a[k] + u[k] * (s_start + width), 1) for k in range(3))
    S2 = tuple(round(S[k] + dvec[k] * leg, 1) for k in range(3))
    E2 = tuple(round(E[k] + dvec[k] * leg, 1) for k in range(3))
    return pts[:i + 1] + [S, S2, E2, E] + pts[i + 1:]


def _candidates(prj: Project, routes: dict, std: Profile, ln, rt: Route, run, leg0: float):
    """Yield (points, info) loop candidates, most promising first (smallest added pipe, rack-friendly)."""
    tk = run.tk
    margin = 2 * tk + std.weld_gap + 50.0
    rk = prj.rack
    beams = sup._beam_xs(prj)
    legs = []
    for i in range(len(run.pts) - 1):
        a, b = run.pts[i], run.pts[i + 1]
        d = [abs(b[k] - a[k]) for k in range(3)]
        if d[2] > 1.0 or max(d[0], d[1]) < 2 * margin + 1000:
            continue
        legs.append((i, math.dist(a, b)))
    legs.sort(key=lambda t: -t[1])
    taps = []
    for other in prj.lines:
        if other.branch_of == ln.id and routes.get(other.id) is not None and routes[other.id].status == "routed":
            taps.append(run._s_of(routes[other.id].points[-1]))
    avoid = [(z0 - 250.0, z1 + 250.0) for z0, z1, k, _ in run.zones if k == "valve"] + [(t - 900.0, t + 900.0) for t in taps]
    out = []
    for i, Ll in legs[:3]:
        a, b = run.pts[i], run.pts[i + 1]
        u, _ = _unit(a, b)
        ax = 0 if abs(u[0]) > 0.5 else 1
        perp_h = (0.0, 1.0, 0.0) if ax == 0 else (1.0, 0.0, 0.0)
        on_rack = rt.note == "rack" and rk.active and ax == 0 and a[2] in rackmod.tier_z(prj) and abs(a[1] - rk.y_center) <= rk.width / 2
        dirs = []
        if on_rack:
            room_pos = rk.y_center + rk.width / 2 - 300.0 - a[1]
            room_neg = a[1] - (rk.y_center - rk.width / 2 + 300.0)
            if room_pos > 0:
                dirs.append(("sideways +y", (0.0, 1.0, 0.0), room_pos))
            if room_neg > 0:
                dirs.append(("sideways -y", (0.0, -1.0, 0.0), room_neg))
            dirs.append(("up", (0.0, 0.0, 1.0), MAX_LEG))
        else:
            dirs += [("up", (0.0, 0.0, 1.0), MAX_LEG), ("sideways +", perp_h, MAX_LEG), ("sideways -", tuple(-v for v in perp_h), MAX_LEG)]
            dirs.append(("down", (0.0, 0.0, -1.0), max(a[2] - run.dm.r - 150.0 - 100.0, 0.0)))
        # candidate loop positions along the leg
        positions = []
        if on_rack:
            for m in (1, 2):
                W = m * rk.bay
                for k, bx in enumerate(beams):
                    if k + m >= len(beams):
                        break
                    x0, x1 = (bx, beams[k + m]) if u[0] > 0 else (beams[k + m], bx)
                    t0 = abs(min(bx, beams[k + m]) - a[0]) if u[0] > 0 else abs(max(bx, beams[k + m]) - a[0])
                    s0 = t0
                    if s0 >= margin and s0 + W <= Ll - margin:
                        positions.append((s0, W))
        positions.sort(key=lambda p: abs(p[0] + p[1] / 2 - Ll / 2))
        for dname, dvec, room in dirs:
            for mult in GROW:
                L = _up(max(leg0, 2 * tk + std.weld_gap) * mult)
                if L > room or L > MAX_LEG:
                    continue
                pos_list = positions
                if not on_rack:
                    W = max(_up(0.6 * L), _up(2 * tk + std.weld_gap + 100.0), 1000.0)
                    lo, hi = margin + W / 2, Ll - margin - W / 2
                    if hi < lo:
                        continue
                    centers = [lo + (hi - lo) * f for f in (0.5, 0.35, 0.65, 0.2, 0.8)]
                    pos_list = [(round((c - W / 2) / 50.0) * 50.0, W) for c in centers]
                for s0, W in pos_list[:6]:
                    sS = run.cum[i] + s0
                    if any(sS - 200 < hi_ and sS + W + 200 > lo_ for lo_, hi_ in avoid):
                        continue
                    pts = _loop_points(list(run.pts), i, s0, W, L, dvec)
                    out.append((L + W, pts, {"leg": i, "s": round(sS), "leg_mm": L, "width_mm": W, "dir": dname, "on_rack": bool(on_rack)}))
    out.sort(key=lambda c: c[0])
    return out


def _clear(prj: Project, routes: dict, std: Profile, ln, new_pts, first_new: int, r: float, others) -> bool:
    """New legs (indices first_new .. first_new+2) against equipment, steel, grade, other lines and the line itself."""
    equip = [e.box() for e in prj.equipment]
    steel = [(lo, hi) for _, lo, hi in rackmod.boxes(prj)]
    for j in range(first_new, first_new + 3):
        a, b = new_pts[j], new_pts[j + 1]
        if min(a[2], b[2]) - r < std.grade_clearance:
            return False
        if _boxes_hit(a, b, r, equip, std.equip_clearance) or _boxes_hit(a, b, r, steel, 25.0):
            return False
        for c, d, rc in others:
            if _seg_seg(a, b, r, c, d, rc, std.pipe_gap):
                return False
        for k in range(len(new_pts) - 1):                       # self: legs that are not the new leg or its neighbours
            if abs(k - j) <= 1 or first_new <= k <= first_new + 2:
                continue
            if _seg_seg(a, b, r, new_pts[k], new_pts[k + 1], r, 2 * r * 0.0 + 100.0):
                return False
    return True


def add_loops(prj: Project, routes: dict, std: Profile, result: analysis.StressResult, log: list) -> tuple[analysis.StressResult, list]:
    """Try an expansion loop on every line that still fails the expansion check. Returns (fresh result, new log entries)."""
    prj.notes = [n for n in prj.notes if not n.startswith("expansion loop")]
    new_log: list = []
    nets = analysis.networks(prj)
    by = {l.id: l for l in prj.lines}
    failing = sorted([lid for lid, ls in result.lines.items() if ls.r_exp > 1.0 and not ls.note], key=lambda l: -result.lines[l].r_exp)
    changed = False
    for lid in failing:
        ln, rt = by[lid], routes[lid]
        if ln.supports_manual or rt.status != "routed" or len(rt.loops) >= MAX_LOOPS_PER_LINE:
            continue
        net = next(n for n in nets if any(l.id == lid for l in n))
        base = analysis.StressResult()
        try:
            analysis.analyze_network(prj, routes, std, net, base)
        except ValueError:
            continue
        ls0 = base.lines[lid]
        if ls0.r_exp <= 1.0:                                        # an earlier loop in this network already cured it
            continue
        ok_before = {l.id for l in net if base.lines[l.id].r_exp <= 1.0 and base.lines[l.id].r_sus <= 1.0}
        run = sup.Run(prj, ln, rt, std)
        growth, leg0 = scheck.recommended_leg(prj, ln, rt, std, ls0)
        r = prj.dims(ln).r
        others = [(a, b, prj.dims(by[o]).r) for o, ort in routes.items() if o != lid and ort.status == "routed"
                  for a, b in zip(ort.points, ort.points[1:])]
        old_pts, old_sups = list(rt.points), list(prj.supports)
        tried, best_ratio, done = 0, ls0.r_exp, False
        for _, pts, info in _candidates(prj, routes, std, ln, rt, run, leg0):
            if tried >= 40:
                break
            first_new = info["leg"] + 1
            if not _clear(prj, routes, std, ln, pts, first_new, r, others):
                continue
            tried += 1
            rt.points = pts
            try:
                prj.supports = sup.generate(prj, routes, std, only={lid})
                res = sloop._evaluate(prj, routes, std, net)
                if res is not None and not (res.lines[lid].r_exp <= 1.0 and res.lines[lid].r_sus <= 1.0):
                    sloop.improve_network(prj, routes, std, net, [])         # let the support loop release restraints for the new geometry
                    res = sloop._evaluate(prj, routes, std, net)
            except Exception:
                res = None
            good = (res is not None and all(res.lines[l.id].r_exp <= 1.0 and res.lines[l.id].r_sus <= 1.0 and res.lines[l.id].sag_mm <= std.sag_limit_mm + 1e-6
                                            for l in net if l.id in ok_before or l.id == lid))
            if res is not None:
                best_ratio = min(best_ratio, res.lines[lid].r_exp)
            if good:
                rt.loops.append(info)
                new_log.append({"network": net[0].id, "line": lid, "iteration": "loop", "kind": "loop",
                                "action": f"added an expansion loop ({info['dir']}): leg {info['leg_mm'] / 1000:.1f} m, width {info['width_mm'] / 1000:.1f} m"
                                          f"{' (on rack beams)' if info['on_rack'] else ''} at s={info['s'] / 1000:.1f} m",
                                "worst_before": round(float(ls0.r_exp), 3), "worst_after": round(float(res.lines[lid].r_exp), 3)})
                done, changed = True, True
                break
            rt.points = old_pts
            prj.supports = list(old_sups)
        if not done:
            rt.points = old_pts
            prj.supports = list(old_sups)
            prj.notes.append(f"expansion loop for {lid}: none of {tried} loop variants fitted and passed (recommended leg ~{leg0 / 1000:.1f} m; best expansion ratio {best_ratio:.2f}) "
                             "- re-route by hand or add equipment-side flexibility")
    final = analysis.analyze(prj, routes, std) if changed else result
    return final, new_log


def add_joints(prj: Project, routes: dict, std: Profile, result: analysis.StressResult, log: list) -> tuple[analysis.StressResult, list]:
    """Last resort for a line that is still over its expansion limit (no loop fits): an axial expansion joint in the middle of the longest straight horizontal run, capacity from the
    growth of that run x 1.3 (rounded up to 5 mm). The line is anchored at both ends by its nozzles, so they are the main anchors and take the pressure thrust - this is checked against the
    nozzle allowables and flagged by QC; add anchors by hand where the equipment cannot take it. Kept only if the line passes, the joint stays within its capacity, nozzle limits hold and no other
    line in the network gets worse. Off by default (`project.joints_auto`)."""
    new_log: list = []
    if not prj.joints_auto:
        return result, new_log
    nets = analysis.networks(prj)
    by = {l.id: l for l in prj.lines}
    changed = False
    from . import nozzle as nzl
    failing = sorted([lid for lid, ls in result.lines.items() if ls.r_exp > 1.0 and not ls.note], key=lambda l: -result.lines[l].r_exp)
    for lid in failing:
        ln, rt = by[lid], routes[lid]
        if ln.supports_manual or rt.status != "routed" or ln.expansion_joints:
            continue
        net = next(n for n in nets if any(l.id == lid for l in n))
        base = sloop._evaluate(prj, routes, std, net)
        if base is None or base.lines[lid].r_exp <= 1.0:
            continue
        ls0 = base.lines[lid]
        ok_before = {l.id for l in net if base.lines[l.id].r_exp <= 1.0 and base.lines[l.id].r_sus <= 1.0}
        run = sup.Run(prj, ln, rt, std)
        growth, _ = scheck.recommended_leg(prj, ln, rt, std, ls0)
        # longest straight horizontal stretch
        best, i = None, 0
        while i < len(run.pts) - 1:
            j = i
            while j + 1 < len(run.pts) - 1 and sup._same_axis(run.pts[j], run.pts[j + 1], run.pts[j + 2]):
                j += 1
            horiz = abs(run.pts[j + 1][2] - run.pts[i][2]) < 1e-6 and abs(run.pts[i + 1][2] - run.pts[i][2]) < 1e-6
            lo, hi = run.cum[i], run.cum[j + 1]
            if horiz and (best is None or hi - lo > best[1] - best[0]):
                best = (lo, hi)
            i = j + 1
        if best is None:
            continue
        lo, hi = best
        half = 200.0
        cap = max(std.ej_default_capacity_mm, math.ceil(1.3 * abs(growth) / 5.0) * 5.0)
        mid = (lo + hi) / 2
        cands = []
        for k in range(0, int((hi - lo) / 2 / 250)):
            for sg in (1, -1):
                s = mid + sg * k * 250.0
                if lo + 600 + half < s < hi - 600 - half and all(run.free(x) for x in (s - half, s, s + half)):
                    cands.append(s)
        old_sups = list(prj.supports)
        done = False
        for s in cands[:6]:
            ln.expansion_joints = [{"s": s, "length_mm": 2 * half, "rate_n_mm": 150.0 * ln.nps, "capacity_mm": cap}]
            try:
                prj.supports = sup.generate(prj, routes, std, only={lid})
                res = sloop._evaluate(prj, routes, std, net)
            except Exception:
                res = None
            good = res is not None and all(res.lines[l.id].r_exp <= 1.0 and res.lines[l.id].r_sus <= 1.0 and res.lines[l.id].sag_mm <= std.sag_limit_mm + 1e-6 for l in net if l.id in ok_before or l.id == lid)
            if good:
                good = all(abs(j["axial_mm"]) <= j["capacity_mm"] for j in res.joints) and not any(nzl.ratio(prj, std, n) > 1.0 for n in res.nozzles if n["line"] in {l.id for l in net})
            if good:
                new_log.append({"network": net[0].id, "line": lid, "iteration": "joint", "kind": "joint",
                                "action": f"added an axial expansion joint at s={s / 1000:.1f} m (capacity {cap:g} mm) (the equipment nozzles act as the main anchors and take its pressure thrust)",
                                "worst_before": round(float(ls0.r_exp), 3), "worst_after": round(float(res.lines[lid].r_exp), 3)})
                done = changed = True
                break
            ln.expansion_joints = []
            prj.supports = list(old_sups)
        if not done:
            ln.expansion_joints = []
            prj.supports = list(old_sups)
            prj.notes.append(f"expansion joint for {lid}: no position in the longest straight run passed (needed capacity ~{cap:g} mm)")
    return (analysis.analyze(prj, routes, std) if changed else result), new_log
