"""QC gates from the stress analysis."""
from __future__ import annotations
import math
from ..model import Project, Route, QCItem
from ..standards import Profile
from .. import supports as sup
from . import analysis


LIFTOFF_MARGIN = 0.8


def _code_rule(prj):
    from . import code as _code
    return _code.rule_for(prj)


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
    from . import code as _code
    sa = max(_code.rule_for(prj).allowable_expansion(ls.sc, ls.sh, ls.r_sus * ls.sh), 1.0)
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
                f"add flexibility (expansion offset/loop; thermal growth of the longest run ~{growth:.0f} mm needs an offset leg of about {leg / 1000:.1f} m, or an axial expansion joint with main anchors and a movement capacity of at least {abs(growth):.0f} mm)", p)
        if ls.sag_mm > std.sag_limit_mm + 1e-6:
            add("stress_sag", "error", lid, f"sag between supports is {ls.sag_mm:.1f} mm (limit {std.sag_limit_mm:.1f} mm)")
    from . import nozzle as nzl
    for n in res.nozzles:
        F_lim, M_lim = nzl.limits(prj, std, n)
        if F_lim and n["F_ope_n"] > F_lim:
            add("stress_nozzle", "error", n["line"], f"force on nozzle {n['ref']} is {n['F_ope_n'] / 1000:.1f} kN (allowable {F_lim / 1000:.1f} kN)")
        if M_lim and n["M_ope_nm"] > M_lim:
            add("stress_nozzle", "error", n["line"], f"moment on nozzle {n['ref']} is {n['M_ope_nm']:.0f} Nm (allowable {M_lim:.0f} Nm)")
        fl = nzl.flange_leakage(prj, std, n)
        if fl is not None and fl["p_eq_bar"] > fl["rating_bar"] + 1e-9:
            add("flange_leakage", "error", n["line"], f"flange at nozzle {n['ref']}: equivalent pressure {fl['p_eq_bar']:.1f} bar (design pressure + pipe loads F={n['F_axial_n'] / 1000:.1f} kN, "
                f"M={n['M_bend_nm']:.0f} Nm on G={fl['G']:.0f} mm) exceeds the Class {fl['cls']} rating {fl['rating_bar']:.1f} bar - reduce the nozzle loads or use a higher class")
    for j in res.joints:
        mov = abs(j["axial_mm"])
        if mov > j["capacity_mm"] + 1e-9:
            add("expansion_joint", "error", j["line"], f"expansion joint at s={j['s'] / 1000:.1f} m moves {j['axial_mm']:+.1f} mm axially, more than its capacity {j['capacity_mm']:g} mm")
        if j["lateral_mm"] > std.ej_lateral_capacity_fraction * j["capacity_mm"] + 1e-9:
            add("expansion_joint", "error", j["line"], f"expansion joint at s={j['s'] / 1000:.1f} m moves {j['lateral_mm']:.1f} mm laterally, more than {std.ej_lateral_capacity_fraction:g} x its axial capacity")
        if j["thrust_n"] > 1000.0 and not any(s.line == j["line"] and s.kind == "anchor" for s in prj.supports):
            add("expansion_joint", "warning", j["line"], f"expansion joint at s={j['s'] / 1000:.1f} m has a pressure thrust of {j['thrust_n'] / 1000:.1f} kN and the line has no main anchor: "
                f"the nozzles carry it - add anchors on both sides of the joint")
    lifted = {}
    for tag, v in res.supports.items():
        if v.get("lift_off") and v["kind"] in ("rest", "guide"):
            lifted.setdefault(v["line"], []).append(tag)
    # A support that lifts off when hot is acceptable when the operating state it leaves is still comfortably within limits: the model solves that state
    # with the lifted supports inactive, so sustained / expansion stress and sag already include the loss. Report a line only when it has little margin left.
    bad = {}
    for lid, tags in lifted.items():
        ls = res.lines.get(lid)
        if ls is None or max(ls.r_sus, ls.r_exp) > LIFTOFF_MARGIN or ls.sag_mm > LIFTOFF_MARGIN * std.sag_limit_mm:
            bad[lid] = tags
    if bad:
        n = sum(len(v) for v in bad.values())
        add("stress_liftoff", "warning", "stress", f"{n} rest support(s) on {len(bad)} line(s) lift off in the operating case and the line has less than 20% margin left (stress ratio or sag above 0.8): "
            + ", ".join(sorted(bad)[:5]) + (" ..." if len(bad) > 5 else ""))
    # ---- springs, occasional loads, snubbers
    for tag, v in res.supports.items():
        if v["kind"] in ("spring", "constant"):
            if v["kind"] == "spring" and v.get("variability", 0.0) > std.spring_variability_limit + 1e-6:
                add("spring_variability", "warning", v["line"], f"{tag}: spring load variability {v['variability']:.0%} exceeds {std.spring_variability_limit:.0%} - use a constant-effort support")
            sp_ = next((s for s in prj.supports if s.id == tag), None)
            if sp_ is not None and sp_.hot_load_n <= 0:
                add("spring_design", "error", v["line"], f"{tag}: spring support has no hot load (analysis could not design it)")
        if v["kind"] == "snubber":
            sp_ = next((s for s in prj.supports if s.id == tag), None)
            if v["occ_load_n"] > 250000.0:
                add("snubber_capacity", "error", v["line"], f"{tag}: snubber load {v['occ_load_n'] / 1000:.0f} kN exceeds the largest generic snubber (250 kN) - restructure the line or use several snubbers")
            if v["travel_axis_mm"] > 0.8 * std.snubber_stroke_mm:
                add("snubber_travel", "error", v["line"], f"{tag}: thermal movement along the snubber axis is {v['travel_axis_mm']:.0f} mm - exceeds 80 % of its stroke "
                    f"({std.snubber_stroke_mm:g} mm); it would bind in operation", sp_.pos if sp_ else None)
            if v["occ_load_n"] < 1.0:
                add("snubber_idle", "warning", v["line"], f"{tag}: snubber carries no load in any occasional case - remove it")
    steel = [s for s in prj.supports if s.kind == "snubber" and s.mounting == "needs_steel"]
    if steel:
        add("snubber_structure", "warning", "stress", f"{len(steel)} snubber(s) need supporting steel that is not in the model: " + ", ".join(s.id for s in steel[:5]) + (" ..." if len(steel) > 5 else ""),
            steel[0].pos)
    if res.occ_enabled:
        for lid, ls in res.lines.items():
            if ls.r_occ > 1.0 and lid in by:
                s, p, case = ls.worst_occ
                add("stress_occasional", "error", lid, f"sustained + occasional stress is {ls.r_occ:.0%} of {_code_rule(prj).occ_k(std):g} x the sustained limit at s={s / 1000:.1f} m ({case}) - "
                    f"add snubbers / restraints or stiffen the line", p)
        for n in res.nozzles:
            F_lim, _ = nzl.limits(prj, std, n)
            k_ = _code_rule(prj).occ_k(std)
            if F_lim and n.get("F_occ_n", 0.0) > F_lim * k_:
                add("stress_nozzle", "error", n["line"], f"occasional force on nozzle {n['ref']} is {n['F_occ_n'] / 1000:.1f} kN (limit {F_lim * k_ / 1000:.1f} kN)")
        for tr_ in res.transients:
            if tr_["type"] != "valve_closure":
                continue
            ln = by.get(tr_["line"])
            pd_ = (ln.design_pressure_bar if ln is not None and ln.design_pressure_bar is not None else std.default_design_pressure_bar) or 0.0
            if pd_ <= 0:
                add("surge_pressure", "warning", tr_["line"], f"water hammer {tr_['id']}: surge {tr_['dp_peak_bar']:.1f} bar but the line has no design pressure - cannot check the surge limit")
            elif tr_["dp_peak_bar"] > (std.surge_pressure_factor - 1.0) * pd_:
                add("surge_pressure", "error", tr_["line"], f"water hammer {tr_['id']}: surge {tr_['dp_peak_bar']:.1f} bar on a design pressure of {pd_:g} barg exceeds the "
                    f"{std.surge_pressure_factor:g} x limit ({(std.surge_pressure_factor - 1.0) * pd_:.1f} bar of surge) - close slower than {tr_['critical_time_s']:.2f} s x more, "
                    f"reduce the velocity or add surge protection (accumulator, relief, slow-closing valve)")
        for m in res.modal:
            f1 = m["freqs"][0] if m["freqs"] else 0.0
            if f1 < std.rs_min_frequency_hz:
                add("stress_modal", "warning", m["network"], f"fundamental frequency of the network is {f1:.2f} Hz (below {std.rs_min_frequency_hz:g} Hz): flexible, large spectral response - add guides / supports")
            low = [k for k, v in m["mass_fraction"].items() if v < std.rs_min_mass_fraction]
            if low:
                add("stress_modal", "warning", m["network"], f"the {m['n_modes']} modes up to {m['cutoff_hz']:g} Hz carry only "
                    + ", ".join(f"{m['mass_fraction'][k]:.0%} of the mass in {k.upper()}" for k in low) + " - the rest is covered by the missing-mass (ZPA) correction")
        for note in res.occ_notes:
            add("stress_occasional", "warning", "stress", note)
    elif res.occ_notes:
        for note in res.occ_notes:
            add("spring_design", "warning", "stress", note)
    if res.hydro_enabled:
        for lid, ls in res.lines.items():
            if ls.r_hydro > 1.0 and lid in by:
                s, p = ls.worst_hydro
                add("stress_hydrotest", "error", lid, f"hydrotest stress (water-filled weight + {std.hydro_pressure_factor:g} x design pressure) is {ls.r_hydro:.0%} of the limit "
                    f"{std.hydro_stress_factor:g} x Sc={ls.sc:.0f} MPa at s={s / 1000:.1f} m - add temporary supports for the test or more permanent ones", p)
        sp_ = [t_ for t_, v in res.supports.items() if v["kind"] in ("spring", "constant")]
        if sp_:
            add("stress_hydrotest", "warning", "stress", f"{len(sp_)} spring / constant support(s) must be pinned (travel stops) during the hydrotest: " + ", ".join(sp_[:5]) + (" ..." if len(sp_) > 5 else ""))
    ext = prj.stress_external or {}
    for lid, v in ext.get("lines", {}).items():
        for key, label in (("sustained_ratio", "sustained"), ("expansion_ratio", "expansion")):
            r = v.get(key)
            if r is not None and r > 1.0:
                add("stress_external", "error", lid, f"external analysis ({ext.get('source', '')}): {label} stress ratio {r:.2f} exceeds 1.0")
    from . import external
    return items
