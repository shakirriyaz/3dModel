"""Occasional loads (static-equivalent seismic, relief-valve thrust) and snubbers.

A snubber is free for slow thermal movement and rigid for sudden loads, so it never changes the sustained / operating results; it only enters
the occasional cases. Check: sustained + occasional stress <= k Sh (B31.3 302.3.6, k = std.occasional_factor) at every node, snubber load within its
rating and thermal travel along its axis within 80 % of its stroke (otherwise it would bind in operation).

Automatic placement (greedy, like the support loop): for every line over its occasional limit, try a snubber (global X or Y) at the supports nearest the
worst node and at the worst node itself; keep the best candidate that lowers the worst ratio and does not bind; repeat up to `snubber_max_per_line`.
The generic snubber series below is a PLACEHOLDER - replace with your vendor's table."""
from __future__ import annotations
from ..model import Project, Support
from ..standards import Profile
from .. import supports as sup
from ..drawing.spools import point_at
from . import analysis, loop

CAPACITIES_KN = (3.0, 6.0, 13.0, 30.0, 60.0, 120.0, 250.0)


def size_for(load_n: float):
    for c in CAPACITIES_KN:
        if c * 1000.0 >= load_n:
            return c
    return None


def finalize(prj: Project, res: analysis.StressResult, std: Profile):
    """Select the size of every snubber from its occasional load."""
    for s in prj.supports:
        if s.kind != "snubber":
            continue
        v = res.supports.get(s.id)
        load = v["occ_load_n"] if v else 0.0
        cap = size_for(load)
        s.stroke_mm = std.snubber_stroke_mm
        s.load_op_n, s.load_hydro_n = 0.0, 0.0
        s.lateral_n = round(load, 0)
        if cap is None:
            cap = CAPACITIES_KN[-1]
        s.capacity_n = cap * 1000.0
        s.code = f"SN-{cap:g}"
        s.description = f"Snubber {cap:g} kN, stroke +/-{std.snubber_stroke_mm:g} mm, axis {s.axis.upper()} (GENERIC PLACEHOLDER)"
        s.weight_kg = round(4.0 + 0.5 * cap, 1)


def _mk(prj, routes, std, ln, s, axis, k, host):
    run = sup.Run(prj, ln, routes[ln.id], std)
    pos = tuple(round(v, 1) for v in point_at(run.pts, run.cum, s))
    return Support(id=f"SN-{ln.id[-18:]}-{k:02d}", line=ln.id, s=round(s, 1), pos=pos, kind="snubber", axis=axis,
                   mounting=host.mounting if host is not None else "needs_steel", height=host.height if host is not None else 0.0, auto=True,
                   note="SNUBBER: occasional-load restraint (seismic / relief thrust); attach to structure, free to move thermally")


def auto_snubbers(prj: Project, routes: dict, std: Profile, result: analysis.StressResult, log: list):
    if not std.stress_enabled or not prj.snubbers_auto or not result.occ_enabled:
        finalize(prj, result, std)
        return result
    by = {l.id: l for l in prj.lines}
    changed = False
    for net in analysis.networks(prj):
        for it in range(std.snubber_max_per_line * max(len(net), 1)):
            cur = loop._evaluate(prj, routes, std, net)
            if cur is None:
                break
            bad = [l for l in net if cur.lines.get(l.id) and cur.lines[l.id].r_occ > 1.0 and not l.supports_manual
                   and sum(1 for s in prj.supports if s.line == l.id and s.kind == "snubber") < std.snubber_max_per_line]
            if not bad:
                break
            base = loop._worst(cur, net, std, prj)
            best = None
            for ln in bad:
                ls = cur.lines[ln.id]
                run = sup.Run(prj, ln, routes[ln.id], std)
                ws = ls.worst_occ[0]
                hosts = sorted([s for s in prj.supports if s.line == ln.id and s.kind != "snubber"], key=lambda s: abs(s.s - ws))[:4]
                spots = [(h.s, h) for h in hosts]
                if run.free(ws) and 300 < ws < run.L - 300 and sup._on_rack_leg(prj, run, ws) is None:        # on the rack a snubber must sit at a beam (= at a support)
                    spots.append((ws, None))
                n_have = sum(1 for s in prj.supports if s.line == ln.id and s.kind == "snubber")
                for s_pos, host in spots:
                    for axis in ("x", "y", "z"):
                        if any(x.line == ln.id and x.kind == "snubber" and x.axis == axis and abs(x.s - s_pos) < 200 for x in prj.supports):
                            continue
                        cand = _mk(prj, routes, std, ln, s_pos, axis, n_have + 1, host)
                        prj.supports.append(cand)
                        try:
                            r2 = loop._evaluate(prj, routes, std, net)
                        finally:
                            prj.supports.remove(cand)
                        if r2 is None:
                            continue
                        v = r2.supports.get(cand.id)
                        if v is None or v["travel_axis_mm"] > 0.8 * std.snubber_stroke_mm:
                            continue
                        w = loop._worst(r2, net, std, prj)
                        if best is None or w < best[0]:
                            best = (w, cand, ln)
            if best is None or best[0] > base * 0.99:
                break
            w, cand, ln = best
            prj.supports.append(cand)
            changed = True
            log.append({"network": net[0].id, "line": ln.id, "iteration": it + 1, "kind": "snubber",
                        "action": f"snubber ({cand.axis.upper()}) added at {cand.s / 1000:.1f} m for occasional loads",
                        "worst_before": round(float(base), 3), "worst_after": round(float(w), 3)})
    final = analysis.analyze(prj, routes, std) if changed else result
    finalize(prj, final, std)
    return final
