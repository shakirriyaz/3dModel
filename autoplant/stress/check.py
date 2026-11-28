"""QC gates from the stress analysis."""
from __future__ import annotations
import math
from ..model import Project, Route, QCItem
from ..standards import Profile
from .. import supports as sup
from . import analysis


def recommended_leg(prj: Project, ln, rt: Route, std: Profile, ls) -> tuple[float, float]:
    """Growth of the longest straight run and the guided-cantilever offset leg that would absorb it:  L = sqrt(3 E D d / SA)."""
    run = sup.Run(prj, ln, rt, std)
    best = 0.0
    i = 0
    while i < len(run.pts) - 1:
        j = i
        while j + 1 < len(run.pts) - 1 and sup._same_axis(run.pts[j], run.pts[j + 1], run.pts[j + 2]):
            j += 1
        best = max(best, run.cum[j + 1] - run.cum[i])
        i = j + 1
    from . import materials
    tbl, _ = materials.table_for(prj.spec_view(ln.spec).spec.material if prj.spec_view(ln.spec).spec else "",
                                 prj.spec_view(ln.spec).spec.material_data if prj.spec_view(ln.spec).spec else None)
    T = ls.temp_c if ls.temp_c is not None else prj.install_temp_c
    prop = materials.properties(tbl, T)
    growth = prop["alpha"] * (T - prj.install_temp_c) * best
    sa = max(1.25 * (ls.sc + ls.sh) - ls.r_sus * ls.sh, 1.0)
    leg = math.sqrt(3.0 * prop["E_cold"] * prj.dims(ln).od * abs(growth) / sa)
    return growth, leg


def check(prj: Project, routes: dict, std: Profile, res: analysis.StressResult, log: list | None = None) -> list[QCItem]:
    items: list[QCItem] = []
    if not std.stress_enabled or res is None:
        return items

    def add(check_, sev, subj, msg, at=None):
        items.append(QCItem(check=check_, severity=sev, subject=subj, message=msg,
                            at=None if at is None else tuple(round(v, 1) for v in at), key=f"{check_}|{subj}|{msg}"))
    by = {l.id: l for l in prj.lines}
    no_temp = [l.id for l in prj.lines if l.design_temp_c is None and std.default_design_temp_c is None]
    if no_temp:
        add("stress_conditions", "warning", "stress", f"{len(no_temp)} line(s) have no design temperature - the thermal/expansion case is not evaluated for them "
            "(set a temperature per line or a default in the design rules)")
    for lid, ls in res.lines.items():
        ln = by.get(lid)
        if ln is None:
            continue
        if ls.note:
            add("stress_model", "warning", lid, f"stress model could not be solved: {ls.note}")
            continue
        if ls.r_sus > 1.0:
            s, p = ls.worst_sus
            add("stress_sustained", "error", lid, f"sustained stress is {ls.r_sus:.0%} of the allowable Sh={ls.sh:.0f} MPa (weight + pressure) at s={s / 1000:.1f} m - add supports or reduce spans", p)
        if ls.r_exp > 1.0:
            s, p = ls.worst_exp
            growth, leg = recommended_leg(prj, ln, routes[lid], std, ls)
            add("stress_expansion", "error", lid, f"expansion stress is {ls.r_exp:.0%} of the allowable at s={s / 1000:.1f} m (T={ls.temp_c:g} C): releasing supports does not fix it - "
                f"add flexibility (expansion offset/loop; thermal growth of the longest run ~{growth:.0f} mm needs an offset leg of about {leg / 1000:.1f} m)", p)
        if ls.sag_mm > std.sag_limit_mm + 1e-6:
            add("stress_sag", "error", lid, f"sag between supports is {ls.sag_mm:.1f} mm (limit {std.sag_limit_mm:.1f} mm)")
    for n in res.nozzles:
        if std.nozzle_force_limit_n and n["F_ope_n"] > std.nozzle_force_limit_n:
            add("stress_nozzle", "error", n["line"], f"force on nozzle {n['ref']} is {n['F_ope_n'] / 1000:.1f} kN (limit {std.nozzle_force_limit_n / 1000:.1f} kN)")
        if std.nozzle_moment_limit_nm and n["M_ope_nm"] > std.nozzle_moment_limit_nm:
            add("stress_nozzle", "error", n["line"], f"moment on nozzle {n['ref']} is {n['M_ope_nm']:.0f} Nm (limit {std.nozzle_moment_limit_nm:.0f} Nm)")
    lifted = {}
    for tag, v in res.supports.items():
        if v.get("lift_off") and v["kind"] in ("rest", "guide"):
            lifted.setdefault(v["line"], []).append(tag)
    if lifted:
        n = sum(len(v) for v in lifted.values())
        add("stress_liftoff", "warning", "stress", f"{n} rest support(s) on {len(lifted)} line(s) lift off in the operating case (they carry no load when hot): "
            + ", ".join(sorted(lifted)[:5]) + (" ..." if len(lifted) > 5 else ""))
    ext = prj.stress_external or {}
    for lid, v in ext.get("lines", {}).items():
        for key, label in (("sustained_ratio", "sustained"), ("expansion_ratio", "expansion")):
            r = v.get(key)
            if r is not None and r > 1.0:
                add("stress_external", "error", lid, f"external analysis ({ext.get('source', '')}): {label} stress ratio {r:.2f} exceeds 1.0")
    from . import external
    return items
