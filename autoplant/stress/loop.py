"""Support remediation loop: analyse -> if a line fails, try targeted support changes -> re-analyse the whole network -> keep a change
only if it lowers the worst ratio. Lines whose supports were edited by hand are never touched. Every action is logged."""
from __future__ import annotations
import math
from ..model import Project, Support
from ..standards import Profile
from .. import supports as sup
from . import analysis


def _worst(res: analysis.StressResult, lines: list, std: Profile) -> float:
    w = 0.0
    for l in lines:
        ls = res.lines.get(l.id)
        if ls is None:
            continue
        w = max(w, ls.r_sus, ls.r_exp, ls.r_occ, ls.sag_mm / std.sag_limit_mm if std.sag_limit_mm else 0.0)
    for n in res.nozzles:
        if n["line"] in {l.id for l in lines}:
            if std.nozzle_force_limit_n:
                w = max(w, n["F_ope_n"] / std.nozzle_force_limit_n)
            if std.nozzle_moment_limit_nm:
                w = max(w, n["M_ope_nm"] / std.nozzle_moment_limit_nm)
    return w


def _items(prj: Project, lid: str) -> list:
    return [(s.s, s.kind, "") for s in sorted([s for s in prj.supports if s.line == lid and s.kind != "snubber"], key=lambda s: s.s)]


def _apply(prj: Project, routes: dict, std: Profile, ln, items: list):
    new = sup.rebuild_line(prj, routes, std, ln, items)
    keep = [s for s in prj.supports if s.line == ln.id and s.kind == "snubber"]
    prj.supports = [s for s in prj.supports if s.line != ln.id] + new + keep


def _network_of(nets, lid):
    return next(n for n in nets if any(l.id == lid for l in n))


def _evaluate(prj, routes, std, net):
    res = analysis.StressResult()
    try:
        analysis.analyze_network(prj, routes, std, net, res)
    except ValueError:
        return None
    for ls in res.lines.values():
        ls.ok = ls.r_sus <= 1.0 and ls.r_exp <= 1.0 and ls.r_occ <= 1.0 and ls.sag_mm <= std.sag_limit_mm + 1e-6
    return res


def _gap_midpoints(prj, routes, std, ln, items):
    """Legal positions in the largest unsupported gaps, largest first."""
    run = sup.Run(prj, ln, routes[ln.id], std)
    S = [0.0] + [it[0] for it in items] + [run.L]
    gaps = sorted(zip(S, S[1:]), key=lambda g: -(g[1] - g[0]))
    out = []
    for lo, hi in gaps[:3]:
        if hi - lo < 800:
            continue
        mid = (lo + hi) / 2
        p = None
        for k in range(0, 200):
            for sg in (1, -1):
                c = mid + sg * k * 50.0
                if lo + 300 < c < hi - 300 and run.free(c) and not run.vertical(c):
                    p = c
                    break
            if p is not None:
                break
        if p is not None:
            out.append(p)
    return out


def improve_network(prj: Project, routes: dict, std: Profile, net: list, log: list):
    """Support-change loop for ONE network (see improve)."""
    by = {l.id: l for l in prj.lines}
    nets = analysis.networks(prj)
    for it in range(std.stress_loop_max_iterations):
        cur = _evaluate(prj, routes, std, net)
        if cur is None:
            break
        bad = [l for l in net if _worst(cur, [l], std) > 1.0 and not l.supports_manual]
        if not bad:
            break
        base = _worst(cur, net, std)
        best = None
        for ln in bad:
            ls = cur.lines[ln.id]
            items = _items(prj, ln.id)
            saved = list(prj.supports)
            cands = []
            if ls.r_sus > 1.0 or ls.sag_mm > std.sag_limit_mm:
                for p in _gap_midpoints(prj, routes, std, ln, items):
                    cands.append((f"added a rest at {p / 1000:.1f} m (sustained stress / sag)", items + [(p, "rest", "STRESS: added to cut a span")]))
            if ls.r_exp > 1.0 or (std.nozzle_force_limit_n or std.nozzle_moment_limit_nm):
                guides = [(s, k, n) for s, k, n in items if k in ("guide", "riser_guide")]
                anchors = [(s, k, n) for s, k, n in items if k == "anchor"]
                ws = ls.worst_exp[0] if ls.worst_exp else 0.0
                if anchors:
                    cands.append(("released the anchor(s) to a guide", [(s, "guide" if k == "anchor" else k, ("STRESS: anchor released to guide" if k == "anchor" else n)) for s, k, n in items]))
                    cands.append(("released the anchor(s) to a rest", [(s, "rest" if k == "anchor" else k, ("STRESS: anchor released" if k == "anchor" else n)) for s, k, n in items]))
                if guides:
                    near = min(guides, key=lambda g: abs(g[0] - ws))
                    cands.append((f"released the guide nearest the highest stress ({near[0] / 1000:.1f} m)",
                                  [(s, "rest" if (s, k, n) == near else k, ("STRESS: guide released" if (s, k, n) == near else n)) for s, k, n in items]))
                    cands.append(("released all guides to rests", [(s, "rest" if k == "guide" else k, ("STRESS: guide released" if k == "guide" else n)) for s, k, n in items]))
                if anchors or guides:
                    cands.append(("released all anchors and guides (thermal growth free)", [(s, "rest" if k in ("anchor", "guide") else k, ("STRESS: restraint released" if k in ("anchor", "guide") else n)) for s, k, n in items]))
            for desc, new_items in cands:
                try:
                    _apply(prj, routes, std, ln, new_items)
                    r2 = _evaluate(prj, routes, std, net)
                finally:
                    prj.supports = list(saved)
                if r2 is None:
                    continue
                w = _worst(r2, net, std)
                if best is None or w < best[0]:
                    best = (w, ln, desc, new_items)
        if best is None or best[0] > base * 0.99:                    # nothing helps: stop and let QC report it
            break
        w, ln, desc, new_items = best
        _apply(prj, routes, std, ln, new_items)
        log.append({"network": net[0].id, "line": ln.id, "iteration": it + 1, "action": desc, "worst_before": round(float(base), 3), "worst_after": round(float(w), 3)})


def improve(prj: Project, routes: dict, std: Profile, result: analysis.StressResult | None = None) -> tuple[analysis.StressResult, list]:
    """Returns (final result, action log)."""
    if not std.stress_enabled:
        return analysis.StressResult(), []
    result = result or analysis.analyze(prj, routes, std)
    log: list = []
    nets = analysis.networks(prj)
    by = {l.id: l for l in prj.lines}
    for net in nets:
        improve_network(prj, routes, std, net, log)
    final = analysis.analyze(prj, routes, std)
    return final, log
