"""Electrical protection and the rest of the electrical package: short-circuit levels, switchgear rating, starters and protection settings, cable thermal withstand
(size upgrade), earth-fault loop check, terminations, local control stations, heat tracing, lighting (lumen method), hazardous-area zones and the single-line diagram.

Short circuit   LV bus: transformer (uk 6 %) + 4 x the full-load current of the running motors (motor contribution); MV bus: placeholder supply fault level 250 MVA.  The prospective
                current at a motor is reduced by the source + cable impedance.  Switchgear rating: next of 16 / 25 / 31.5 / 40 / 50 / 65 kA.
Thermal         S >= I_sc sqrt(t) / k, k = 143 (XLPE Cu, 90 -> 250 C); t = 0.1 s (fused LV starter), 0.5 s (MV vacuum breaker).  The cable is upgraded when it is too small.
Starter         <= 55 kW LV direct-on-line (fused contactor + thermal overload at 1.0 x full-load current + 12 x FLC magnetic trip), 55-160 kW LV soft starter,
                > 160 kW MV vacuum contactor / breaker with a motor protection relay.  Fuse: next standard size >= 2 x FLC (motor-rated aM).
Earth fault     Zs = source + 2 x cable (phase + protective conductor), I_f = 230 V / Zs >= 5 x fuse rating (disconnection in 0.4 s).  MV: relay earth-fault protection (not checked).
Terminations    gland size from the cable outer diameter (Ex d / Ex e certified), crimped lugs / ferrules, conductors counted per end.
LCS             local control station (start / stop / E-stop) at every motor, within 3 m of it, control cable 7 x 1.5 mm2 from the MCC.
Heat tracing    self-regulating cable: q = 1.2 x 2 pi k dT / ln(Dins / D) (k = 0.04 W/mK) from the maintain temperature and the project minimum ambient, rating
                from 10 / 15 / 25 / 30 / 40 / 60 W/m, circuit length limit from a 16 A breaker with a 1.5 x cold-start factor, one power box per traced line, one feeder per box.
Lighting        E = N Phi UF MF / A with Phi = 250 W x 130 lm/W, UF 0.4, MF 0.8, target 20 lux over the plant plan area + 6 m; the mast pitch is derived from it (10-25 m).
Hazardous       zone 2 envelope 3 m around equipment, zone 1 1.5 m around pumps (seals), gas group IIB, T3 (placeholders - the area classification drawing is an input);
                the building must be outside every zone.
Not modelled: arc-flash, motor starting studies, selectivity curves, fuse let-through (I2t) curves, relay settings beyond the ones above, cable pulling tension, voltage drop of the heat-trace feeders."""
from __future__ import annotations
import math
from .common import Space, box, clear_spot, plant_extent
from . import electrical as el

UK = 0.06
GRID_MVA = 250.0
KA_STD = [16, 25, 31.5, 40, 50, 65]
K_XLPE = 143.0
T_LV, T_MV = 0.1, 0.5
FUSES = [6, 10, 16, 20, 25, 32, 40, 50, 63, 80, 100, 125, 160, 200, 250, 315, 400, 500, 630, 800]
LM_PER_W, UF, MF, TARGET_LUX, MAST_W = 130.0, 0.4, 0.8, 20.0, 250.0
HT_RATINGS = [10, 15, 25, 30, 40, 60]
HT_K = 0.04
BREAKER_A, COLD_START = 16.0, 1.5
GLANDS = [(14, "M20"), (20, "M25"), (26, "M32"), (33, "M40"), (42, "M50"), (55, "M63"), (68, "M75"), (999, "M90")]
ZONE2_M, ZONE1_M = 3000.0, 1500.0


def _std_ka(i_ka):
    return next((k for k in KA_STD if k >= i_ka), KA_STD[-1])


def mast_pitch(prj) -> float:
    lo, hi = plant_extent(prj)
    depth = (hi[1] - lo[1]) / 1000.0 + 6.0
    flux = MAST_W * LM_PER_W * UF * MF                          # lumens delivered to the work plane per mast
    area_per_mast = flux / TARGET_LUX                           # m2
    pitch = area_per_mast / (depth / 2.0)                       # two rows of masts, each covers half the depth
    return max(10000.0, min(25000.0, pitch * 1000.0))


def lighting(prj, ele) -> dict:
    lo, hi = plant_extent(prj)
    area = ((hi[0] - lo[0]) / 1000.0 + 12.0) * ((hi[1] - lo[1]) / 1000.0 + 12.0)
    n = len(ele.get("masts", []))
    lux = n * MAST_W * LM_PER_W * UF * MF / area if area else 0.0
    return {"masts": n, "area_m2": round(area), "average_lux": round(lux, 1), "target_lux": TARGET_LUX, "pitch_m": round(mast_pitch(prj) / 1000.0, 1)}


# ------------------------------------------------------------------------------------------------ before the trays: loads that need a cable route
def pre(prj, routes, std, space: Space, svc: dict):
    ele, bld = svc["electrical"], svc["building"]
    if not bld:
        return
    lcs, ht = [], []
    n = 0
    for m in ele["motors"]:
        e = prj.eq(m["equipment"])
        (x0, y0, z0), (x1, y1, z1) = e.box()
        sp = clear_spot(space, (x0 + x1) / 2, y0 - 1500.0, 500.0, 400.0, 1500.0, margin=200.0, max_ring=8, step=250.0)
        if sp is None:
            sp = clear_spot(space, (x0 + x1) / 2, y1 + 1500.0, 500.0, 400.0, 1500.0, margin=200.0, max_ring=8, step=250.0)
        if sp is None:
            continue
        x, y, b = sp
        n += 1
        lid = f"LCS-{e.id}"
        space.add(f"local control station {lid}", b)
        d = math.dist((x, y), m["terminal"][:2]) / 1000.0
        lcs.append({"id": lid, "motor": m["tag"], "pos": [x, y, 1400.0], "body": [list(b[0]), list(b[1])], "distance_m": round(d, 1), "functions": "start / stop / E-stop (hard-wired), run lamp", "ok": d <= 3.0 + max(e.size[0], e.size[1]) / 2000.0})
        ele["cables"].append({"tag": f"CC-{e.id}", "kind": "control cable", "from": "SUB-01 MCC-01", "to": lid, "volt": 24.0, "kw": 0.0, "current_a": 0.5, "pairs": 0, "dest": [x, y, 1400.0], "consumer": lid})
    svc["lcs"] = lcs
    # heat tracing
    qn = 0
    for ln in prj.lines:
        if not ln.heat_trace_c:
            continue
        rt = routes.get(ln.id)
        if rt is None or rt.status != "routed":
            continue
        dm = prj.dims(ln)
        t = ln.insulation_mm if ln.insulation_mm else 40.0
        dT = ln.heat_trace_c - prj.min_ambient_c
        D = dm.od
        q = 1.2 * 2 * math.pi * HT_K * dT / math.log((D + 2 * t) / D)
        traces = 1 if q <= HT_RATINGS[-1] else 2                  # a second parallel trace when one cable cannot carry the loss
        rating = next((r for r in HT_RATINGS if r >= q / traces), None)
        L = sum(math.dist(a, b) for a, b in zip(rt.points, rt.points[1:])) / 1000.0 * 1.15 + 1.0 * len(ln.valves)
        lmax = BREAKER_A / (COLD_START * (rating or HT_RATINGS[-1]) / 230.0)
        circuits = max(1, math.ceil(L / lmax)) * traces
        qn += 1
        p0 = rt.points[len(rt.points) // 2]
        sp = clear_spot(space, p0[0], p0[1], 400.0, 300.0, 1200.0, margin=200.0, max_ring=14, step=250.0)
        hid = f"HTB-{qn:02d}"
        pos = [sp[0], sp[1], 1200.0] if sp else None
        if sp:
            space.add(f"heat trace box {hid}", sp[2])
        kw = (rating or HT_RATINGS[-1]) * L * traces / 1000.0
        ht.append({"id": hid, "line": ln.id, "maintain_c": ln.heat_trace_c, "ambient_c": prj.min_ambient_c, "required_w_m": round(q, 1), "rating_w_m": rating, "length_m": round(L, 1), "max_circuit_m": round(lmax, 1),
                   "circuits": circuits, "traces": traces, "kw": round(kw, 2), "pos": pos, "body": [list(sp[2][0]), list(sp[2][1])] if sp else None, "ok": rating is not None})
        if pos:
            ele["cables"].append({"tag": f"CH-{hid[4:]}", "kind": "heat trace feeder", "from": "SUB-01 LP-02", "to": hid, "volt": 230.0, "kw": kw, "current_a": round(kw * 1000 / 230.0 * COLD_START, 1), "dest": pos, "consumer": hid})
            ele["loads_kw"] = round(ele["loads_kw"] + kw, 1)
    svc["heat_tracing"] = ht
    ele["transformer_kva"] = next((s for s in (100, 160, 250, 400, 630, 800, 1000, 1250, 1600, 2000, 2500) if s >= ele["loads_kw"] / 0.8 / 0.9), 2500)


# ------------------------------------------------------------------------------------------------ after the cables are sized
def _ztotal_ohm(U, isc_bus_a):
    return U / (math.sqrt(3) * isc_bus_a) if isc_bus_a > 0 else 0.0


def post(prj, routes, std, space: Space, svc: dict):
    ele, bld = svc["electrical"], svc["building"]
    out = {"levels": {}, "motors": [], "cables": [], "terminations": [], "earth_loop": []}
    svc["protection"] = out
    if not bld:
        return
    lv = [m for m in ele["motors"] if m["volt"] < 1000]
    mv = [m for m in ele["motors"] if m["volt"] >= 1000]
    kva = ele["transformer_kva"]
    i_tx = kva * 1000.0 / (math.sqrt(3) * 400.0 * UK)
    i_mot = 4.0 * sum(m["full_load_a"] for m in lv)
    isc_lv = i_tx + i_mot
    isc_mv = GRID_MVA * 1e6 / (math.sqrt(3) * 6600.0)
    out["levels"] = {"lv_bus_ka": round(isc_lv / 1000.0, 1), "lv_switchgear_ka": _std_ka(isc_lv / 1000.0), "transformer_kva": kva, "transformer_uk_pct": UK * 100.0,
                     "mv_bus_ka": round(isc_mv / 1000.0, 1) if mv else 0.0, "mv_switchgear_ka": _std_ka(isc_mv / 1000.0) if mv else 0, "basis": f"uk {UK * 100:.0f} %, motor contribution 4 x FLC, MV supply {GRID_MVA:.0f} MVA (placeholder)"}
    cables = {c["tag"]: c for c in ele["cables"]}
    zlv = _ztotal_ohm(400.0, isc_lv)
    zmv = _ztotal_ohm(6600.0, isc_mv)
    for m in ele["motors"]:
        c = cables.get(f"CP-{m['equipment']}")
        if c is None:
            continue
        U = m["volt"]
        I = m["full_load_a"]
        t = T_MV if U >= 1000 else T_LV
        z_src = zmv if U >= 1000 else zlv
        for _ in range(8):                                                        # re-size until withstand and fault level are consistent
            row = next((r for r in el.POWER_CABLES if f"3x{r[0]:g}+" in c["size"]), None)
            if row is None:
                break
            L = c.get("length_m", 50.0) / 1000.0
            zc = math.hypot(row[3] * L, el.X_OHM_KM * L)
            isc = U / (math.sqrt(3) * (z_src + zc))
            smin = isc * math.sqrt(t) / K_XLPE
            if row[0] >= smin:
                break
            nxt = next((r for r in el.POWER_CABLES if r[0] >= smin and r[0] > row[0]), None)
            if nxt is None:
                c["size"] = f"3x{el.POWER_CABLES[-1][0]:g}+E XLPE/SWA Cu"
                c["thermal_fail"] = True
                break
            c["size"], c["od_mm"], c["ampacity_a"] = f"3x{nxt[0]:g}+E XLPE/SWA Cu", nxt[2], round(nxt[1] * el.DERATING, 1)
            c["upgraded_for"] = "short-circuit thermal withstand"
        else:
            pass
        row = next((r for r in el.POWER_CABLES if f"3x{r[0]:g}+" in c["size"]), None)
        L = c.get("length_m", 50.0) / 1000.0
        if row:
            zc = math.hypot(row[3] * L, el.X_OHM_KM * L)
            isc = U / (math.sqrt(3) * (z_src + zc))
            smin = isc * math.sqrt(t) / K_XLPE
            sec = row[0]
            row_rv = (row[0] >= smin)
            row_vd = el.size_power_cable(I, U, c.get("length_m", 50.0))
            c["vd_run_pct"] = round(math.sqrt(3) * I * L * (row[3] * el.COSPHI + el.X_OHM_KM * math.sqrt(1 - el.COSPHI ** 2)) / U * 100.0, 2)
            c["vd_start_pct"] = round(math.sqrt(3) * 6.0 * I * L * (row[3] * 0.30 + el.X_OHM_KM * 0.95) / U * 100.0, 2)
        else:
            isc, smin, sec, row_rv = 0.0, 0.0, 0.0, False
        if U < 1000:
            starter = "direct-on-line, fused contactor" if m["kw"] <= 55 else "soft starter"
            fuse = next((f for f in FUSES if f >= 2.0 * I), FUSES[-1])
            settings = {"thermal_overload_a": round(I, 1), "magnetic_trip_a": round(12.0 * I), "fuse_a": fuse, "earth_fault": "RCD / fuse"}
        else:
            starter = "MV vacuum contactor / breaker, motor protection relay"
            fuse = None
            settings = {"overcurrent_a": round(1.05 * I, 1), "instantaneous_a": round(8.0 * I), "earth_fault": "relay 10 % of CT primary, 0.2 s", "thermal_model": "relay"}
        m["starter"] = f"MCC-01 / {starter}" if U < 1000 else f"MV-SWBD / {starter}"
        ef = None
        if U < 1000 and row:
            while True:                                                        # a longer / smaller cable that cannot clear the fuse is upsized
                pe = row[0] if row[0] <= 16 else row[0] / 2.0
                r_pe = row[3] * row[0] / pe
                zs = (230.0 / (isc_lv)) + L * (row[3] + r_pe)
                i_f = 230.0 / zs
                nxt = next((r for r in el.POWER_CABLES if r[0] > row[0]), None)
                if i_f >= 5.0 * fuse or nxt is None:
                    break
                row = nxt
                c["size"], c["od_mm"], c["ampacity_a"] = f"3x{row[0]:g}+E XLPE/SWA Cu", row[2], round(row[1] * el.DERATING, 1)
                c["upgraded_for"] = "earth-fault loop impedance"
                c["vd_run_pct"] = round(math.sqrt(3) * I * L * (row[3] * el.COSPHI + el.X_OHM_KM * math.sqrt(1 - el.COSPHI ** 2)) / U * 100.0, 2)
                c["vd_start_pct"] = round(math.sqrt(3) * 6.0 * I * L * (row[3] * 0.30 + el.X_OHM_KM * 0.95) / U * 100.0, 2)
            ef = {"tag": c["tag"], "zs_ohm": round(zs, 3), "fault_a": round(i_f), "need_a": round(5.0 * fuse), "ok": i_f >= 5.0 * fuse}
            out["earth_loop"].append(ef)
        out["motors"].append({"tag": m["tag"], "volt": U, "kw": m["kw"], "starter": starter, "settings": settings, "isc_ka": round(isc / 1000.0, 2), "cable": c["tag"], "cable_size": c["size"],
                              "min_size_thermal_mm2": round(smin, 1), "thermal_ok": bool(row_rv), "upgraded": c.get("upgraded_for", ""), "earth_loop_ok": None if ef is None else ef["ok"]})
    # terminations
    def gland(od):
        return next(g for lim, g in GLANDS if od <= lim)

    def lug(c):
        if c["kind"] in ("power", "lighting feeder", "heat trace feeder"):
            try:
                s = float(c["size"].split("x")[1].split("+")[0])
            except Exception:
                return "-"
            return f"ferrule {s:g} mm2" if s <= 6 else f"crimp lug {s:g} mm2"
        return "ferrule 1.0 mm2"
    for c in ele["cables"]:
        if c.get("local"):
            ends = [(c["from"], "field device"), (c["to"], "junction box")]
        else:
            ends = [(c["from"], "origin"), (c["to"], "destination")]
        od = c.get("od_mm", 20.0)
        cond = {"power": 4, "lighting feeder": 4, "heat trace feeder": 3, "control cable": 14, "instrument pair": 2, "instrument multicable": 2 * c.get("pairs", 1)}.get(c["kind"], 2)
        for who, role in ends:
            ex = "Ex e" if c["kind"] != "instrument pair" and c["kind"] != "instrument multicable" else "Ex i"
            out["terminations"].append({"cable": c["tag"], "at": who, "role": role, "gland": f"{gland(od)} armoured, {ex}, IP66", "lug": lug(c), "conductors": cond, "shield": "earth at marshalling end only" if c["kind"].startswith("instrument") else "armour earthed both ends"})
    svc["hazardous"] = hazardous(prj, svc, space)
    svc["lighting"] = lighting(prj, ele)
    svc["sld"] = sld_svg(prj, svc)


def hazardous(prj, svc, space: Space) -> dict:
    zones = []
    for e in prj.equipment:
        (x0, y0, z0), (x1, y1, z1) = e.box()
        zones.append({"equipment": e.id, "zone": 2, "lo": [x0 - ZONE2_M, y0 - ZONE2_M, 0.0], "hi": [x1 + ZONE2_M, y1 + ZONE2_M, z1 + ZONE2_M], "gas_group": "IIB", "temp_class": "T3"})
        if e.kind in ("pump", "compressor"):
            zones.append({"equipment": e.id, "zone": 1, "lo": [x0 - ZONE1_M, y0 - ZONE1_M, 0.0], "hi": [x1 + ZONE1_M, y1 + ZONE1_M, z1 + ZONE1_M], "gas_group": "IIB", "temp_class": "T3"})

    def inside(p):
        return [z for z in zones if all(z["lo"][k] <= p[k] <= z["hi"][k] for k in range(3))]
    b = svc.get("building") or {}
    bad = []
    if b:
        for z in zones:
            if all(z["lo"][k] < b["hi"][k] and b["lo"][k] < z["hi"][k] for k in range(3)):
                bad.append(z["equipment"])
    devs = []
    for i in svc.get("instruments", []):
        if i["pos"] and i["electrical"]:
            zs = inside(i["pos"])
            devs.append({"tag": i["tag"], "zone": max([z["zone"] for z in zs], default=0) and min(z["zone"] for z in zs), "protection": "Ex ia IIB T3 (intrinsically safe)" if i["type"] not in ("GD", "FD", "MCP", "XV") else "Ex d IIB T3"})
    for m in svc["electrical"]["motors"]:
        zs = inside(m["terminal"])
        devs.append({"tag": m["tag"], "zone": min([z["zone"] for z in zs], default=0), "protection": "Ex db / eb IIB T3"})
    return {"zones": zones, "devices": devs, "building_in_zone": sorted(set(bad)), "basis": f"zone 2 {ZONE2_M / 1000:g} m, zone 1 {ZONE1_M / 1000:g} m at pumps, IIB T3 (placeholder)"}


def sld_svg(prj, svc) -> str:
    ele, pr = svc["electrical"], svc["protection"]
    lv = [m for m in ele["motors"] if m["volt"] < 1000]
    mv = [m for m in ele["motors"] if m["volt"] >= 1000]
    lvl = pr.get("levels", {})
    rows = []
    W = 130
    cols = max(len(lv) + 3, len(mv), 4)
    width = 40 + cols * W
    s = [f"<svg xmlns='http://www.w3.org/2000/svg' width='{width}' height='420' font-family='sans-serif' font-size='10'>",
         "<rect width='100%' height='100%' fill='white'/>",
         f"<text x='10' y='16' font-size='13' font-weight='bold'>Single-line diagram (generated, indicative)</text>"]

    def rect(x, y, w, h, t1, t2="", fill="#eef3f8"):
        s.append(f"<rect x='{x}' y='{y}' width='{w}' height='{h}' fill='{fill}' stroke='#345'/><text x='{x + 4}' y='{y + 13}' font-weight='bold'>{t1}</text><text x='{x + 4}' y='{y + 26}'>{t2}</text>")

    def ln(x1, y1, x2, y2):
        s.append(f"<line x1='{x1}' y1='{y1}' x2='{x2}' y2='{y2}' stroke='#345' stroke-width='1.5'/>")
    rect(10, 30, 150, 34, "Supply 6.6 kV", f"{lvl.get('mv_bus_ka', GRID_MVA):g} kA / {GRID_MVA:g} MVA")
    ln(85, 64, 85, 90)
    rect(10, 90, 150, 34, f"Transformer {ele['transformer_kva']} kVA", "6.6 / 0.4 kV, uk 6 %")
    ln(85, 124, 85, 150)
    s.append(f"<rect x='10' y='150' width='{width - 20}' height='8' fill='#345'/><text x='170' y='147'>MCC-01 400 V bus, {lvl.get('lv_switchgear_ka', '-')} kA</text>")
    x = 10
    for m in lv:
        ln(x + 55, 158, x + 55, 190)
        st = next((p for p in pr["motors"] if p["tag"] == m["tag"]), {})
        rect(x, 190, 110, 54, m["tag"], f"{m['kw']:g} kW  {m['full_load_a']} A", "#f4f0e0")
        s.append(f"<text x='{x + 4}' y='{x * 0 + 252}'>{st.get('starter', '')[:22]}</text><text x='{x + 4}' y='264'>{st.get('cable_size', '')[:24]}</text><text x='{x + 4}' y='276'>fuse {st.get('settings', {}).get('fuse_a', '-')} A</text>")
        x += W
    for lab, kw in (("Lighting panel LP-01", sum(m["w"] for m in ele["masts"]) / 1000.0), ("Heat tracing LP-02", sum(h["kw"] for h in svc.get("heat_tracing", []))), ("UPS / instruments", ele["loads_kw"] * 0.0 + 5.0)):
        ln(x + 55, 158, x + 55, 190)
        rect(x, 190, 110, 40, lab, f"{kw:.1f} kW", "#e8f2e8")
        x += W
    if mv:
        s.append(f"<rect x='10' y='310' width='{width - 20}' height='8' fill='#722'/><text x='170' y='307'>MV-SWBD 6.6 kV bus, {lvl.get('mv_switchgear_ka', '-')} kA</text>")
        ln(85, 64, 25, 64); ln(25, 64, 25, 310)
        x = 10
        for m in mv:
            ln(x + 55, 318, x + 55, 345)
            rect(x, 345, 110, 40, m["tag"], f"{m['kw']:g} kW  {m['full_load_a']} A", "#f4e0e0")
            x += W
    s.append("</svg>")
    return "".join(s)


def check(prj, routes, std, svc) -> list:
    from ..model import QCItem
    items = []

    def add(sev, subj, msg):
        items.append(QCItem(check="electrical", severity=sev, subject=subj, message=msg, key=f"electrical|{subj}|{msg}"))
    pr = svc.get("protection") or {}
    for m in pr.get("motors", []):
        if not m["thermal_ok"]:
            add("error", m["tag"], f"{m['tag']}: cable {m['cable']} cannot withstand {m['isc_ka']} kA for the clearing time - use a current-limiting device or a larger cable")
        if m["earth_loop_ok"] is False:
            add("error", m["tag"], f"{m['tag']}: earth-fault loop impedance too high to clear the fuse in 0.4 s")
    for l in svc.get("lcs", []):
        if not l["ok"]:
            add("warning", l["id"], f"{l['id']}: local control station is {l['distance_m']} m from the motor")
    miss = {m["tag"] for m in (svc.get("electrical") or {}).get("motors", [])} - {l["motor"] for l in svc.get("lcs", [])}
    for t in sorted(miss):
        add("warning", t, f"{t}: no clear site for a local control station (E-stop)")
    for h in svc.get("heat_tracing", []):
        if not h["ok"]:
            add("error", h["id"], f"{h['line']}: heat loss {h['required_w_m']} W/m exceeds the largest cable (60 W/m) - add insulation or a second trace")
        if h["pos"] is None:
            add("warning", h["id"], f"{h['line']}: no clear site for the heat-trace power box")
    lt = svc.get("lighting") or {}
    if lt and lt.get("average_lux", 0) < lt.get("target_lux", 0) - 1e-9:
        add("warning", "lighting", f"average illuminance {lt['average_lux']} lux is below the {lt['target_lux']:g} lux target - add masts")
    hz = svc.get("hazardous") or {}
    if hz.get("building_in_zone"):
        add("error", "SUB-01", f"building lies inside the hazardous zone of {', '.join(hz['building_in_zone'])}")
    return items
