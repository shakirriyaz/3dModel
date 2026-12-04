"""Electrical: motor loads, the substation load list, power / instrument cable schedule with sizing, light masts and the hazardous-area basis.

Motors      pump kW from the hydraulic power (flow x differential pressure) / efficiency + 10 %, or from the discharge NPS when no flow is given; next standard rating.
Supply      <= 160 kW: 400 V direct-on-line; above: 6.6 kV (placeholder rule).  Full-load current: I = P / (sqrt3 U eta cos phi), eta 0.92, cos phi 0.87 (placeholder).
Cables      XLPE copper 3 core + earth in air on tray: current rating from a table, x derating (grouping / ambient) ; voltage drop (running <= 3 %, starting <= 15 %);
            instrument cables 1 pair 1.0 mm2 to the junction box, multipair multicables from the junction boxes to the control room marshalling.
Lighting    floodlight masts (6 m) on a 25 m pattern at the edge of the equipment rows, 250 W LED, 230 V, one feeder per 12 masts.
Hazardous   every field device and motor in the process area is listed with an Ex protection concept (placeholder: Zone 2, IIB T3) - the area classification drawing is an input.
Not modelled: short-circuit withstand, earth-fault loop impedance, protection settings, transformer / switchgear sizing beyond the load sum, cable pulling tensions."""
from __future__ import annotations
import math
from .common import Space, box

STD_KW = [0.37, 0.55, 0.75, 1.1, 1.5, 2.2, 3, 4, 5.5, 7.5, 11, 15, 18.5, 22, 30, 37, 45, 55, 75, 90, 110, 132, 160, 200, 250, 315, 400, 500]
KW_BY_NPS = [(2, 5.5), (3, 15), (4, 30), (6, 75), (8, 110), (10, 160), (12, 250), (99, 400)]
ETA_PUMP, ETA_MOTOR, COSPHI = 0.65, 0.92, 0.87
# XLPE Cu, 3 core, in air / on tray: size mm2, current A (30 C ambient), outer diameter mm, resistance ohm/km at 90 C
POWER_CABLES = [(2.5, 29, 14, 9.45), (4, 38, 15, 5.88), (6, 49, 17, 3.93), (10, 68, 19, 2.34), (16, 91, 22, 1.47), (25, 116, 26, 0.93), (35, 144, 28, 0.67), (50, 174, 32, 0.50),
                (70, 224, 36, 0.35), (95, 271, 41, 0.25), (120, 314, 45, 0.20), (150, 358, 50, 0.16), (185, 407, 55, 0.13), (240, 480, 61, 0.10), (300, 552, 68, 0.08)]
X_OHM_KM = 0.08
DERATING = 0.80
VD_RUN, VD_START = 3.0, 15.0
MULTIPAIR_OD = {1: 7, 6: 16, 12: 20, 24: 27, 36: 33, 48: 38}          # mm, 1.0 mm2 pairs, overall screen + armour


def motor_kw(prj, pump, disch) -> tuple[float, str]:
    if disch is not None and disch.flow_m3h:
        sup_p = 0.0
        for ln in prj.lines:
            if ln.to.startswith(pump.id):
                try:
                    sup_p = float(prj.eq(ln.from_.split(".")[0]).operating_pressure_bar or 0.0)
                except Exception:
                    pass
        dp = max(2.0, 0.8 * (disch.design_pressure_bar or 10.0) - sup_p)
        kw = disch.flow_m3h * dp / 36.0 / ETA_PUMP * 1.10
        basis = f"{disch.flow_m3h:g} m3/h x {dp:.1f} bar / {ETA_PUMP} + 10 %"
    else:
        nps = disch.nps if disch is not None else 4
        kw = next(k for n, k in KW_BY_NPS if nps <= n)
        basis = f"assumed from the discharge size NPS {nps:g} (no flow given)"
    return next((s for s in STD_KW if s >= kw), STD_KW[-1]), basis


def full_load_a(kw, u):
    return kw * 1000.0 / (math.sqrt(3) * u * ETA_MOTOR * COSPHI)


def size_power_cable(I, U, L_m):
    """Smallest listed size meeting the derated current, running and starting voltage drop.  Returns (row, vd_run %, vd_start %) or (None, ...)."""
    best = None
    for s, amp, od, r in POWER_CABLES:
        if amp * DERATING < I * 1.0:
            continue
        sinp = math.sqrt(1 - COSPHI ** 2)
        vd = math.sqrt(3) * I * L_m / 1000.0 * (r * COSPHI + X_OHM_KM * sinp) / U * 100.0
        vds = math.sqrt(3) * 6.0 * I * L_m / 1000.0 * (r * 0.30 + X_OHM_KM * 0.95) / U * 100.0
        best = ((s, amp, od, r), vd, vds)
        if vd <= VD_RUN and vds <= VD_START:
            return best
    return best if best else (None, 0.0, 0.0)


def generate(prj, routes, std, space: Space, building: dict, inst: list, jbs: list) -> dict:
    ele = {"motors": [], "cables": [], "masts": [], "loads_kw": 0.0}
    bld = building
    if not bld:
        return ele
    eq = {e.id: e for e in prj.equipment}
    n = 0
    for e in prj.equipment:
        if e.kind != "pump":
            continue
        disch = next((l for l in prj.lines if l.from_.split(".")[0] == e.id), None)
        kw, basis = motor_kw(prj, e, disch)
        U = 400.0 if kw <= 160 else 6600.0
        I = full_load_a(kw, U)
        (x0, y0, z0), (x1, y1, z1) = e.box()
        n += 1
        ele["motors"].append({"tag": f"M-{e.id}", "equipment": e.id, "kw": kw, "volt": U, "full_load_a": round(I, 1), "basis": basis, "ex": "Ex d IIB T3 (Zone 2, placeholder)",
                              "terminal": [round((x0 + x1) / 2, 1), round((y0 + y1) / 2, 1), round(z1 * 0.6 + z0 * 0.4, 1)], "starter": f"MCC-01 / Q{n:02d}"})
        ele["loads_kw"] += kw
    for m in ele["motors"]:
        ele["cables"].append({"tag": f"CP-{m['equipment']}", "kind": "power", "from": "SUB-01 MCC-01", "to": m["tag"], "volt": m["volt"], "kw": m["kw"], "current_a": m["full_load_a"],
                              "dest": m["terminal"], "consumer": m["equipment"]})
    for jb in jbs:
        if not jb["pos"]:
            continue
        ele["cables"].append({"tag": f"CM-{jb['id']}", "kind": "instrument multicable", "from": jb["id"], "to": "SUB-01 marshalling", "pairs": jb["multicable_pairs"], "volt": 0.0, "kw": 0.0, "current_a": 0.0,
                              "dest": jb["pos"], "consumer": jb["id"]})
    for i in inst:
        if i["electrical"] and i.get("jb") and i["pos"]:
            jb = next(j for j in jbs if j["id"] == i["jb"])
            ln = abs(i["pos"][0] - jb["pos"][0]) + abs(i["pos"][1] - jb["pos"][1]) + abs(i["pos"][2] - jb["pos"][2])
            ele["cables"].append({"tag": f"CI-{i['tag']}", "kind": "instrument pair", "from": i["tag"], "to": jb["id"], "pairs": 1, "volt": 24.0, "kw": 0.0, "current_a": 0.02,
                                  "length_m": round(ln * 1.15 / 1000.0 + 2.0, 1), "dest": None, "consumer": jb["id"], "local": True})
    # light masts on the long edges of the equipment rows, 25 m pitch
    lo = [min(e.box()[0][k] for e in prj.equipment) for k in range(2)]
    hi = [max(e.box()[1][k] for e in prj.equipment) for k in range(2)]
    from .protection import mast_pitch
    pitch = mast_pitch(prj)
    k = 0
    for y in (lo[1] - 3000.0, hi[1] + 3000.0):
        x = math.ceil(lo[0] / pitch) * pitch
        while x <= hi[0] + 1.0:
            for dy in (0.0, 1000.0, -1000.0, 2000.0, -2000.0):
                b = box((x - 150, y + dy - 150, 0.0), (x + 150, y + dy + 150, 6000.0))
                if space.clear(b, 500.0):
                    k += 1
                    ele["masts"].append({"id": f"LM-{k:02d}", "pos": [x, y + dy, 0.0], "body": [list(b[0]), list(b[1])], "w": 250})
                    space.add(f"light mast LM-{k:02d}", b)
                    break
            x += pitch
    if ele["masts"]:
        circuits = max(1, math.ceil(len(ele["masts"]) / 12))
        for c in range(circuits):
            grp = ele["masts"][c * 12:(c + 1) * 12]
            kw = sum(m["w"] for m in grp) / 1000.0
            ele["cables"].append({"tag": f"CL-{c + 1:02d}", "kind": "lighting feeder", "from": "SUB-01 LP-01", "to": f"{len(grp)} light masts", "volt": 400.0, "kw": kw,
                                  "current_a": round(kw * 1000 / (math.sqrt(3) * 400 * 0.9), 1), "dest": grp[len(grp) // 2]["pos"][:2] + [1000.0], "consumer": grp[len(grp) // 2]["id"]})
        ele["loads_kw"] += sum(m["w"] for m in ele["masts"]) / 1000.0
    ele["loads_kw"] = round(ele["loads_kw"], 1)
    ele["transformer_kva"] = next((s for s in (100, 160, 250, 400, 630, 800, 1000, 1250, 1600, 2000, 2500) if s >= ele["loads_kw"] / 0.8 / 0.9), 2500)
    return ele


def size_cables(ele: dict):
    """Cable sizes once the tray routes have given the lengths (`length_m`)."""
    for c in ele["cables"]:
        if c["kind"] in ("power", "lighting feeder"):
            L = c.get("length_m", 50.0)
            row, vd, vds = size_power_cable(c["current_a"], c["volt"], L)
            c["vd_run_pct"], c["vd_start_pct"] = round(vd, 2), round(vds, 2)
            if row is None:
                c["size"], c["od_mm"] = "none", 70.0
            else:
                c["size"], c["od_mm"], c["ampacity_a"] = f"3x{row[0]:g}+E XLPE/SWA Cu", row[2], round(row[1] * DERATING, 1)
        elif c["kind"] == "instrument multicable":
            c["size"], c["od_mm"] = f"{c['pairs']}P x 1.0 mm2 OS/IS armoured", MULTIPAIR_OD.get(c["pairs"], 38)
        else:
            c["size"], c["od_mm"] = "1P x 1.0 mm2 IS screened", MULTIPAIR_OD[1]


def check(prj, routes, std, svc) -> list:
    from ..model import QCItem
    items = []

    def add(sev, subj, msg, at=None):
        items.append(QCItem(check="electrical", severity=sev, subject=subj, message=msg, at=at, key=f"electrical|{subj}|{msg}"))
    ele = svc.get("electrical", {})
    b = svc.get("building") or {}
    if prj.equipment and not b:
        add("warning", "SUB-01", "no clear site for the substation / control building outside the process area")
    elif b and b["distance_to_process_m"] < 15.0 - 1e-6:
        add("warning", "SUB-01", f"building is {b['distance_to_process_m']:.1f} m from process equipment (< 15 m)")
    for c in ele.get("cables", []):
        if c["kind"] in ("power", "lighting feeder"):
            if c.get("size") == "none":
                add("error", c["tag"], f"{c['tag']}: no listed cable carries {c['current_a']} A at {c['volt']:g} V over {c.get('length_m', 0):.0f} m")
            elif c.get("vd_run_pct", 0) > VD_RUN + 1e-9 or c.get("vd_start_pct", 0) > VD_START + 1e-9:
                add("warning", c["tag"], f"{c['tag']}: voltage drop {c['vd_run_pct']:.1f} % running / {c['vd_start_pct']:.1f} % starting exceeds the limit with the largest listed cable - use a higher voltage or a closer supply")
        if c.get("route") == "unrouted":
            add("warning", c["tag"], f"{c['tag']}: no cable tray or duct bank route found")
    for m in ele.get("motors", []):
        if m["kw"] > 160 and m["volt"] < 1000:
            add("warning", m["tag"], f"{m['tag']}: {m['kw']} kW on 400 V")
    return items
