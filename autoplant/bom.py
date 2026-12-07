"""Bill of materials per line + project material take-off (MTO), with components from the piping spec."""
from __future__ import annotations
import csv, io, math
from .model import Project, Route


def _line_components(prj: Project, ln, rt: Route, kids: list) -> list[dict]:
    """Every purchasable item on one line: pipe, elbows, tees/olets, flanges, gaskets, bolting, valves."""
    view, dm = prj.spec_view(ln.spec), prj.dims(ln)
    spec = view.spec
    nps = ln.nps
    pts = rt.points
    legs = [math.dist(a, b) for a, b in zip(pts, pts[1:])]
    bends = len(legs) - 1
    tk = dm.takeoff
    valve_len = sum(dm.ftf(v) for v, _ in rt.valve_positions)
    cut = max(sum(legs) - 2 * tk * bends - valve_len, 0.0)
    out = []

    def add(kind, code, desc, qty, unit, weight_each=None):
        out.append({"line": ln.id, "spec": ln.spec, "kind": kind, "nps": nps, "code": code, "description": desc,
                    "qty": round(qty, 3), "unit": unit, "weight_kg": None if weight_each is None else round(weight_each * qty, 2)})

    prow = view.pipe_row(nps)
    sched = (prow.schedule if prow else "") or ("SCH 40 (generic)" if spec is None else "")
    mat = spec.material if spec else ""
    add("pipe", prow.code if prow else "", (prow.description if prow and prow.description else f'Pipe {nps:g}" {sched} {mat}'.strip()),
        cut / 1000, "m", dm.weight_per_m)
    if bends:
        e = next((f for f in (spec.fittings if spec else []) if f.kind == "elbow90" and f.nps == nps), None)
        et = spec.elbow_type if spec else "LR"
        add("elbow", e.code if e else "", (e.description if e and e.description else f'Elbow 90° {et} BW {nps:g}" {mat}'.strip()), bends, "ea",
            e.weight_kg if e else None)
    for k in kids:
        br = view.branch_row(ln.nps, k.nps)
        typ = br.type if br else view.default_branch_type(ln.nps, k.nps)
        add("branch", br.code if br else "", (br.description if br and br.description else f'{typ.replace("_", " ").title()} {ln.nps:g}"x{k.nps:g}" {mat}'.strip()), 1, "ea")
    ends = 1 if ln.branch_of else 2
    fl = view.flange_row(nps)
    rating = (fl.rating if fl and fl.rating else (spec.rating if spec else ""))
    add("flange", fl.code if fl else "", (fl.description if fl and fl.description else f'Flange {fl.type if fl else "WN"} {nps:g}" {rating} {mat}'.strip()),
        ends, "ea", fl.weight_kg if fl else None)
    add("gasket", fl.gasket_code if fl else "", (fl.gasket_description if fl and fl.gasket_description else f'Gasket {nps:g}" {rating}'.strip()), ends, "ea")
    bolt = (f'{fl.bolt_size} x{fl.bolts}' if fl and fl.bolt_size and fl.bolts else (f'x{fl.bolts}' if fl and fl.bolts else "")).strip()
    add("bolting", "", " ".join(f'Bolt set {bolt} {nps:g}" {rating}'.split()), ends, "set")
    for vt, _ in rt.valve_positions:
        v = view.valve_row(vt, nps)
        add("valve", v.code if v else "", (v.description if v and v.description else f'{vt.title()} valve {nps:g}" {v.rating if v and v.rating else rating}'.strip()),
            1, "ea", v.weight_kg if v else None)
    return out


def components(prj: Project, routes: dict[str, Route]) -> list[dict]:
    kids: dict[str, list] = {}
    for l in prj.lines:
        if l.branch_of:
            kids.setdefault(l.branch_of, []).append(l)
    out = []
    for ln in prj.lines:
        rt = routes.get(ln.id)
        if rt is not None and rt.status == "routed":
            out += _line_components(prj, ln, rt, kids.get(ln.id, []))
    return out


def build_mto(prj: Project, routes: dict[str, Route]) -> list[dict]:
    """Aggregate identical items across the project (same code or, without a code, same description)."""
    agg: dict[tuple, dict] = {}
    for c in components(prj, routes):
        key = (c["kind"], c["code"] or c["description"], c["unit"])
        a = agg.setdefault(key, {"kind": c["kind"], "code": c["code"], "description": c["description"], "nps": c["nps"],
                                 "unit": c["unit"], "qty": 0.0, "weight_kg": 0.0, "lines": set()})
        a["qty"] += c["qty"]
        a["weight_kg"] += c["weight_kg"] or 0.0
        a["lines"].add(c["line"])
    # supports and their stanchion steel
    for s in prj.supports:
        ln = next((l for l in prj.lines if l.id == s.line), None)
        if ln is None:
            continue
        key = ("support", s.code or s.description, "ea")
        a = agg.setdefault(key, {"kind": "support", "code": s.code, "description": s.description or f"{s.kind} support", "nps": ln.nps,
                                 "unit": "ea", "qty": 0.0, "weight_kg": 0.0, "lines": set()})
        a["qty"] += 1
        a["weight_kg"] += s.weight_kg or 0.0
        a["lines"].add(s.line)
        if s.mounting == "stanchion" and s.height > 0:
            from .design import steel as _st
            sec = s.steel_section if s.steel_section in _st.HEB else ""
            code = f"STANCHION-{sec.replace(' ', '')}" if sec else "STANCHION"
            k2 = ("steel", code, "m")
            st = agg.setdefault(k2, {"kind": "steel", "code": code, "description": (f"Stanchion post {sec} S275 (sized by load, simplified check)" if sec else "Stanchion post, steel section (GENERIC - size by load)"), "nps": 0,
                                     "unit": "m", "qty": 0.0, "weight_kg": 0.0, "lines": set()})
            st["qty"] += s.height / 1000.0
            st["weight_kg"] += s.height / 1000.0 * (_st.mass_per_m(sec) if sec else 40.0)
            st["lines"].add(s.line)
    for r in (getattr(prj, "_steel", None) or []):                     # rack beams / columns and platform framing by section
        if r["kind"] in ("rack beam", "rack column", "platform deck beams", "platform column", "support beam", "support column") and r["section"] != "NONE":
            code = f"STEEL-{r['section'].replace(' ', '')}"
            st = agg.setdefault(("steel", code, "m"), {"kind": "steel", "code": code, "description": f"{r['section']} S275 ({r['kind']})", "nps": 0, "unit": "m", "qty": 0.0, "weight_kg": 0.0, "lines": set()})
            n = r.get("count", 1)
            st["qty"] += r["length_mm"] / 1000.0 * n
            st["weight_kg"] += r["mass_kg"]
    sdl = getattr(prj, "steel_detail", None) or {}
    for m in sdl.get("members", []):
        code = f"STEEL-{m['section'].replace(' ', '')}"
        st = agg.setdefault(("steel", code, "m"), {"kind": "steel", "code": code, "description": f"{m['section']} S275 ({m['kind']})", "nps": 0, "unit": "m", "qty": 0.0, "weight_kg": 0.0, "lines": set()})
        st["qty"] += m["length_mm"] / 1000.0
        st["weight_kg"] += m["mass_kg"]
    for b in sdl.get("braces", []):
        if b["section"] == "NONE":
            continue
        code = f"BRACE-{b['section'].replace(' ', '')}"
        st = agg.setdefault(("steel", code, "m"), {"kind": "steel", "code": code, "description": f"{b['section']} S275 angle brace", "nps": 0, "unit": "m", "qty": 0.0, "weight_kg": 0.0, "lines": set()})
        st["qty"] += b["length_mm"] / 1000.0
        st["weight_kg"] += b["mass_kg"]
    if sdl.get("plate_mass_kg"):
        st = agg.setdefault(("steel", "PLATE-S275", "kg"), {"kind": "steel", "code": "PLATE-S275", "description": "Base / end / gusset / cleat plates S275 (indicative)", "nps": 0, "unit": "kg", "qty": 0.0, "weight_kg": 0.0, "lines": set()})
        st["qty"] += sdl["plate_mass_kg"]
        st["weight_kg"] += sdl["plate_mass_kg"]
    for dia, n in (sdl.get("bolt_counts") or {}).items():
        st = agg.setdefault(("steel", f"BOLT-M{dia}-8.8", "ea"), {"kind": "steel", "code": f"BOLT-M{dia}-8.8", "description": f"Bolt M{dia} class 8.8 with nut / washers (structural + anchor)", "nps": 0, "unit": "ea", "qty": 0.0,
                                                             "weight_kg": 0.0, "lines": set()})
        st["qty"] += n
        st["weight_kg"] += n * (0.35 * (int(dia) / 20.0) ** 2)
    for c in prj.chainwheels:
        st = agg.setdefault(("steel", "CHAINWHEEL", "ea"), {"kind": "steel", "code": "CHAINWHEEL", "description": "Chainwheel with chain for an elevated hand valve", "nps": 0, "unit": "ea", "qty": 0.0, "weight_kg": 0.0, "lines": set()})
        st["qty"] += 1
        st["weight_kg"] += 12.0
        st["lines"].add(c["line"])
    for p in list(prj.platforms) + list(prj.level_decks):
        for code, desc, qty, unit, wt in ((f"PLATFORM-GRATING", "Platform deck grating (indicative)", p["area_m2"], "m2", p["area_m2"] * 25.0),
                                           (f"PLATFORM-HANDRAIL", "Handrail with toe board (indicative)", p["rail_m"], "m", p["rail_m"] * 12.0),
                                           (f"ACCESS-{p['access']['type'].upper()}", f"Access {p['access']['type']} to platform (indicative)", 1, "ea", p["weight_kg"] - p["area_m2"] * 45.0 - p["rail_m"] * 12.0)):
            a = agg.setdefault(("steel", code, unit), {"kind": "steel", "code": code, "description": desc, "nps": 0, "unit": unit, "qty": 0.0, "weight_kg": 0.0, "lines": set()})
            a["qty"] += qty
            a["weight_kg"] += max(wt, 0.0)
    for ln in prj.lines:                                   # vents (high points) and drains (low points)
        rt = routes.get(ln.id)
        for vd in (rt.vents_drains if rt is not None else []):
            code = f"VENT-DRAIN-{vd['nps']:g}"
            a = agg.setdefault(("valve", code, "ea"), {"kind": "valve", "code": code, "description": f"Vent / drain assembly NPS {vd['nps']:g}: gate valve + nipple + cap (GENERIC)",
                                                       "nps": vd["nps"], "unit": "ea", "qty": 0.0, "weight_kg": 0.0, "lines": set()})
            a["qty"] += 1
            a["weight_kg"] += 3.0 + 2.0 * vd["nps"]
            a["lines"].add(ln.id)
    rows = []
    for a in sorted(agg.values(), key=lambda a: (["pipe", "elbow", "branch", "flange", "gasket", "bolting", "valve", "support", "steel"].index(a["kind"]), a["nps"], a["code"])):
        rows.append({"kind": a["kind"], "code": a["code"], "description": a["description"], "nps": a["nps"], "unit": a["unit"],
                     "qty": round(a["qty"], 2) if a["unit"] in ("m", "m2") else int(round(a["qty"])), "weight_kg": round(a["weight_kg"], 1),
                     "lines": len(a["lines"])})
    return rows


def support_rows(prj: Project) -> list[dict]:
    """Support schedule (one row per support) - the hand-off to structural / stress / procurement."""
    return [{"tag": s.id, "line": s.line, "type": s.kind, "mounting": s.mounting, "x_mm": round(s.pos[0]), "y_mm": round(s.pos[1]),
             "el_mm": round(s.pos[2]), "s_along_line_mm": round(s.s), "stanchion_height_mm": round(s.height) if s.mounting in ("stanchion", "rack_beam") else "",
             "load_operating_kN": round(s.load_op_n / 1000, 2), "load_hydrotest_kN": round(s.load_hydro_n / 1000, 2),
             "lateral_est_kN": round(s.lateral_n / 1000, 2),
             "hot_load_kN": round(s.hot_load_n / 1000, 2) if s.kind in ("spring", "constant") else "", "cold_load_kN": round(s.cold_load_n / 1000, 2) if s.kind in ("spring", "constant") else "",
             "spring_rate_N_per_mm": s.spring_rate_n_mm if s.kind == "spring" else "", "travel_mm": s.travel_mm if s.kind in ("spring", "constant") else "",
             "snubber_axis": s.axis.upper() if s.kind == "snubber" else "", "snubber_capacity_kN": round(s.capacity_n / 1000, 1) if s.kind == "snubber" else "", "code": s.code, "description": s.description,
             "origin": "auto" if s.auto else "manual", "note": s.note} for s in prj.supports]


def support_csv(rows: list[dict]) -> str:
    return _csv(rows)


def build_bom(prj: Project, routes: dict[str, Route]) -> list[dict]:
    comps = components(prj, routes)
    by_line: dict[str, list] = {}
    for c in comps:
        by_line.setdefault(c["line"], []).append(c)
    rows = []
    for ln in prj.lines:
        rt = routes.get(ln.id)
        if rt is None or rt.status != "routed":
            continue
        cs = by_line.get(ln.id, [])
        dm = prj.dims(ln)
        spec = prj.spec_view(ln.spec).spec
        count = lambda k: int(round(sum(c["qty"] for c in cs if c["kind"] == k)))
        legs = [math.dist(a, b) for a, b in zip(rt.points, rt.points[1:])]
        pipe = next(c for c in cs if c["kind"] == "pipe")
        rows.append({"line": ln.id, "service": ln.service, "spec": ln.spec, "nps": ln.nps,
                     "material": spec.material if spec else "", "rating": spec.rating if spec else "",
                     "od_mm": dm.od, "wall_mm": dm.wall,
                     "route_length_m": round(sum(legs) / 1000, 3), "pipe_cut_length_m": pipe["qty"],
                     "elbows_90_lr": count("elbow"), "tees": count("branch"), "flanges_wn": count("flange"),
                     "gaskets": count("gasket"), "bolt_sets": count("bolting"),
                     "valves": ";".join(v for v, _ in rt.valve_positions),
                     "weight_kg": round(sum(c["weight_kg"] or 0 for c in cs if c["kind"] in ("pipe",)), 1)})
    return rows


def _csv(rows: list[dict]) -> str:
    if not rows:
        return ""
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=list(rows[0]))
    w.writeheader()
    w.writerows(rows)
    return buf.getvalue()


def bom_csv(rows: list[dict]) -> str:
    return _csv(rows)


def mto_csv(rows: list[dict]) -> str:
    return _csv(rows)
