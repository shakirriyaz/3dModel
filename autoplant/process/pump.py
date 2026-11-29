"""Pump NPSH available on suction lines.

NPSHa = (P_source,abs - P_vapour) / (rho g)  +  static head (liquid level - pump suction nozzle)  -  suction line friction loss  -  entrance loss (K = 0.5)
for the line that ends at a pump nozzle, with the liquid level and source pressure of the equipment at its start (`liquid_level_mm`, `operating_pressure_bar`; the level defaults to half
the vessel height - an ASSUMPTION that is reported). Needs the line's flow, vapour pressure and the pump's `npshr_m`. Margin: `npsh_margin_m` (placeholder 1 m).
Not covered: pumps in parallel sharing a suction header, vortex breakers / minimum level, flashing liquids close to their bubble point (use a margin), transient NPSH."""
from __future__ import annotations
from .. import supports as sup
from ..design import hydraulics as hy

G = 9.81


def npsh_available(prj, routes, std, ln) -> dict | None:
    if ln.to.startswith("@") or not ln.flow_m3h or ln.vapor_pressure_bar is None:
        return None
    eid = ln.to.split(".")[0]
    pump = next((e for e in prj.equipment if e.id == eid and e.kind == "pump"), None)
    rt = routes.get(ln.id)
    if pump is None or rt is None or rt.status != "routed" or ln.from_.startswith("@"):
        return None
    src = next((e for e in prj.equipment if e.id == ln.from_.split(".")[0]), None)
    if src is None:
        return None
    dm = prj.dims(ln)
    d_in = dm.od - 2 * dm.wall
    rho = sup.density_for(ln.service, std)
    eq = hy.equivalent_length_m(rt.points, ln.valves, d_in)
    h = hy.evaluate(ln.flow_m3h, d_in, rho, ln.service, eq)
    (_, _, z0), (_, _, z1) = src.box()
    assumed = src.liquid_level_mm is None
    level = src.liquid_level_mm if src.liquid_level_mm is not None else z0 + 0.5 * (z1 - z0)
    z_pump = rt.points[-1][2]
    p_src = ((src.operating_pressure_bar or 0.0) + 1.01325)
    head_p = (p_src - ln.vapor_pressure_bar) * 1e5 / (rho * G)
    static = (level - z_pump) / 1000.0
    loss = h["dp_bar"] * 1e5 / (rho * G)
    entrance = 0.5 * h["velocity_ms"] ** 2 / (2 * G)
    return {"npsha_m": head_p + static - loss - entrance, "pressure_head_m": head_p, "static_m": static, "friction_m": loss, "entrance_m": entrance,
            "level_assumed": assumed, "pump": pump.id, "npshr_m": pump.npshr_m}
