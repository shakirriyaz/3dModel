"""Instrument systems on top of the basic instrument list: hook-ups (orifice flanges, manifolds, impulse / sample tubing), PSV inlet and tail pipes, analysers with
shelters, fire & gas detection, safety instrumented functions (2oo3, cause & effect), instrument datasheets, the I/O list and loop diagrams.

Hook-ups   FT: orifice flange pair + plate + 3-valve manifold + 2 impulse lines;  PT / DPT / LT: root valves + manifold + tubing;  TT: thermowell (insertion from the pipe
           size);  LG: gauge-glass nozzle pair.  Tubing lengths are checked (<= 6 m gas, <= 15 m liquid / unknown service).
PSV        inlet pipe kept short (<= 2 m from the protected line start, placeholder for the 3 % inlet-loss rule), vertical tail pipe 3 m high one size up, clear of everything.
Analysers  column product lines: sample take-off, shelter at grade, sample line <= 15 m (lag time).
F & G      point gas detectors (heavy gas, 1.0 m) at pumps / exchangers / horizontal vessels and on a 12 m pattern, every equipment within 8 m of >= 2 detectors;
           flame detectors (3 m posts, 15 m radius) at pumps and large vessels, two views; manual call points at the building door and every 30 m on the lane edges.
SIS        vessels with `sis` (or >= 10 bar): three level and three pressure transmitters (2oo3), shutdown valve on the feed line, cause & effect matrix.  SIL verification
           (PFDavg) is NOT done - the target SIL is a placeholder (SIL 1).
I/O        AI / AO / DI / DO channels in 16-channel cards, BPCS / SIS / F&G systems, 20 % spare.  Datasheets: ranges from the process data, placeholders where there is none.
Not modelled: loop calibration, instrument air supply, tubing routes in detail, cable glands at the field end (see protection.py), vendor-specific accessories."""
from __future__ import annotations
import math
from .common import Space, box, clear_spot, plant_extent
from . import instruments as ins

GAS_R, FLAME_R = 8000.0, 15000.0
SPARE = 0.20
CARD = 16
MAX_TUBE_GAS_M, MAX_TUBE_M = 6.0, 15.0
SAMPLE_MAX_M = 15.0
PSV_INLET_MAX = 2000.0
PSV_TAIL = 3000.0
for k, v in {"GD": "gas detector (IR point)", "FD": "flame detector (UV/IR)", "MCP": "manual call point", "AT": "analyser", "XV": "shutdown valve (solenoid + limit switches)"}.items():
    ins.LETTER[k] = v
ins.ELECTRICAL |= {"GD", "FD", "MCP", "AT", "XV"}
SYSTEM = {"GD": "F&G", "FD": "F&G", "MCP": "F&G", "XV": "SIS"}


def _add(inst, space, kind, owner, line, tag, c, tap=None, note="", access="grade", body_half=150.0, post=None, sis=False, service=""):
    b = box((c[0] - body_half, c[1] - body_half, c[2] - body_half), (c[0] + body_half, c[1] + body_half, c[2] + body_half))
    rec = {"tag": tag, "type": kind, "desc": ins.LETTER[kind], "owner": owner, "line": line, "pos": [round(v, 1) for v in c], "tap": [round(v, 1) for v in (tap or c)],
           "body": [[round(v, 1) for v in b[0]], [round(v, 1) for v in b[1]]], "access": access, "electrical": True, "straight_ok": True, "note": note, "service": service, "sis": sis}
    inst.append(rec)
    space.add(f"instrument {tag}", b)
    if post:                                                      # stand: a post from grade to the body
        pb = box((c[0] - 50, c[1] - 50, 0.0), (c[0] + 50, c[1] + 50, c[2] - body_half))
        space.add(f"post {tag}", pb)
        rec["post"] = [list(pb[0]), list(pb[1])]
    return rec


def _free_spot(space, x, y, z, post=True, margin=150.0, ring=12):
    for r in range(0, ring):
        for dx, dy in sorted({(a, b) for a in range(-r, r + 1) for b in range(-r, r + 1) if max(abs(a), abs(b)) == r}, key=lambda t: (abs(t[0]) + abs(t[1]), t)):
            cx, cy = x + dx * 500.0, y + dy * 500.0
            b = box((cx - 150, cy - 150, 0.0 if post else z - 150), (cx + 150, cy + 150, z + 150))
            if space.clear(b, margin):
                return cx, cy
    return None


def devices(prj, routes, std, space: Space, inst: list, bld: dict) -> dict:
    out = {"analysers": [], "shelters": [], "psv": [], "sis": {"functions": [], "ce": []}, "fg": {"gas": 0, "flame": 0, "mcp": 0}}
    used = {i["tag"] for i in inst}

    def utag(base):
        t, n = base, 0
        while t in used:
            n += 1
            t = base + "ABCDEFGHIJKLMNOPQRSTUVWXYZ"[min(n, 25)]
        used.add(t)
        return t
    lo, hi = plant_extent(prj)
    # ---------------- analysers
    for e in prj.equipment:
        if e.kind != "column":
            continue
        for ln in [l for l in prj.lines if l.from_.split(".")[0] == e.id][:2]:
            rt = routes.get(ln.id)
            if rt is None or rt.status != "routed":
                continue
            base = ins._place_on_line(prj, routes, std, space, ln, "near_end", near=rt.points[0])
            if base is None:
                continue
            tag = utag(f"AT-{ins._tag_number(ln)}")
            sp = clear_spot(space, base["centre"][0], base["centre"][1], 2500.0, 2000.0, 2600.0, margin=1000.0)
            if sp is None:
                continue
            x, y, b = sp
            space.add(f"analyser shelter {tag}", b)
            tube = (abs(x - base["p"][0]) + abs(y - base["p"][1]) + abs(2000.0 - base["p"][2])) / 1000.0 + 2.0
            c = base["centre"]
            rec = _add(inst, space, "AT", e.id, ln.id, tag, c, tap=base["p"], note=f"sample take-off; shelter {x:.0f},{y:.0f}; sample line {tube:.1f} m", access="grade", service=ln.service)
            out["analysers"].append({"tag": tag, "line": ln.id, "shelter": [x, y], "shelter_box": [list(b[0]), list(b[1])], "sample_m": round(tube, 1), "ok": tube <= SAMPLE_MAX_M})
    # ---------------- PSV hook-up
    for ln in prj.lines:
        rt = routes.get(ln.id)
        if rt is None or rt.status != "routed":
            continue
        for v, pos in rt.valve_positions:
            if v not in ("relief", "psv", "prv"):
                continue
            inlet = math.dist(pos, rt.points[0]) if rt.valve_positions else 0.0
            nps = max(ln.nps * 1.5, 2.0)
            tail_r = prj.dims(ln).r * 1.5
            tb = box((pos[0] - tail_r, pos[1] - tail_r, pos[2]), (pos[0] + tail_r, pos[1] + tail_r, pos[2] + PSV_TAIL))
            clear = space.clear(tb, 100.0, ignore=(f"line {ln.id}",))
            out["psv"].append({"line": ln.id, "pos": [round(c, 1) for c in pos], "inlet_mm": round(inlet), "tail_nps": nps, "tail_box": [list(tb[0]), list(tb[1])], "tail_clear": clear,
                               "inlet_ok": inlet <= PSV_INLET_MAX})
            space.add(f"PSV tail pipe {ln.id}", tb)
    # ---------------- fire & gas detection
    gas = []
    srcs = [e for e in prj.equipment if e.kind in ("pump", "exchanger", "vessel_horizontal", "compressor")]
    for e in srcs:
        (x0, y0, _), (x1, y1, _) = e.box()
        for cx, cy in ((x0 - 600, y0 - 600), (x1 + 600, y1 + 600)):
            sp = _free_spot(space, cx, cy, 1000.0)
            if sp:
                gas.append(sp)
    for yedge in (lo[1] - 1500.0, hi[1] + 1500.0):
        x = math.ceil(lo[0] / 12000.0) * 12000.0
        while x <= hi[0]:
            sp = _free_spot(space, x, yedge, 1000.0)
            if sp:
                gas.append(sp)
            x += 12000.0

    def covered(e, pts, R, n):
        c = e.position
        return sum(1 for p in pts if math.dist(c, p) <= R) >= n
    for e in prj.equipment:                                        # top up until every equipment has two detectors in range
        tries = 0
        while not covered(e, gas, GAS_R, 2) and tries < 6:
            tries += 1
            sp = _free_spot(space, e.position[0] + 3000.0 * (tries % 3 - 1), e.position[1] + 3000.0 * ((tries // 3) * 2 - 1), 1000.0)
            if sp:
                gas.append(sp)
    seen = set()
    for x, y in gas:
        if (round(x), round(y)) in seen:
            continue
        seen.add((round(x), round(y)))
        n = out["fg"]["gas"] + 1
        out["fg"]["gas"] = n
        tag = utag(f"GD-{n:03d}")
        _add(inst, space, "GD", "area", "", tag, (x, y, 1000.0), note="heavy-gas coverage, 1.0 m above grade", post=True)
    flame = []
    for e in prj.equipment:
        if e.kind in ("pump", "column", "vessel_vertical", "vessel_horizontal", "exchanger"):
            (x0, y0, _), (x1, y1, _) = e.box()
            sp = _free_spot(space, x0 - 800.0, y0 - 800.0, 3000.0)
            if sp:
                flame.append(sp)
    for e in prj.equipment:
        tries = 0
        while sum(1 for p in flame if math.dist(e.position, p) <= FLAME_R) < 2 and tries < 4:
            tries += 1
            sp = _free_spot(space, e.position[0] + 6000.0 * (-1) ** tries, e.position[1] + 6000.0 * ((tries // 2) * 2 - 1), 3000.0)
            if sp:
                flame.append(sp)
    for x, y in flame:
        if (round(x), round(y), 3) in seen:
            continue
        seen.add((round(x), round(y), 3))
        n = out["fg"]["flame"] + 1
        out["fg"]["flame"] = n
        _add(inst, space, "FD", "area", "", utag(f"FD-{n:03d}"), (x, y, 3000.0), note="flame detector, 15 m radius, post 3.0 m", post=True)
    mcps = []
    if bld:
        mcps.append((bld["cable_entry"][0] + (-1500.0 if bld["side"] == "west" else 1500.0) * -1, bld["cable_entry"][1] + 3000.0))
    for yedge in (lo[1] - 1500.0, hi[1] + 1500.0):
        x = math.ceil(lo[0] / 30000.0) * 30000.0
        while x <= hi[0]:
            mcps.append((x, yedge))
            x += 30000.0
    for x, y in mcps:
        sp = _free_spot(space, x, y, 1400.0)
        if sp:
            n = out["fg"]["mcp"] + 1
            out["fg"]["mcp"] = n
            _add(inst, space, "MCP", "area", "", utag(f"MCP-{n:02d}"), (sp[0], sp[1], 1400.0), note="manual call point + sounder / beacon", body_half=100.0, post=True)
    # ---------------- SIS
    byline_to = {}
    for ln in prj.lines:
        byline_to.setdefault(ln.to.split(".")[0], []).append(ln)
    for e in prj.equipment:
        want = e.sis if e.sis is not None else (e.kind in ("vessel_vertical", "vessel_horizontal", "column") and (e.operating_pressure_bar or 0.0) >= 10.0)
        if not want:
            continue
        base = [i for i in inst if i["owner"] == e.id and i["type"] in ("LT", "PT") and i["pos"]]
        trio = {}
        for kind in ("LT", "PT"):
            ref = next((i for i in base if i["type"] == kind), None)
            if ref is None:
                continue
            tags = []
            for k, suf in enumerate("ABC"):
                tag = utag(f"{kind}-{ins._tag_number(e)}{suf}S")
                c = [ref["pos"][0], ref["pos"][1] + 0, ref["pos"][2]]
                sp = None
                for dz in (0, 350, -350, 700, -700, 1050, -1050):
                    for dxy in (0, 400, -400, 800, -800):
                        cc = [c[0] + (dxy if abs(ref["pos"][0] - e.position[0]) < abs(ref["pos"][1] - e.position[1]) else 0.0), c[1] + (0.0 if abs(ref["pos"][0] - e.position[0]) < abs(ref["pos"][1] - e.position[1]) else dxy), max(500.0, c[2] + dz)]
                        bx = box((cc[0] - 150, cc[1] - 150, cc[2] - 150), (cc[0] + 150, cc[1] + 150, cc[2] + 150))
                        if space.clear(bx, 40.0, ignore=(f"equipment {e.id}",)):
                            sp = cc
                            break
                    if sp:
                        break
                if sp is None:
                    continue
                _add(inst, space, kind, e.id, "", tag, sp, tap=ref["tap"], note=f"SIS 2oo3 transmitter {suf}", access=ins._access(prj, std, sp), sis=True)
                tags.append(tag)
            trio[kind] = tags
        feed = byline_to.get(e.id, [])
        xv = None
        if feed:
            ln = feed[0]
            pl = ins._place_on_line(prj, routes, std, space, ln, "near_end", near=routes[ln.id].points[-1] if routes.get(ln.id) else None)
            if pl:
                xv = utag(f"XV-{ins._tag_number(ln)}")
                _add(inst, space, "XV", e.id, ln.id, xv, pl["centre"], tap=pl["p"], note="SIS shutdown valve: solenoid + open / closed limit switches", access=pl["access"], sis=True, service=ln.service)
        pumps = [f"M-{l.to.split('.')[0]}" for l in prj.lines if l.from_.split(".")[0] == e.id and any(q.id == l.to.split(".")[0] and q.kind == "pump" for q in prj.equipment)]
        fn = {"equipment": e.id, "voting": "2oo3", "target_sil": "SIL 1 (placeholder - not verified)", "level": trio.get("LT", []), "pressure": trio.get("PT", []), "shutdown_valve": xv, "trips": pumps}
        out["sis"]["functions"].append(fn)
        if trio.get("LT"):
            out["sis"]["ce"].append({"cause": f"{e.id} level LL-LL (2oo3 of {', '.join(trio['LT'])})", "setpoint": "10 % of range (placeholder)", "effect": ("close " + xv if False else "stop outlet pumps " + ", ".join(pumps)) if pumps else "alarm",
                                     "final_element": ", ".join(pumps) or "-"})
            if xv:
                out["sis"]["ce"].append({"cause": f"{e.id} level HH-HH (2oo3 of {', '.join(trio['LT'])})", "setpoint": "90 % of range (placeholder)", "effect": f"close {xv} on the feed line", "final_element": xv})
        if trio.get("PT"):
            out["sis"]["ce"].append({"cause": f"{e.id} pressure HH-HH (2oo3 of {', '.join(trio['PT'])})", "setpoint": "90 % of design pressure (placeholder)", "effect": (f"close {xv}; " if xv else "") + "alarm to the control room",
                                     "final_element": xv or "-"})
    return out


def hookups(prj, routes, std, space: Space, inst: list) -> list:
    """Hook-up components, impulse lengths and geometry for every instrument that has a process tap."""
    rows = []
    lines = {l.id: l for l in prj.lines}
    for i in inst:
        if not i["pos"] or i["type"] in ("GD", "FD", "MCP", "XS", "PSV"):
            continue
        ln = lines.get(i["line"])
        rating = "per piping class"
        L = math.dist(i["pos"], i["tap"]) / 1000.0
        gas = bool(ln and ("gas" in ln.service.lower() or "vapo" in ln.service.lower() or "flash" in ln.service.lower()))
        t = i["type"]
        comp = []
        if t == "FT":
            nps = ln.nps if ln else 4
            comp = [(f"orifice flange pair NPS {nps:g}, {rating}, with jack screws", 1), (f"orifice plate 316 SS, bore from the flow data", 1), ("3-valve manifold, 316 SS", 1), ("root valve 1/2\" NPT", 2),
                    ("impulse tubing 12 mm OD 316 SS (m)", round(2 * (L + 0.5), 1))]
            rows.append({"tag": i["tag"], "hookup": "orifice + 3-valve manifold", "tubing_m": round(L + 0.5, 1), "components": comp, "tube_limit_m": MAX_TUBE_GAS_M if gas else MAX_TUBE_M, "ok": (L + 0.5) <= (MAX_TUBE_GAS_M if gas else MAX_TUBE_M)})
        elif t in ("PT", "DPT", "LT"):
            comp = [("root valve 1/2\" NPT (double block & bleed for > 40 bar)", 2 if t != "PT" else 1), ("2-valve manifold" if t == "PT" else "3-valve manifold", 1), ("impulse tubing 12 mm OD 316 SS (m)", round((L + 0.5) * (1 if t == "PT" else 2), 1))]
            rows.append({"tag": i["tag"], "hookup": "root valve + manifold", "tubing_m": round(L + 0.5, 1), "components": comp, "tube_limit_m": MAX_TUBE_GAS_M if gas else MAX_TUBE_M, "ok": (L + 0.5) <= (MAX_TUBE_GAS_M if gas else MAX_TUBE_M)})
        elif t == "TT":
            ins_len = 150.0 if not ln else max(150.0, min(300.0, ln.nps * 25.4 * 0.5 + 100.0))
            comp = [("thermowell, 316 SS, flanged / welded", 1), (f"insertion length {ins_len:.0f} mm", 1), ("RTD Pt100 + head transmitter", 1)]
            rows.append({"tag": i["tag"], "hookup": "thermowell", "tubing_m": 0.0, "components": comp, "tube_limit_m": 0.0, "ok": True})
        elif t == "LG":
            comp = [("level gauge reflex / magnetic", 1), ("nozzle pair 1\" flanged", 2), ("root valves", 2), ("drain + vent valves", 2)]
            rows.append({"tag": i["tag"], "hookup": "gauge glass on the vessel nozzles", "tubing_m": 0.0, "components": comp, "tube_limit_m": 0.0, "ok": True})
        elif t in ("PI", "TI"):
            comp = [("gauge / thermometer with isolation valve", 1)]
            rows.append({"tag": i["tag"], "hookup": "local indicator", "tubing_m": 0.0, "components": comp, "tube_limit_m": 0.0, "ok": True})
        elif t == "FV":
            comp = [("smart positioner HART", 1), ("air filter regulator", 1), ("instrument air tubing 6 mm (m)", 5.0)]
            rows.append({"tag": i["tag"], "hookup": "positioner", "tubing_m": 5.0, "components": comp, "tube_limit_m": 15.0, "ok": True})
        elif t == "XV":
            comp = [("solenoid valve 24 VDC Ex d, de-energise to trip", 1), ("limit switches ZSO / ZSC", 2), ("instrument air tubing 6 mm (m)", 5.0)]
            rows.append({"tag": i["tag"], "hookup": "SIS solenoid + limit switches", "tubing_m": 5.0, "components": comp, "tube_limit_m": 15.0, "ok": True})
        elif t == "AT":
            comp = [("sample take-off probe with isolation", 1), ("sample tubing 6 mm 316 SS (m)", 15.0), ("fast loop + filter + sample conditioning", 1)]
            rows.append({"tag": i["tag"], "hookup": "sample system to the analyser shelter", "tubing_m": 15.0, "components": comp, "tube_limit_m": SAMPLE_MAX_M, "ok": True})
    return rows


RANGES = {"PT": ("barg", lambda i, p: (0.0, 1.5 * p)), "TT": ("degC", lambda i, p: (-20.0, 1.2 * (p or 100.0) + 20.0)), "FT": ("m3/h", lambda i, p: (0.0, 1.25 * (p or 50.0))),
          "LT": ("%", lambda i, p: (0.0, 100.0)), "DPT": ("mbar", lambda i, p: (0.0, 500.0))}


def datasheets_and_io(prj, svc):
    inst = svc["instruments"]
    lines = {l.id: l for l in prj.lines}
    eq = {e.id: e for e in prj.equipment}
    sheets, io = [], []
    for i in inst:
        if not i["pos"]:
            continue
        ln = lines.get(i["line"])
        e = eq.get(i["owner"])
        t = i["type"]
        unit, span = "", ""
        if t == "PT":
            p = (ln.design_pressure_bar if ln and ln.design_pressure_bar else (e.operating_pressure_bar if e and e.operating_pressure_bar else 10.0)) or 10.0
            unit, rng = RANGES["PT"][0], RANGES["PT"][1](i, p)
            span = f"{rng[0]:g} to {rng[1]:.1f}"
        elif t == "TT":
            p = ln.design_temp_c if ln and ln.design_temp_c else 100.0
            unit, rng = "degC", RANGES["TT"][1](i, p)
            span = f"{rng[0]:g} to {rng[1]:.0f}"
        elif t == "FT":
            p = ln.flow_m3h if ln and ln.flow_m3h else None
            unit, rng = "m3/h", RANGES["FT"][1](i, p)
            span = f"{rng[0]:g} to {rng[1]:.0f}" + ("" if p else " (flow not given: placeholder)")
        elif t == "LT":
            unit = "%"
            span = "0 to 100 (vessel height %.0f mm)" % (e.size[2] if e and e.size else 0)
        elif t == "DPT":
            unit, span = "mbar", "0 to 500 (placeholder)"
        sheets.append({"tag": i["tag"], "type": i["desc"], "service": i.get("service", "") or (e.id if e else ""), "unit": unit, "range": span, "output": "4-20 mA HART" if i["electrical"] and t not in ("GD", "FD", "MCP", "XV", "XS") else
                       ("discrete / bus to F&G panel" if t in ("GD", "FD", "MCP") else "24 VDC discrete" if t in ("XV", "XS") else "local"), "process_connection": "1/2\" NPT-F / flange per hook-up", "wetted_material": "316 SS", "ip": "IP66", "ex": "Ex ia IIB T4" if t not in ("XV", "XS") else "Ex d IIB T4",
                       "accuracy": "0.075 % of span" if t in ("PT", "DPT", "LT", "FT") else "", "sis": bool(i.get("sis")), "note": i["note"]})
        if not i["electrical"]:
            continue
        system = "SIS" if i.get("sis") else SYSTEM.get(t, "BPCS")
        sig = {"PT": "AI", "TT": "AI", "FT": "AI", "LT": "AI", "DPT": "AI", "AT": "AI", "FV": "AO", "XS": "DI", "GD": "DI", "FD": "DI", "MCP": "DI", "XV": "DO"}.get(t, "AI")
        io.append({"tag": i["tag"], "system": system, "signal": sig, "jb": i.get("jb", ""), "desc": i["desc"], "xv_feedback": "2 x DI (ZSO / ZSC)" if t == "XV" else ""})
        if t == "XV":
            io.append({"tag": i["tag"] + "-ZSO", "system": system, "signal": "DI", "jb": i.get("jb", ""), "desc": "open limit switch", "xv_feedback": ""})
            io.append({"tag": i["tag"] + "-ZSC", "system": system, "signal": "DI", "jb": i.get("jb", ""), "desc": "closed limit switch", "xv_feedback": ""})
    # channel allocation: per system and signal, sorted by junction box so a multicable lands on neighbouring channels; 20 % spare
    alloc = {}
    for row in sorted(io, key=lambda r: (r["system"], r["signal"], r["jb"], r["tag"])):
        k = (row["system"], row["signal"])
        n = alloc.get(k, 0)
        alloc[k] = n + 1
        row["card"] = f"{row['system']}-{row['signal']}-{n // CARD + 1:02d}"
        row["channel"] = n % CARD + 1
    cards = {}
    for (sys_, sig), n in alloc.items():
        need = math.ceil(n * (1 + SPARE) / CARD)
        cards[f"{sys_} {sig}"] = {"channels_used": n, "cards": need, "spare_pct": round((need * CARD - n) / (need * CARD) * 100)}
    return sheets, io, cards


def loop_html(prj, svc, io):
    """One page of loop diagrams (inline SVG): field device - junction box - multicable - marshalling - barrier - I/O card channel."""
    cabs = {c["tag"]: c for c in svc["electrical"]["cables"]}
    parts = ["<!doctype html><meta charset=utf-8><title>Loop diagrams</title><style>body{font:13px sans-serif;margin:20px}h3{margin:18px 0 4px}svg{border:1px solid #bbb;background:#fff;margin-bottom:6px}</style>",
             "<h2>Loop diagrams (generated, to be checked against the vendor terminal details)</h2>"]
    byid = {i["tag"]: i for i in svc["instruments"]}
    for r in io:
        i = byid.get(r["tag"].replace("-ZSO", "").replace("-ZSC", ""))
        if not i or r["tag"].endswith("-ZSC"):
            continue
        cp = cabs.get(f"CI-{i['tag']}", {})
        mc = cabs.get(f"CM-{i.get('jb', '')}", {})
        pair = (svc["junction_boxes"][[j["id"] for j in svc["junction_boxes"]].index(i["jb"])]["instruments"].index(i["tag"]) + 1) if i.get("jb") in [j["id"] for j in svc["junction_boxes"]] else 0
        barrier = "Zener barrier / isolator (Ex i)" if r["system"] != "F&G" else "F&G panel input (line monitored)"
        blocks = [("Field", f"{i['tag']}<br>{i['desc']}"), (i.get("jb") or "-", f"TB pair {pair}"), ("Multicable", f"{mc.get('tag', '-')}<br>{mc.get('size', '')}"), ("Marshalling", "SUB-01 cabinet"), ("Barrier", barrier), (r["card"], f"ch {r['channel']} ({r['signal']})")]
        w = 150
        svg = [f"<svg width='{len(blocks) * w + 20}' height='96'>"]
        for k, (a, b) in enumerate(blocks):
            x = 10 + k * w
            svg.append(f"<rect x='{x}' y='10' width='{w - 30}' height='62' fill='#eef3f8' stroke='#345'/><text x='{x + 6}' y='28' font-weight='bold'>{a}</text>")
            svg.append(f"<foreignObject x='{x + 4}' y='32' width='{w - 38}' height='40'><div xmlns='http://www.w3.org/1999/xhtml' style='font-size:10px'>{b}</div></foreignObject>")
            if k < len(blocks) - 1:
                svg.append(f"<line x1='{x + w - 30}' y1='41' x2='{x + w}' y2='41' stroke='#345' stroke-width='2'/>")
        svg.append(f"<text x='10' y='90' font-size='10'>cable {cp.get('tag', '-')} {cp.get('size', '')} {cp.get('length_m', '')} m; Ex ia; shield earthed at the marshalling end only</text></svg>")
        parts.append(f"<h3>{i['tag']} - {i['desc']} ({r['system']})</h3>" + "".join(svg))
    return "\n".join(parts)


def check(prj, routes, std, svc) -> list:
    from ..model import QCItem
    items = []

    def add(sev, subj, msg):
        items.append(QCItem(check="instruments", severity=sev, subject=subj, message=msg, key=f"instruments|{subj}|{msg}"))
    sy = svc.get("instrument_systems") or {}
    for h in sy.get("hookups", []):
        if not h["ok"]:
            add("warning", h["tag"], f"{h['tag']}: impulse tubing {h['tubing_m']} m exceeds {h['tube_limit_m']:g} m ({h['hookup']}) - move the transmitter closer to the tap")
    for a in sy.get("analysers", []):
        if not a["ok"]:
            add("warning", a["tag"], f"{a['tag']}: sample line {a['sample_m']} m exceeds {SAMPLE_MAX_M:g} m - lag time too long, move the shelter or use a fast loop")
    for p in sy.get("psv", []):
        if not p["tail_clear"]:
            add("warning", p["line"], f"PSV tail pipe on {p['line']} is not clear of steel / pipes")
        if p["inlet_mm"] > PSV_INLET_MAX:
            add("warning", p["line"], f"PSV inlet pipe {p['inlet_mm']} mm from the line start exceeds {PSV_INLET_MAX:.0f} mm - check the 3 % inlet loss")
    eqs = {e.id: e for e in prj.equipment}
    gas = [i["pos"] for i in svc.get("instruments", []) if i["type"] == "GD" and i["pos"]]
    flame = [i["pos"] for i in svc.get("instruments", []) if i["type"] == "FD" and i["pos"]]
    for e in prj.equipment:
        ng = sum(1 for p in gas if math.dist(e.position, p[:2]) <= GAS_R)
        nf = sum(1 for p in flame if math.dist(e.position, p[:2]) <= FLAME_R)
        if ng < 2:
            add("warning", e.id, f"{e.id}: only {ng} gas detector(s) within {GAS_R / 1000:g} m (need 2 for voting)")
        if nf < 2:
            add("warning", e.id, f"{e.id}: only {nf} flame detector(s) within {FLAME_R / 1000:g} m (need 2 views)")
    for fn in sy.get("sis", {}).get("functions", []):
        if len(fn["level"]) != 3 or len(fn["pressure"]) != 3:
            add("warning", fn["equipment"], f"{fn['equipment']}: SIS 2oo3 incomplete ({len(fn['level'])} level / {len(fn['pressure'])} pressure transmitters placed)")
        if not fn["shutdown_valve"]:
            add("warning", fn["equipment"], f"{fn['equipment']}: no shutdown valve could be placed on the feed line")
        add("warning", fn["equipment"], f"{fn['equipment']}: SIS function is {fn['target_sil']}; PFDavg / proof-test interval are not calculated")
    return items
