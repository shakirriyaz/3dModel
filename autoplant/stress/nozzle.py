"""Equipment nozzle allowable loads and flange leakage.

Nozzle allowables, in order of priority: the nozzle's own `allow_force_n` / `allow_moment_nm` (vendor data, API 610 table, WRC 107/297 result);
the design-rule table `nozzle_allow_per_nps` by equipment kind (N and N*m per inch of pipe NPS); the global `nozzle_force_limit_n` / `nozzle_moment_limit_nm`.
A limit of None means "not checked". The loads are the piping reactions in the operating case (rigid-nozzle assumption: equipment growth is not included).
This is a resultant-force / resultant-moment screening check - NOT the API 610 / 617 / 661 / 650 sum rules, and not a local shell stress (WRC 107 / 297 / FEA).

Flange leakage, equivalent-pressure method (Kellogg / ASME VIII App. 2 style):  P_eq = P + 16 M / (pi G^3) + 4 F / (pi G^2)  <=  rated pressure of the flange class at
the design temperature (the spec's rating, B16.5 table or `project.pt_ratings`). G = gasket reaction diameter, estimated as `flange_g_factor` x pipe OD.
Checked at the equipment nozzle flanges; flanges at valves and in the line are not evaluated (their loads are not extracted)."""
from __future__ import annotations
import math
from ..model import split_ref


def _nozzle(prj, ref):
    try:
        eid, nid = split_ref(ref)
        eq = prj.eq(eid)
    except KeyError:
        return None, None
    return eq, next((n for n in eq.nozzles if n.id == nid), None)


def limits(prj, std, n: dict):
    """(force limit N | None, moment limit N*m | None) for a nozzle result entry of StressResult.nozzles."""
    eq, nz = _nozzle(prj, n["ref"])
    ln = next((l for l in prj.lines if l.id == n["line"]), None)
    nps = (nz.nps if nz is not None and nz.nps else (ln.nps if ln is not None else 0.0))
    F = nz.allow_force_n if nz is not None else None
    M = nz.allow_moment_nm if nz is not None else None
    table = prj.nozzle_allow_per_nps or prj.nozzle_allow_per_nps or std.nozzle_allow_per_nps or prj.nozzle_allow_per_nps
    if eq is not None and eq.kind in table and nps:
        f_in, m_in = table[eq.kind]
        F = F if F is not None else f_in * nps
        M = M if M is not None else m_in * nps
    return (F if F is not None else std.nozzle_force_limit_n), (M if M is not None else std.nozzle_moment_limit_nm)


def any_limits(prj, std) -> bool:
    return bool(std.nozzle_force_limit_n or std.nozzle_moment_limit_nm or std.nozzle_allow_per_nps or prj.nozzle_allow_per_nps
                or any(nz.allow_force_n or nz.allow_moment_nm for e in prj.equipment for nz in e.nozzles))


def ratio(prj, std, n: dict) -> float:
    F, M = limits(prj, std, n)
    r = 0.0
    if F:
        r = max(r, n["F_ope_n"] / F)
    if M:
        r = max(r, n["M_ope_nm"] / M)
    return r


def flange_leakage(prj, std, n: dict):
    """-> dict(p_eq_bar, rating_bar, cls, G) or None when the class / pressure is unknown."""
    from ..design import ratings as rt
    ln = next((l for l in prj.lines if l.id == n["line"]), None)
    if ln is None or ln.design_pressure_bar is None:
        return None
    spec = prj.spec_view(ln.spec).spec
    cls = rt.class_of(spec.rating if spec else "")
    if cls is None or (spec and not rt.is_carbon(spec.material) and not prj.pt_ratings):
        return None
    T = ln.design_temp_c if ln.design_temp_c is not None else (std.default_design_temp_c if std.default_design_temp_c is not None else 20.0)
    G = std.flange_g_factor * prj.dims(ln).od
    p_eq = ln.design_pressure_bar * 0.1 + 16.0 * n["M_bend_nm"] * 1000.0 / (math.pi * G ** 3) + 4.0 * n["F_axial_n"] / (math.pi * G ** 2)         # MPa
    return {"p_eq_bar": p_eq * 10.0, "rating_bar": rt.rating_bar(cls, T, prj.pt_ratings or None), "cls": cls, "G": G}
