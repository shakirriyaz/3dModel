"""QC checks and the design schedule for pressure design (wall thickness, flange rating) and line sizing."""
from __future__ import annotations
import math
from ..model import Project, QCItem
from ..standards import Profile
from .. import catalog, supports as sup
from . import thickness as th, ratings as rt, hydraulics as hy
from ..stress import materials


def _temp(ln, std):
    return ln.design_temp_c if ln.design_temp_c is not None else std.default_design_temp_c


def _pressure(ln, std):
    return ln.design_pressure_bar if ln.design_pressure_bar is not None else (std.default_design_pressure_bar or None)


def line_data(prj: Project, routes: dict, std: Profile, ln) -> dict:
    sv = prj.spec_view(ln.spec)
    spec = sv.spec
    dm = prj.dims(ln)
    T, P = _temp(ln, std), _pressure(ln, std)
    mat = spec.material if spec else ""
    austenitic = not rt.is_carbon(mat) and any(k in mat.lower() for k in ("316", "304", "321", "347", "stainless"))
    tbl, src = materials.table_for(mat, spec.material_data if spec else None)
    prop = materials.properties(tbl, T if T is not None else prj.install_temp_c)
    ca = ln.corrosion_mm if ln.corrosion_mm is not None else (spec.corrosion_allowance if spec and spec.corrosion_allowance else std.default_corrosion_mm)
    out = {"line": ln.id, "nps": ln.nps, "spec": ln.spec, "od": dm.od, "wall": dm.wall, "temp_c": T, "pressure_bar": P, "S_mpa": prop["Sh"], "material_source": src,
           "corrosion_mm": ca, "austenitic": austenitic, "material": mat}
    if P:
        t_p = th.required_thickness(P, dm.od, prop["Sh"], T if T is not None else 20.0, std.joint_quality_factor, 1.0, austenitic)
        t_nom = th.nominal_required(t_p, ca)
        out.update(t_pressure=t_p, t_required_nominal=t_nom, margin_pct=100.0 * (dm.wall / t_nom - 1.0), schedule_needed=th.schedule_for(ln.nps, t_nom),
                   mawp_bar=th.max_pressure(dm.wall, dm.od, prop["Sh"], T if T is not None else 20.0, ca, std.joint_quality_factor, austenitic))
        cls = rt.class_of(spec.rating if spec else "")
        out["rating_class"] = cls
        if cls is not None and rt.is_carbon(mat):
            out["rating_bar"] = rt.rating_bar(cls, T if T is not None else 20.0, prj.pt_ratings or None)
            out["class_needed"] = rt.lowest_class_for(P, T if T is not None else 20.0, prj.pt_ratings or None)
    rtt = routes.get(ln.id)
    if ln.flow_m3h and rtt is not None and rtt.status == "routed":
        d_in = dm.od - 2 * dm.wall
        rho = sup.density_for(ln.service, std)
        eq = hy.equivalent_length_m(rtt.points, ln.valves, d_in)
        out.update(hy.evaluate(ln.flow_m3h, d_in, rho, ln.service, eq))
        out.update(phase=hy.phase(ln.service), density=rho, equiv_length_m=eq)
    return out


def _limits(d: dict, std: Profile):
    if d["phase"] == "gas":
        return min(std.max_velocity_gas_ms, d["erosional_ms"]), None
    return min(std.max_velocity_liquid_ms, d["erosional_ms"]), std.max_dp_liquid_bar_100m


def _sizing_issues(d: dict, std: Profile):
    vmax, dpmax = _limits(d, std)
    out = []
    if d["velocity_ms"] > vmax:
        out.append(f"velocity {d['velocity_ms']:.1f} m/s exceeds {vmax:.1f} m/s" + (" (erosional / API RP 14E)" if abs(vmax - d["erosional_ms"]) < 1e-9 else ""))
    if dpmax is not None and d["dp_bar_per_100m"] > dpmax:
        out.append(f"pressure drop {d['dp_bar_per_100m']:.2f} bar/100 m exceeds {dpmax:g}")
    if d["phase"] == "gas":
        pabs = (d.get("pressure_bar") or 0.0) + 1.013
        if pabs > 0 and d["dp_bar"] > std.max_dp_gas_fraction * pabs:
            out.append(f"line pressure drop {d['dp_bar']:.2f} bar is more than {std.max_dp_gas_fraction:.0%} of the absolute pressure")
    if d["phase"] == "liquid" and d["velocity_ms"] < std.min_velocity_ms:
        out.append(f"velocity {d['velocity_ms']:.2f} m/s is below {std.min_velocity_ms:g} m/s (solids settling)")
    return out


def recommended_nps(prj: Project, ln, std: Profile):
    """Smallest standard size that meets the velocity / pressure-drop limits for the line's flow (None without flow)."""
    if not ln.flow_m3h:
        return None
    rho = sup.density_for(ln.service, std)
    ph = hy.phase(ln.service)
    for nps in sorted(catalog.PIPE_OD):
        d_in = catalog.od(nps) - 2 * catalog.wall(nps)
        L = 30.0 + 0.0                          # equivalent length unknown before routing: use the 100 m basis of the limits
        e = hy.evaluate(ln.flow_m3h, d_in, rho, ln.service, L)
        e.update(phase=ph, pressure_bar=_pressure(ln, std) or 0.0)
        if not _sizing_issues({**e, "dp_bar": e["dp_bar_per_100m"] * 0.3}, std) or nps == max(catalog.PIPE_OD):
            return nps
    return None


def rows(prj: Project, routes: dict, std: Profile) -> list[dict]:
    out = []
    for ln in prj.lines:
        d = line_data(prj, routes, std, ln)
        out.append({"line": ln.id, "spec": ln.spec, "nps": ln.nps, "od_mm": d["od"], "wall_mm": d["wall"],
                    "design_T_C": "" if d["temp_c"] is None else d["temp_c"], "design_P_barg": "" if not d["pressure_bar"] else d["pressure_bar"],
                    "allowable_S_MPa": round(d["S_mpa"], 1), "corrosion_mm": d["corrosion_mm"],
                    "pressure_thickness_mm": round(d["t_pressure"], 2) if "t_pressure" in d else "", "required_nominal_mm": round(d["t_required_nominal"], 2) if "t_required_nominal" in d else "",
                    "wall_margin_pct": round(d["margin_pct"], 0) if "margin_pct" in d else "", "MAWP_barg": round(d["mawp_bar"], 1) if "mawp_bar" in d else "",
                    "min_schedule": d["schedule_needed"][0] if d.get("schedule_needed") else ("none up to Sch 160" if "t_required_nominal" in d else ""),
                    "flange_class": d.get("rating_class") or "", "rating_at_T_barg": round(d["rating_bar"], 1) if "rating_bar" in d else "", "class_needed": d.get("class_needed") or "",
                    "flow_m3h": ln.flow_m3h or "", "velocity_ms": round(d["velocity_ms"], 2) if "velocity_ms" in d else "",
                    "erosional_ms": round(d["erosional_ms"], 1) if "erosional_ms" in d else "", "dp_bar_per_100m": round(d["dp_bar_per_100m"], 3) if "dp_bar_per_100m" in d else "",
                    "dp_total_bar": round(d["dp_bar"], 3) if "dp_bar" in d else "", "recommended_nps": recommended_nps(prj, ln, std) or "",
                    "material_data": d["material_source"]})
    return out


def check(prj: Project, routes: dict, std: Profile) -> list[QCItem]:
    items: list[QCItem] = []

    def add(check_, sev, subj, msg):
        items.append(QCItem(check=check_, severity=sev, subject=subj, message=msg, key=f"{check_}|{subj}|{msg}"))
    no_p, other_mat = [], []
    for ln in prj.lines:
        d = line_data(prj, routes, std, ln)
        if "t_pressure" not in d:
            no_p.append(ln.id)
        else:
            if d["margin_pct"] < 0:
                need = d["schedule_needed"]
                add("wall_thickness", "error", ln.id, f"wall {d['wall']:.2f} mm is thinner than the required {d['t_required_nominal']:.2f} mm nominal "
                    f"(pressure design {d['t_pressure']:.2f} + corrosion {d['corrosion_mm']:g} mm, 12.5 % mill tolerance; P={d['pressure_bar']:g} barg, T={d['temp_c'] if d['temp_c'] is not None else 'amb'} C, S={d['S_mpa']:.0f} MPa) - "
                    + (f"use at least {need[0]} ({need[1]:.2f} mm)" if need else "even Sch 160 is not enough: use a heavier pipe or a different material"))
            cls = d.get("rating_class")
            if "rating_bar" in d and d["pressure_bar"] > d["rating_bar"] + 1e-9:
                cn = d.get("class_needed")
                add("pressure_rating", "error", ln.id, f"design pressure {d['pressure_bar']:g} barg exceeds the Class {cls} rating {d['rating_bar']:.1f} barg at {d['temp_c'] if d['temp_c'] is not None else 20:g} C "
                    f"(B16.5 group 1.1 table) - " + (f"use Class {cn}" if cn else "no listed class is enough at this temperature"))
            elif cls is not None and not rt.is_carbon(d["material"]) and not prj.pt_ratings:
                other_mat.append(ln.id)
        if "velocity_ms" in d:
            for msg in _sizing_issues(d, std):
                add("line_sizing", "warning", ln.id, f"{msg} at {ln.flow_m3h:g} m3/h in NPS {ln.nps:g} - recommended NPS {recommended_nps(prj, ln, std):g} (run 'autosize' to apply)")
    if no_p:
        add("design_conditions", "warning", "design", f"{len(no_p)} line(s) have no design pressure - wall thickness and flange rating are not checked for them"
            + (": " + ", ".join(no_p[:4]) + (" ..." if len(no_p) > 4 else "")))
    if other_mat:
        add("pressure_rating", "warning", "design", f"{len(other_mat)} line(s) are not carbon steel: the built-in flange rating table (group 1.1) does not apply - import your ratings (project.pt_ratings)")
    return items


def steel_check(prj: Project, std: Profile) -> list[QCItem]:
    """QC of the steel design: members without an adequate listed section, high utilisation, modelled rack steel smaller than the required sections."""
    from . import steel
    from .. import rack as rackmod
    items: list[QCItem] = []
    rows = getattr(prj, "_steel", None) or []

    def add(check_, sev, subj, msg):
        items.append(QCItem(check=check_, severity=sev, subject=subj, message=msg, key=f"{check_}|{subj}|{msg}"))
    for r in rows:
        if r["section"] == "NONE":
            add("steel_design", "error", r["member"], f"{r['kind']} {r['member']}: no listed section carries {r['load_kN']} kN over {r['length_mm'] / 1000:.1f} m (utilisation {r['util']:.2f}) - add a bay / intermediate support or use a built-up section")
    beams = [r for r in rows if r["kind"] == "rack beam" and r["section"] != "NONE"]
    cols = [r for r in rows if r["kind"] == "rack column" and r["section"] != "NONE"]
    if beams:
        deep = max(beams, key=lambda r: steel.depth(r["section"]))
        if steel.depth(deep["section"]) > rackmod.BEAM_DEPTH + 1e-6:
            add("rack_steel_size", "warning", "rack", f"the rack beams in the 3D model are {rackmod.BEAM_DEPTH:.0f} mm deep (nominal); the loads need up to {deep['section']} ({deep['member']}) - the geometry is not resized")
    if cols:
        wide = max(cols, key=lambda r: steel.depth(r["section"]))
        if steel.depth(wide["section"]) > rackmod.COL + 1e-6:
            add("rack_steel_size", "warning", "rack", f"the rack columns in the 3D model are {rackmod.COL:.0f} mm (nominal); the loads need up to {wide['section']} ({wide['member']}) - the geometry is not resized")
    return items
