"""HVAC of the substation / control building: cooling load, package air-handling units (N+1), supply duct trunk and branches at ceiling level, diffusers,
outside-air / pressurisation of the control room, fan power and duct velocity / ceiling-void checks.

Load        switchgear / transformer losses (1.5 % of the installed kW + 3 kW), control room equipment 12 kW, 4 people (120 W each), envelope + solar 60 W/m2 of floor.
Units       standard capacities 17.5 / 35 / 52.5 / 70 / 105 / 140 kW, duty units sized so that the load is carried with one unit out of service (N+1).
Air         supply flow = Q / (rho cp dT), dT = 10 K; trunk <= 6 m/s, branches <= 4 m/s, rectangular ducts 300 mm deep (aspect <= 4), diffusers 0.15-0.25 m3/s each.
Pressurisation  control room positive (50 Pa): outside air = max(10 L/s per person, 0.5 air changes per hour).
Not modelled: psychrometrics / latent load, return air and extract ducts, fire dampers, acoustic limits, chilled-water plant, refrigerant pipework, gas-tight dampers for the hazardous-area rule."""
from __future__ import annotations
import math
from .common import Space, box

UNITS_KW = [17.5, 35.0, 52.5, 70.0, 105.0, 140.0]
RHO_CP = 1.2 * 1.005             # kJ/m3 K
DT = 10.0
V_TRUNK, V_BRANCH = 6.0, 4.0
DUCT_H = 300.0
CEILING_VOID = 600.0             # between the duct top and the roof / structure
DIFFUSER_FLOW = 0.20             # m3/s
FAN_ETA = 0.6
DP_PA = 350.0                    # allowance: duct friction + fittings + filters + coil


def _size(flow, v):
    """Rectangular duct (w x DUCT_H) for flow m3/s at velocity v: width rounded up to 50 mm; deeper when the aspect ratio would exceed 4."""
    a = flow / v
    h = DUCT_H
    w = math.ceil(a / (h / 1000.0) * 1000.0 / 50.0) * 50.0
    while w / h > 4.0 and h < 800.0:
        h += 100.0
        w = math.ceil(a / (h / 1000.0) * 1000.0 / 50.0) * 50.0
    return w, h


def generate(prj, std, space: Space, building: dict, ele: dict) -> dict:
    if not building:
        return {}
    lo, hi = building["lo"], building["hi"]
    area = (hi[0] - lo[0]) * (hi[1] - lo[1]) / 1e6
    kw_inst = float(ele.get("loads_kw", 0.0))
    q_sw = 0.015 * kw_inst + 3.0
    q_cr = 12.0 + 4 * 0.12
    q_env = 0.060 * area
    Q = q_sw + q_cr + q_env
    n_duty = 1
    while True:
        cap = next((c for c in UNITS_KW if c * n_duty >= Q), None)
        if cap is not None:
            break
        n_duty += 1
    n_units = n_duty + 1
    # prefer the smallest standard size that lets (n-1) units carry the load, with at most 3 duty units
    best = None
    for n in (1, 2, 3):
        c = next((c for c in UNITS_KW if c * n >= Q), None)
        if c is not None:
            best = (n, c)
            break
    n_duty, cap = best if best else (n_duty, cap)
    n_units = n_duty + 1
    flow_unit = cap / (RHO_CP * DT)
    flow_total = flow_unit * n_duty
    room_cr = next(r for r in building["rooms"] if r["name"].startswith("control"))
    vol_cr = (room_cr["hi"][0] - room_cr["lo"][0]) * (room_cr["hi"][1] - room_cr["lo"][1]) * (building["height"]) / 1e9
    oa = max(4 * 0.010, 0.5 * vol_cr / 3600.0)
    wall_x = building["lo"][0] if building["side"] == "east" else building["hi"][0]
    # AHU pad: on the long outside wall away from the plant, units side by side
    ahu = []
    yard_side = -1 if building["centre"][1] <= 0 else 1
    cy = building["centre"][1]
    y_wall = (lo[1] if yard_side < 0 else hi[1])
    for k in range(n_units):
        ux = lo[0] + 1500.0 + k * 3000.0
        uy = y_wall + yard_side * 1500.0
        b = box((ux - 1250.0, uy - 750.0, 0.0), (ux + 1250.0, uy + 750.0, 1900.0))
        ok = space.clear(b, 500.0)
        ahu.append({"id": f"AHU-{k + 1:02d}", "role": "duty" if k < n_duty else "standby", "kw": cap, "flow_m3s": round(flow_unit, 2), "lo": list(b[0]), "hi": list(b[1]), "clear": ok,
                    "fan_kw": round(flow_unit * DP_PA / FAN_ETA / 1000.0, 2), "wall_pos": [ux, y_wall, 3300.0]})
        if ok:
            space.add(f"AHU-{k + 1:02d}", b)
    # supply trunk along the building length at ceiling level, branches to diffusers
    zt = building["height"] - CEILING_VOID
    trunk_y = cy
    w_t, h_t = _size(flow_total, V_TRUNK)
    ducts = [{"id": "DT-01", "kind": "supply trunk", "a": [lo[0] + 300.0, trunk_y, zt - h_t / 2], "b": [hi[0] - 300.0, trunk_y, zt - h_t / 2], "w": w_t, "h": h_t, "flow_m3s": round(flow_total, 2),
              "velocity_ms": round(flow_total / (w_t * h_t / 1e6), 1)}]
    diffs = []
    nd = max(2, math.ceil(flow_total / DIFFUSER_FLOW))
    per_side = [math.ceil(nd / 2), nd // 2]
    k = 0
    L = (hi[0] - lo[0]) - 1600.0
    for side, cnt in zip((1, -1), per_side):
        for j in range(cnt):
            x = lo[0] + 800.0 + L * (j + 0.5) / max(cnt, 1)
            fl = flow_total / nd
            bw, bh = _size(fl, V_BRANCH)
            bw = max(bw, 200.0)
            ya = trunk_y + side * (w_t / 2 if False else 0.0)
            yb = trunk_y + side * ((hi[1] - lo[1]) / 4.0)
            k += 1
            ducts.append({"id": f"DB-{k:02d}", "kind": "supply branch", "a": [x, trunk_y, zt - bh / 2], "b": [x, yb, zt - bh / 2], "w": bw, "h": bh, "flow_m3s": round(fl, 2),
                          "velocity_ms": round(fl / (bw * bh / 1e6), 1)})
            diffs.append({"id": f"DF-{k:02d}", "pos": [x, yb, zt - bh], "flow_m3s": round(fl, 2), "room": "switchgear / MCC room" if x < room_cr["lo"][0] else "control / instrument room"})
    return {"load_kw": {"switchgear": round(q_sw, 1), "control_room": round(q_cr, 1), "envelope": round(q_env, 1), "total": round(Q, 1)}, "units": ahu, "n_duty": n_duty,
            "supply_flow_m3s": round(flow_total, 2), "outside_air_m3s": round(oa, 3), "ducts": ducts, "diffusers": diffs, "ceiling_z": zt, "fan_kw_total": round(sum(a["fan_kw"] for a in ahu if a["role"] == "duty"), 2),
            "pressurisation_pa": 50}


def check(prj, routes, std, svc) -> list:
    from ..model import QCItem
    items = []

    def add(sev, subj, msg):
        items.append(QCItem(check="hvac", severity=sev, subject=subj, message=msg, key=f"hvac|{subj}|{msg}"))
    h = svc.get("hvac") or {}
    if not h:
        return items
    for a in h["units"]:
        if not a["clear"]:
            add("warning", a["id"], f"{a['id']}: the unit pad is not clear of other objects")
    for d in h["ducts"]:
        lim = V_TRUNK if d["kind"] == "supply trunk" else V_BRANCH
        if d["velocity_ms"] > lim + 0.05:
            add("warning", d["id"], f"{d['id']}: velocity {d['velocity_ms']} m/s above {lim} m/s")
        if h["ceiling_z"] - d["h"] < 2700.0:
            add("warning", d["id"], f"{d['id']}: duct underside at {h['ceiling_z'] - d['h']:.0f} mm leaves less than 2.7 m headroom")
    if h["supply_flow_m3s"] < h["outside_air_m3s"]:
        add("error", "HVAC", "outside air exceeds the supply flow")
    return items
