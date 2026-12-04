"""Manual editing on top of the automatic result.

Edits are applied to the saved model (positions, nozzles, lines). Only what an edit touches is
re-routed - everything else is kept as is - then QC is re-run on the whole model, so a manual
change can never bypass the checks. Each edit snapshots the previous model for undo."""
from __future__ import annotations
import json, os, shutil, time
from .model import Project, Route, Equipment, Line, Nozzle, split_ref
from . import pipeline, rack as rackmod
from .standards import get_profile

OUTPUTS_DEFAULT = ["ifc", "dxf", "iso_pdf", "iso_svg", "iso_dxf", "ga_pdf", "ga_dxf", "bom_csv", "qc_report", "clash_report", "viewer", "stress", "design", "steel"]


class EditError(ValueError):
    pass


def load_state(out_dir: str) -> tuple[Project, dict[str, Route]]:
    with open(os.path.join(out_dir, "model.json")) as f:
        m = json.load(f)
    prj = Project(**m["project"])
    routes = {k: Route(**v) for k, v in m["routes"].items()}
    return prj, routes


def _support_op(prj, op):
    """Manual support edits. The first manual edit on a line freezes its current auto supports as manual ones,
    so the engineer starts from the automatic layout; `auto_supports` hands the line back to the generator."""
    from .model import Support
    kind = op["op"]
    by = {l.id: l for l in prj.lines}
    if kind == "auto_supports":
        ln = by.get(op["line"])
        if ln is None:
            raise EditError(f"unknown line {op['line']}")
        ln.supports_manual = False
        prj.supports = [s for s in prj.supports if s.line != ln.id]
        return
    if kind == "add_support":
        ln = by.get(op["line"])
        if ln is None:
            raise EditError(f"unknown line {op['line']}")
    else:
        sup = next((s for s in prj.supports if s.id == op["id"]), None)
        if sup is None:
            raise EditError(f"unknown support {op['id']}")
        ln = by[sup.line]
    for s in prj.supports:
        if s.line == ln.id:
            s.auto = False
    ln.supports_manual = True
    if kind == "add_support":
        k = op.get("kind", "rest")
        if k not in ("rest", "guide", "anchor", "riser_guide", "hanger", "spring", "constant", "snubber"):
            raise EditError(f"unknown support kind {k!r}")
        if float(op["s"]) <= 0:
            raise EditError("support position s must be > 0 mm from the line start")
        axis = str(op.get("axis", "")).lower()
        if k == "snubber" and axis not in ("x", "y", "z"):
            raise EditError("a snubber needs axis x, y or z (global direction it restrains)")
        prj.supports.append(Support(id="NEW", line=ln.id, s=float(op["s"]), pos=(0, 0, 0), kind=k, auto=False, axis=axis if k == "snubber" else ""))
    elif kind == "move_support":
        if float(op["s"]) <= 0:
            raise EditError("support position s must be > 0 mm from the line start")
        sup.s = float(op["s"])
    elif kind == "delete_support":
        prj.supports = [s for s in prj.supports if s.id != sup.id]


def _check_transient(prj, ev: dict) -> dict:
    """Validate and normalise a time-history event (see autoplant.stress.transient)."""
    typ = ev.get("type")
    out = {"type": typ, "id": str(ev.get("id") or f"T{len(prj.transients) + 1}")}
    ids = {l.id for l in prj.lines}
    if typ == "valve_closure":
        if ev.get("line") not in ids:
            raise EditError(f"unknown line {ev.get('line')!r}")
        try:
            v, tc = float(ev.get("velocity_ms", 0)), float(ev.get("closure_s", 0))
        except (TypeError, ValueError):
            raise EditError("velocity_ms and closure_s must be numbers")
        if v <= 0 or v > 30:
            raise EditError("velocity_ms must be between 0 and 30 m/s")
        if tc < 0 or tc > 600:
            raise EditError("closure_s must be between 0 and 600 s")
        out.update(line=ev["line"], velocity_ms=v, closure_s=tc)
        for k in ("valve", "s", "bulk_modulus_mpa", "density"):
            if ev.get(k) is not None:
                out[k] = float(ev[k]) if k != "valve" else int(ev[k])
    elif typ in ("force_history", "base_acceleration"):
        if ev.get("axis") not in ("x", "y", "z"):
            raise EditError("axis must be x, y or z")
        try:
            table = [[float(a), float(b)] for a, b in ev.get("table", [])]
        except (TypeError, ValueError):
            raise EditError("table must be a list of [time s, value] pairs")
        if len(table) < 2 or table[0][0] < 0 or any(b[0] <= a[0] for a, b in zip(table, table[1:])):
            raise EditError("table needs at least 2 points with increasing times starting at >= 0 s")
        out.update(axis=ev["axis"], table=table)
        if typ == "force_history":
            if ev.get("line") not in ids:
                raise EditError(f"unknown line {ev.get('line')!r}")
            if ev.get("s") is None or float(ev["s"]) <= 0:
                raise EditError("force_history needs a position s (mm along the line, > 0)")
            out.update(line=ev["line"], s=float(ev["s"]))
    else:
        raise EditError("transient type must be valve_closure, force_history or base_acceleration")
    return out


def _sig(prj, ln):
    """Geometry-relevant dimensions of a line (what a spec change can alter)."""
    dm = prj.dims(ln)
    return (round(dm.od, 2), round(dm.takeoff, 2), tuple(round(dm.ftf(v), 1) for v in ln.valves))


def _lines_of(prj, eid):
    return {l.id for l in prj.lines for ref in (l.from_, l.to) if not ref.startswith("@") and split_ref(ref)[0] == eid}


def _descendants(prj, ids):
    out, todo = set(ids), list(ids)
    while todo:
        x = todo.pop()
        for l in prj.lines:
            if l.branch_of == x and l.id not in out:
                out.add(l.id)
                todo.append(l.id)
    return out


def apply_ops(prj: Project, ops: list[dict]) -> set[str]:
    """Mutate the project; return ids of lines whose routes are no longer valid."""
    dirty: set[str] = set()
    for op in ops:
        kind = op.get("op")
        if kind == "move_equipment":
            e = prj.eq(op["id"])
            x = op["x"] if "x" in op else e.position[0] + op.get("dx", 0.0)
            y = op["y"] if "y" in op else e.position[1] + op.get("dy", 0.0)
            p = prj.grid_pitch
            e.position = (round(x / p) * p, round(y / p) * p)
            dirty |= _lines_of(prj, e.id)
        elif kind == "set_elevation":
            e = prj.eq(op["id"])
            e.elevation = round(float(op["z"]) / prj.grid_pitch) * prj.grid_pitch
            dirty |= _lines_of(prj, e.id)
        elif kind == "set_line":
            ln = next((l for l in prj.lines if l.id == op["id"]), None)
            if ln is None:
                raise EditError(f"unknown line {op['id']}")
            if "nps" in op and float(op["nps"]) != ln.nps:
                ln.nps = float(op["nps"])
                dirty.add(ln.id)
            if "spec" in op and str(op["spec"]) != ln.spec:
                before = _sig(prj, ln)
                ln.spec = str(op["spec"])
                if _sig(prj, ln) != before:
                    dirty.add(ln.id)
            if "service" in op:
                ln.service = str(op["service"])
            if "temp" in op:
                ln.design_temp_c = None if op["temp"] in (None, "") else float(op["temp"])
            if "pressure" in op:
                ln.design_pressure_bar = None if op["pressure"] in (None, "") else float(op["pressure"])
            if "insulation" in op:
                v = None if op["insulation"] in (None, "") else float(op["insulation"])
                if v is not None and not 0 <= v <= 300:
                    raise EditError("insulation must be between 0 and 300 mm")
                if v != ln.insulation_mm:
                    ln.insulation_mm = v
                    dirty.add(ln.id)               # the clash radius changes
            if "slope" in op:
                v = None if op["slope"] in (None, "") else float(op["slope"])
                if v is not None and not 0 <= v <= 10:
                    raise EditError("slope must be between 0 and 10 %")
                ln.slope_pct = v
            if "vapor_pressure" in op:
                ln.vapor_pressure_bar = None if op["vapor_pressure"] in (None, "") else float(op["vapor_pressure"])
            if "relief" in op:
                from .process import relief as _rl
                if op["relief"]:
                    try:
                        _rl.required_area(op["relief"])
                    except (KeyError, ValueError, TypeError) as e:
                        raise EditError(f"invalid relief data: {e}")
                    ln.relief = dict(op["relief"])
                else:
                    ln.relief = None
            if "two_phase" in op:
                from .design import hydraulics as _hy
                if op["two_phase"]:
                    try:
                        _hy.two_phase(op["two_phase"], 100.0, 10.0)
                    except (KeyError, ValueError, TypeError) as e:
                        raise EditError(f"invalid two-phase data: {e}")
                    ln.two_phase = dict(op["two_phase"])
                else:
                    ln.two_phase = None
            if "flow" in op:
                ln.flow_m3h = None if op["flow"] in (None, "") else float(op["flow"])
                if ln.flow_m3h is not None and ln.flow_m3h <= 0:
                    raise EditError("flow must be > 0 m3/h")
            if "corrosion" in op:
                ln.corrosion_mm = None if op["corrosion"] in (None, "") else float(op["corrosion"])
            if "valves" in op:
                ln.valves = [str(v) for v in op["valves"]]
                dirty.add(ln.id)          # valve positions depend on the route
        elif kind == "autosize":
            from .design import check as dcheck
            std_ = get_profile(prj.standard)
            hit = [l for l in prj.lines if (op.get("line") in (None, "all") or l.id == op["line"])]
            if op.get("line") not in (None, "all") and not hit:
                raise EditError(f"unknown line {op['line']}")
            n_ch = 0
            for l in hit:
                rec = dcheck.recommended_nps(prj, l, std_)
                if rec is not None and rec != l.nps:
                    l.nps = rec
                    dirty.add(l.id)
                    n_ch += 1
            if not n_ch and op.get("line") not in (None, "all"):
                raise EditError("no flow given for that line, or its size already meets the limits")
        elif kind == "remap_spec":
            to = str(op["to"])
            if prj.specs and to not in prj.specs:
                raise EditError(f"class {to!r} is not in the imported spec (available: {', '.join(sorted(prj.specs))})")
            hit = [l for l in prj.lines if l.spec == op["from"]]
            if not hit:
                raise EditError(f"no line uses class {op['from']!r}")
            for l in hit:
                before = _sig(prj, l)
                l.spec = to
                if _sig(prj, l) != before:
                    dirty.add(l.id)
        elif kind in ("add_support", "move_support", "delete_support", "auto_supports"):
            _support_op(prj, op)
        elif kind == "set_conditions_all":
            for l in prj.lines:
                if "temp" in op:
                    l.design_temp_c = None if op["temp"] in (None, "") else float(op["temp"])
                if "pressure" in op:
                    l.design_pressure_bar = None if op["pressure"] in (None, "") else float(op["pressure"])
        elif kind == "remove_loops":
            ln = next((l for l in prj.lines if l.id == op["line"]), None)
            if ln is None:
                raise EditError(f"unknown line {op['line']}")
            dirty.add(ln.id)                       # re-route from scratch; a loop is only added again if it is still needed
        elif kind == "set_stress":
            if "autofix" in op:
                prj.stress_autofix = bool(op["autofix"])
            if "autoloops" in op:
                prj.stress_autoloops = bool(op["autoloops"])
            if "code" in op:
                if op["code"] not in ("B31.3", "B31.1", "EN13480", "B31.4", "B31.8"):
                    raise EditError("code must be one of B31.3, B31.1, EN13480, B31.4, B31.8")
                prj.stress_code = op["code"]
            if "joints" in op:
                prj.joints_auto = bool(op["joints"])
            if "cycles" in op:
                v = int(op["cycles"])
                if v < 1 or v > 10 ** 9:
                    raise EditError("cycles must be between 1 and 1e9")
                prj.cycles = v
            if "smys" in op:
                v = float(op["smys"])
                if not 100 <= v <= 1000:
                    raise EditError("smys must be between 100 and 1000 MPa")
                prj.smys_mpa = v
            if "design_factor" in op:
                v = float(op["design_factor"])
                if not 0.3 <= v <= 0.8:
                    raise EditError("design_factor must be between 0.3 and 0.8")
                prj.design_factor = v
            if "install_temp" in op:
                prj.install_temp_c = float(op["install_temp"])
        elif kind == "set_dynamic":
            if "seismic_g" in op:
                g = float(op["seismic_g"])
                if g < 0 or g > 3:
                    raise EditError("seismic_g must be between 0 and 3 (g)")
                prj.seismic_g = g
            if "wind_speed" in op:
                v = float(op["wind_speed"])
                if v < 0 or v > 100:
                    raise EditError("wind_speed must be between 0 and 100 m/s")
                prj.wind_speed_ms = v
            if "rs_damping" in op:
                z = float(op["rs_damping"])
                if not 0.005 <= z <= 0.2:
                    raise EditError("rs_damping must be between 0.005 and 0.2 (critical damping ratio)")
                prj.rs_damping = z
            if "rs_combination" in op:
                if op["rs_combination"] not in ("cqc", "srss"):
                    raise EditError("rs_combination must be cqc or srss")
                prj.rs_combination = op["rs_combination"]
            if "rs_spectrum" in op:
                try:
                    pts = [[float(f), float(a)] for f, a in (op["rs_spectrum"] or [])]
                except (TypeError, ValueError):
                    raise EditError("rs_spectrum must be a list of [frequency Hz, acceleration g] pairs")
                if pts and (len(pts) < 2 or any(f <= 0 or a < 0 for f, a in pts) or len({f for f, _ in pts}) != len(pts)):
                    raise EditError("rs_spectrum needs at least 2 points with distinct positive frequencies and non-negative accelerations")
                prj.rs_spectrum = sorted(pts)
            for key, attr in (("response_spectrum", "response_spectrum"), ("hydrotest", "hydrotest"), ("psv_thrust", "psv_thrust"), ("springs", "springs_auto"), ("snubbers", "snubbers_auto")):
                if key in op:
                    setattr(prj, attr, bool(op[key]))
        elif kind == "add_transient":
            ev = _check_transient(prj, op.get("event") or {k: v for k, v in op.items() if k != "op"})
            prj.transients = [e for e in prj.transients if e.get("id") != ev["id"]] + [ev]
        elif kind == "remove_transient":
            if op.get("id") in (None, "all"):
                prj.transients = []
            elif not any(e.get("id") == op["id"] for e in prj.transients):
                raise EditError(f"unknown transient {op['id']}")
            else:
                prj.transients = [e for e in prj.transients if e.get("id") != op["id"]]
        elif kind == "reroute":
            dirty.add(op["id"])
        elif kind == "set_nozzle":
            e = prj.eq(op["equipment"])
            nz = next((n for n in e.nozzles if n.id == op["nozzle"]), None)
            if nz is None:
                raise EditError(f"unknown nozzle {op['equipment']}.{op['nozzle']}")
            if "direction" in op:
                nz.direction = op["direction"]
                nz.offset = None          # re-derived on the new face
            if "offset" in op:
                nz.offset = tuple(op["offset"])
            dirty |= _lines_of(prj, e.id)
        elif kind == "set_spacing":
            tbl = dict(prj.spacing_table)
            a, b = str(op.get("a", "")).lower(), str(op.get("b", "")).lower()
            if not a or not b:
                raise EditError("give the two categories a and b")
            key = "|".join(sorted((a, b)))
            if op.get("distance") is None:
                tbl.pop(key, None)
            else:
                d = float(op["distance"])
                if d < 0 or d > 500:
                    raise EditError("distance must be between 0 and 500 m")
                tbl[key] = d
            prj.spacing_table = tbl
        elif kind == "set_equipment_process":
            e = prj.eq(op["equipment"])
            for key, attr in (("operating_pressure", "operating_pressure_bar"), ("liquid_level", "liquid_level_mm"), ("npshr", "npshr_m")):
                if key in op:
                    v = None if op[key] in (None, "") else float(op[key])
                    if v is not None and key != "operating_pressure" and v < 0:
                        raise EditError(f"{key} must be >= 0")
                    setattr(e, attr, v)
            if "category" in op:
                e.category = str(op["category"])
        elif kind == "set_nozzle_allowables":
            if "equipment" in op:
                e = prj.eq(op["equipment"])
                nz = next((n for n in e.nozzles if n.id == op.get("nozzle")), None)
                if nz is None:
                    raise EditError(f"unknown nozzle {op['equipment']}.{op.get('nozzle')}")
                for key, attr in (("force", "allow_force_n"), ("moment", "allow_moment_nm")):
                    if key in op:
                        v = None if op[key] in (None, "") else float(op[key])
                        if v is not None and v <= 0:
                            raise EditError(f"{key} must be > 0")
                        setattr(nz, attr, v)
            elif "kind" in op:
                f, m = op.get("force_per_nps"), op.get("moment_per_nps")
                if f is None and m is None:
                    prj.nozzle_allow_per_nps.pop(op["kind"], None)
                else:
                    if float(f) <= 0 or float(m) <= 0:
                        raise EditError("force_per_nps and moment_per_nps must be > 0")
                    prj.nozzle_allow_per_nps = {**prj.nozzle_allow_per_nps, op["kind"]: [float(f), float(m)]}
            else:
                raise EditError("give an equipment + nozzle, or a kind with force_per_nps / moment_per_nps")
        elif kind == "add_expansion_joint":
            ln = next((l for l in prj.lines if l.id == op["line"]), None)
            if ln is None:
                raise EditError(f"unknown line {op['line']}")
            try:
                j = {"s": float(op["s"]), "length_mm": float(op.get("length_mm", 400.0))}
                for k in ("rate_n_mm", "lateral_rate_n_mm", "capacity_mm", "area_mm2"):
                    if op.get(k) is not None:
                        j[k] = float(op[k])
            except (TypeError, ValueError, KeyError):
                raise EditError("expansion joint needs a numeric position s (and numeric options)")
            if j["length_mm"] < 100 or any(v <= 0 for k, v in j.items() if k != "s"):
                raise EditError("expansion joint length / rates / capacity must be positive (length >= 100 mm)")
            ln.expansion_joints = [x for x in ln.expansion_joints if abs(x["s"] - j["s"]) > j["length_mm"]] + [j]
            dirty.add(ln.id)            # supports are regenerated around the joint
        elif kind == "remove_expansion_joint":
            ln = next((l for l in prj.lines if l.id == op["line"]), None)
            if ln is None:
                raise EditError(f"unknown line {op['line']}")
            if not ln.expansion_joints:
                raise EditError("the line has no expansion joint")
            ln.expansion_joints = [] if op.get("s") is None else [x for x in ln.expansion_joints if abs(x["s"] - float(op["s"])) > 1.0]
        elif kind == "add_line":
            if any(l.id == op["id"] for l in prj.lines):
                raise EditError(f"line {op['id']} exists")
            for ref in (op["from"], op["to"]):
                if not ref.startswith("@") and split_ref(ref)[0] not in {e.id for e in prj.equipment}:
                    raise EditError(f"unknown equipment in {ref}")
            prj.lines.append(Line(id=op["id"], **{"from": op["from"]}, to=op["to"], nps=float(op["nps"]),
                                  spec=op.get("spec", "A1"), service=op.get("service", ""), valves=op.get("valves", [])))
            dirty.add(op["id"])
        elif kind == "delete_line":
            if not any(l.id == op["id"] for l in prj.lines):
                raise EditError(f"unknown line {op['id']}")
            gone = _descendants(prj, [op["id"]])
            prj.lines = [l for l in prj.lines if l.id not in gone]
        elif kind == "add_equipment":
            if any(e.id == op["id"] for e in prj.equipment):
                raise EditError(f"equipment {op['id']} exists")
            prj.equipment.append(Equipment(id=op["id"], kind=op.get("kind", "generic"), size=op.get("size"),
                                           elevation=op.get("elevation"), position=tuple(op["position"]),
                                           area=op.get("area")))
        elif kind == "delete_equipment":
            if _lines_of(prj, op["id"]):
                raise EditError(f"{op['id']} still has lines; delete them first")
            prj.equipment = [e for e in prj.equipment if e.id != op["id"]]
        else:
            raise EditError(f"unknown op {kind!r}")
    return _descendants(prj, dirty)


def _invalid_by_geometry(prj, routes, std, skip: set[str]) -> set[str]:
    """Kept routes that now hit moved equipment / steel (cheap box test)."""
    bad = set()
    solids = [(e.box()) for e in prj.equipment] + [(lo, hi) for _, lo, hi in rackmod.boxes(prj)]
    for lid, rt in routes.items():
        if lid in skip or rt.status != "routed":
            continue
        r = next((prj.dims(l).r for l in prj.lines if l.id == lid), 0.0)
        for a, b in zip(rt.points, rt.points[1:]):
            ax = [i for i in range(3) if abs(b[i] - a[i]) > 1.0]
            k = [0.0 if (len(ax) == 1 and i == ax[0]) else r for i in range(3)]
            lo = [min(a[i], b[i]) - k[i] for i in range(3)]
            hi = [max(a[i], b[i]) + k[i] for i in range(3)]
            if any(all(lo[i] < s_hi[i] - 1 and s_lo[i] < hi[i] - 1 for i in range(3)) for s_lo, s_hi in solids):
                bad.add(lid)
                break
    return bad


def _run_edit(out_dir: str, mutate, record: dict, outputs=None, author: str = "") -> dict:
    """Snapshot -> mutate(prj) -> set of dirty line ids -> re-route only those -> QC -> outputs."""
    t0 = time.time()
    prj, routes = load_state(out_dir)
    qcp = os.path.join(out_dir, "qc_report.json")
    before = json.load(open(qcp)) if os.path.exists(qcp) else None
    hist = os.path.join(out_dir, "..", "history")
    os.makedirs(hist, exist_ok=True)
    n = len(os.listdir(hist)) + 1
    snap = os.path.join(hist, f"{n:04d}")
    os.makedirs(snap)
    shutil.copy(os.path.join(out_dir, "model.json"), snap)
    json.dump({**record, "author": author, "time": time.time()}, open(os.path.join(snap, "edit.json"), "w"))
    try:
        dirty = mutate(prj)
    except Exception:
        shutil.rmtree(snap)
        raise
    prj.notes = [x for x in prj.notes if not x.startswith("pipe rack")]
    std = get_profile(prj.standard)
    was_rack = prj.rack.active
    rackmod.finalize(prj, std)
    from . import layout
    layout.apply_templates(prj)
    layout.auto_nozzles(prj, std)
    keep = {k: v for k, v in routes.items() if k not in dirty and any(l.id == k for l in prj.lines)}
    if prj.rack.active != was_rack:
        keep = {}
    keep = {k: v for k, v in keep.items() if k not in _invalid_by_geometry(prj, keep, std, set())}
    res = pipeline.run(prj, out_dir, outputs or OUTPUTS_DEFAULT, prj.standard, keep=keep)
    rerouted = [k for k, r in res.routes.items() if k not in keep]
    return {"version": n, "rerouted": sorted(rerouted), "kept": len(keep), "seconds": round(time.time() - t0, 2),
            "status": res.status, "errors": res.qc.errors, "warnings": res.qc.warnings,
            "errors_before": None if before is None else before["errors"]}


def edit_dir(out_dir: str, ops: list[dict], outputs=None, author: str = "") -> dict:
    """Apply `ops` to the model saved in out_dir, re-route what changed, re-run QC and rewrite outputs."""
    return _run_edit(out_dir, lambda prj: apply_ops(prj, ops), {"ops": ops}, outputs, author)


class SpecImportError(ValueError):
    def __init__(self, report):
        super().__init__("; ".join(f"{i.table}{'' if i.row is None else ' row ' + str(i.row)}: {i.message}" for i in report.errors[:5]))
        self.report = report


def import_spec_dir(out_dir: str, name: str, data: bytes | None, outputs=None, author: str = "") -> dict:
    """Replace the project's piping spec (data=None -> back to the built-in generic catalogue).
    Only lines whose pipe size / elbow / valve dimensions change are re-routed; QC re-runs on everything."""
    import hashlib
    from . import spec as specmod
    report = None
    if data is not None:
        new_specs, report = specmod.load_spec(name, data)
        if not report.ok:
            raise SpecImportError(report)
    else:
        new_specs = {}

    def mutate(prj):
        old = {l.id: _sig(prj, l) for l in prj.lines}
        prj.specs = new_specs
        prj.spec_source = ({"name": name, "sha1": hashlib.sha1(data).hexdigest()[:12], "imported_at": time.time(),
                            "classes": report.classes, "warnings": [i.model_dump() for i in report.warnings]}
                           if data is not None else {})
        return _descendants(prj, {l.id for l in prj.lines if _sig(prj, l) != old[l.id]})

    out = _run_edit(out_dir, mutate, {"ops": [{"op": "import_spec", "file": name if data is not None else None}]}, outputs, author)
    out["spec_warnings"] = 0 if report is None else len(report.warnings)
    return out


def import_lists_dir(out_dir: str, name: str, data: bytes, outputs=None, author: str = "") -> dict:
    """Merge an equipment / line list workbook into the project: new equipment and lines are added, existing ones (same tag / line number) are updated
    with the values the workbook gives. Lines whose size, class, valves, insulation or end points change are re-routed. Nothing is deleted."""
    from . import io_lists
    new, rep = io_lists.read_workbook(data)
    stats = {"added_equipment": 0, "updated_equipment": 0, "added_lines": 0, "updated_lines": 0}

    def mutate(prj):
        dirty = set()
        eq = {e.id: e for e in prj.equipment}
        for ne in new.equipment:
            e = eq.get(ne.id)
            if e is None:
                prj.equipment.append(ne)
                stats["added_equipment"] += 1
                continue
            changed = False
            for attr in ("kind", "size", "elevation", "position", "area"):
                v = getattr(ne, attr)
                if v is not None and v != getattr(e, attr) and not (attr == "kind" and v == "generic"):
                    setattr(e, attr, v)
                    changed = True
            have = {n.id: n for n in e.nozzles}
            for nz in ne.nozzles:
                if nz.id not in have:
                    e.nozzles.append(nz)
                    changed = True
                elif (nz.direction, nz.offset) != (have[nz.id].direction, have[nz.id].offset) and (nz.direction or nz.offset):
                    have[nz.id].direction, have[nz.id].offset = nz.direction or have[nz.id].direction, nz.offset or have[nz.id].offset
                    changed = True
            if changed:
                stats["updated_equipment"] += 1
                dirty |= _lines_of(prj, e.id)
        by = {l.id: l for l in prj.lines}
        for nl in new.lines:
            l = by.get(nl.id)
            if l is None:
                prj.lines.append(nl)
                dirty.add(nl.id)
                stats["added_lines"] += 1
                continue
            geo = (l.nps, l.spec, tuple(l.valves), l.insulation_mm, l.from_, l.to)
            for attr in ("nps", "spec", "service", "valves", "design_temp_c", "design_pressure_bar", "flow_m3h", "insulation_mm", "slope_pct", "corrosion_mm"):
                v = getattr(nl, attr)
                if v not in (None, "", []):
                    setattr(l, attr, v)
            if (nl.from_, nl.to) != (l.from_, l.to) and not (nl.from_.split(".")[0] == l.from_.split(".")[0] and nl.to.split(".")[0] == l.to.split(".")[0]):
                l.from_, l.to = nl.from_, nl.to
            if geo != (l.nps, l.spec, tuple(l.valves), l.insulation_mm, l.from_, l.to):
                dirty.add(l.id)
            stats["updated_lines"] += 1
        return _descendants(prj, dirty)

    out = _run_edit(out_dir, mutate, {"ops": [{"op": "import_lists", "file": name}]}, outputs, author)
    return {**out, **stats, "warnings": rep["warnings"]}


def import_stress_results_dir(out_dir: str, name: str, data: bytes | None, outputs=None, author: str = "") -> dict:
    """Attach (or clear, data=None) results of an external stress analysis; supports get the external loads, line ratios become QC gates."""
    from .stress import external
    try:
        parsed = external.parse(name, data) if data is not None else {}
    except external.ExternalError as ex:
        raise EditError(str(ex))

    def mutate(prj):
        prj.stress_external = parsed
        return set()
    return _run_edit(out_dir, mutate, {"ops": [{"op": "import_stress_results", "file": name if data is not None else None}]}, outputs, author)


def set_drawing_standard_dir(out_dir: str, data: dict, outputs=None, author: str = "") -> dict:
    """Replace the drawing standard (title block, sheet, conventions). Geometry is untouched, drawings regenerate."""
    from .drawing.standard import DrawingStandard
    try:
        std = DrawingStandard(**data)
    except Exception as e:                      # pydantic validation error -> readable message
        raise EditError(f"invalid drawing standard: {str(e)[:300]}")

    def mutate(prj):
        prj.drawing = std
        return set()
    return _run_edit(out_dir, mutate, {"ops": [{"op": "drawing_standard", "name": std.name}]}, outputs, author)


def history(out_dir: str) -> list[dict]:
    hist = os.path.join(out_dir, "..", "history")
    out = []
    if os.path.isdir(hist):
        for d in sorted(os.listdir(hist)):
            p = os.path.join(hist, d, "edit.json")
            if os.path.exists(p):
                e = json.load(open(p))
                out.append({"version": int(d), "ops": e["ops"], "author": e.get("author", ""), "time": e.get("time")})
    return out


def undo_dir(out_dir: str, outputs=None) -> dict:
    """Restore the model as it was before the latest edit (routes retained, QC + outputs regenerated)."""
    hist = os.path.join(out_dir, "..", "history")
    snaps = sorted(os.listdir(hist)) if os.path.isdir(hist) else []
    if not snaps:
        raise EditError("nothing to undo")
    last = os.path.join(hist, snaps[-1])
    shutil.copy(os.path.join(last, "model.json"), os.path.join(out_dir, "model.json"))
    shutil.rmtree(last)
    prj, routes = load_state(out_dir)
    res = pipeline.run(prj, out_dir, outputs or OUTPUTS_DEFAULT, prj.standard, keep=routes)
    return {"status": res.status, "errors": res.qc.errors, "warnings": res.qc.warnings, "remaining_history": len(snaps) - 1}
