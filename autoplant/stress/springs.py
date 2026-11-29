"""Spring (variable-effort) and constant-effort supports: catalogue, selection and the two-pass hot-load / travel design.

Design (the standard approach of stress tools):
  1. hot load  H = reaction of a rigid support at that point under weight only;
  2. travel    T = vertical thermal movement of the pipe at that point when the support is replaced by the constant force H (+ = up);
  3. choose a spring whose load range covers BOTH the hot load and the cold (installed) load  Fc = H + k T , whose travel capacity is at least
     `spring_travel_margin` x |T| and whose load variability  k |T| / H  is within the limit; otherwise select a constant-effort support.

The catalogue below is GENERIC (parametric series, not any manufacturer's data): replace `VARIABLE` / `CONSTANT` with your vendor's table
(or import it as spring rows in your support catalogue) before ordering. Every generated item is described as a placeholder.
"""
from __future__ import annotations

# variable springs: travel classes (mm), load ranges Fmin..1.5 Fmin in 15 sizes, rate k = 0.5 Fmin / travel
TRAVELS = (50.0, 80.0, 125.0, 200.0)
SIZES = [round(200.0 * 1.5 ** i) for i in range(16)]                      # Fmin of each size (N): 200 N .. ~ 87 kN
# constant-effort supports: max load (N) and travel classes (mm)
CONST_LOADS = (1000, 2000, 3500, 6000, 10000, 16000, 25000, 40000, 63000, 100000, 160000)
CONST_TRAVELS = (100.0, 200.0, 300.0)
MIN_HOT_LOAD_N = 100.0


def variable_options():
    for tc in TRAVELS:
        for i, fmin in enumerate(SIZES):
            yield {"code": f"VS-{int(tc)}-{i + 1:02d}", "travel_cap": tc, "fmin": float(fmin), "fmax": fmin * 1.5, "rate": 0.5 * fmin / tc,
                   "weight_kg": round(3.0 + 0.0009 * fmin * 1.5, 1)}


def constant_options():
    for tc in CONST_TRAVELS:
        for cap in CONST_LOADS:
            yield {"code": f"CS-{int(tc)}-{cap // 100:04d}", "travel_cap": tc, "cap": float(cap), "weight_kg": round(10.0 + 0.002 * cap + 0.05 * tc, 1)}


def select(hot_n: float, travel_mm: float, std) -> dict | None:
    """Return the chosen support for a hot load (N) and vertical travel (mm, + up), or None when a rigid support is better / nothing fits."""
    H, T = float(hot_n), float(travel_mm)
    if H < max(MIN_HOT_LOAD_N, std.spring_min_hot_load_n) or abs(T) < std.spring_min_travel_mm:
        return None
    need = abs(T) * std.spring_travel_margin
    best = None
    for o in variable_options():
        if o["travel_cap"] < need:
            continue
        Fc = H + o["rate"] * T
        if min(H, Fc) < o["fmin"] or max(H, Fc) > o["fmax"]:
            continue
        var = o["rate"] * abs(T) / H
        key = (var, o["travel_cap"])
        if best is None or key < best[0]:
            best = (key, o, Fc, var)
    if best is not None and best[3] <= std.spring_variability_limit:
        _, o, Fc, var = best
        return {"kind": "spring", "code": o["code"], "rate": o["rate"], "cold": Fc, "hot": H, "variability": var, "travel": T,
                "weight_kg": o["weight_kg"], "travel_cap": o["travel_cap"],
                "description": f"Variable spring support {o['code']} (GENERIC PLACEHOLDER: {o['fmin'] / 1000:.2f}-{o['fmax'] / 1000:.2f} kN, rate {o['rate']:.1f} N/mm, "
                               f"travel {o['travel_cap']:g} mm); hot {H / 1000:.2f} kN, cold {Fc / 1000:.2f} kN, variability {var:.0%}"}
    for o in constant_options():
        if o["travel_cap"] >= need and o["cap"] >= H:
            return {"kind": "constant", "code": o["code"], "rate": 0.0, "cold": H, "hot": H, "variability": 0.0, "travel": T,
                    "weight_kg": o["weight_kg"], "travel_cap": o["travel_cap"],
                    "description": f"Constant-effort support {o['code']} (GENERIC PLACEHOLDER: up to {o['cap'] / 1000:.1f} kN, travel {o['travel_cap']:g} mm); "
                                   f"load {H / 1000:.2f} kN" + (f" (variable spring would vary {best[3]:.0%})" if best else " (no variable spring covers this load and travel)")}
    return None


def apply(sp, res: dict):
    """Write a selection onto a Support."""
    sp.kind = res["kind"]
    sp.hot_load_n, sp.cold_load_n, sp.spring_rate_n_mm = round(res["hot"], 0), round(res["cold"], 0), round(res["rate"], 2)
    sp.travel_mm, sp.variability = round(res["travel"], 1), round(res["variability"], 3)
    sp.code, sp.description, sp.weight_kg = res["code"], res["description"], res["weight_kg"]


# ------------------------------------------------------------------ automatic use of springs
def auto_springs(prj, routes, std, result, log: list):
    """Replace rests that lift off when hot (and, when nozzle limits are set, the rests closest to an overloaded nozzle) by spring / constant
    supports. A change is kept only if the network's worst stress / nozzle ratio does not get worse (lift-off) or gets better (nozzle load).
    Lines with hand-edited supports are not touched. Returns the (possibly re-computed) result."""
    from . import analysis, loop
    if not std.stress_enabled or not prj.springs_auto or not prj.stress_autofix:
        return result
    changed = False
    by = {l.id: l for l in prj.lines}
    for net in analysis.networks(prj):
        ids = {l.id for l in net}
        auto_ok = lambda s: s.line in ids and s.auto and not by[s.line].supports_manual and s.kind == "rest"
        # 1) lift-off rests
        lifted = [s for s in prj.supports if auto_ok(s) and result.supports.get(s.id, {}).get("lift_off")]
        if lifted:
            cur = loop._evaluate(prj, routes, std, net)
            if cur is not None:
                base = loop._worst(cur, net, std)
                saved = [s.model_copy() for s in prj.supports]
                for s in lifted:
                    s.kind = "spring"
                new = loop._evaluate(prj, routes, std, net)
                kept = [s for s in prj.supports if s.id in {x.id for x in lifted} and s.kind in ("spring", "constant")]
                if new is not None and kept and loop._worst(new, net, std) <= base * 1.001:
                    changed = True
                    log.append({"network": net[0].id, "line": kept[0].line, "iteration": 0, "kind": "spring",
                                "action": f"{len(kept)} rest(s) that lift off when hot replaced by spring / constant supports ({', '.join(x.id.rsplit('-', 1)[-1] + ':' + x.code for x in kept[:4])})",
                                "worst_before": round(float(base), 3), "worst_after": round(float(loop._worst(new, net, std)), 3)})
                else:
                    prj.supports = saved
        # 2) nozzle loads over the limit: soften the rest nearest to the nozzle
        if std.nozzle_force_limit_n or std.nozzle_moment_limit_nm:
            for _ in range(4):
                cur = loop._evaluate(prj, routes, std, net)
                if cur is None:
                    break
                bad = [n for n in cur.nozzles if (std.nozzle_force_limit_n and n["F_ope_n"] > std.nozzle_force_limit_n)
                       or (std.nozzle_moment_limit_nm and n["M_ope_nm"] > std.nozzle_moment_limit_nm)]
                if not bad:
                    break
                base = loop._worst(cur, net, std)
                best = None
                for nz in bad:
                    lid = nz["line"]
                    if by[lid].supports_manual:
                        continue
                    L = next(r.L for r in [sup_run(prj, by[lid], routes[lid], std)])
                    cands = sorted([s for s in prj.supports if s.line == lid and s.auto and s.kind == "rest" and not _vertical_at(prj, by[lid], routes[lid], std, s.s)],
                                   key=lambda s: (s.s if nz["end"] == "start" else L - s.s))[:2]
                    for s in cands:
                        saved = [x.model_copy() for x in prj.supports]
                        s.kind = "spring"
                        r2 = loop._evaluate(prj, routes, std, net)
                        ok = s.kind in ("spring", "constant")
                        w = loop._worst(r2, net, std) if r2 is not None else 9e9
                        prj.supports = saved
                        if ok and w < base * 0.99 and (best is None or w < best[0]):
                            best = (w, s.id, lid)
                if best is None:
                    break
                w, sid, lid = best
                next(x for x in prj.supports if x.id == sid).kind = "spring"
                loop._evaluate(prj, routes, std, net)
                changed = True
                log.append({"network": net[0].id, "line": lid, "iteration": 0, "kind": "spring",
                            "action": f"support {sid.rsplit('-', 1)[-1]} next to an overloaded nozzle changed to a spring / constant support",
                            "worst_before": round(float(base), 3), "worst_after": round(float(w), 3)})
    return analysis.analyze(prj, routes, std) if changed else result


def sup_run(prj, ln, rt, std):
    from .. import supports as sup
    return sup.Run(prj, ln, rt, std)


def _vertical_at(prj, ln, rt, std, s) -> bool:
    return sup_run(prj, ln, rt, std).vertical(s)
