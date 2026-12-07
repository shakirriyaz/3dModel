"""End-to-end pipeline: project -> layout -> routing -> QC -> exports."""
from __future__ import annotations
import json, os, time
from dataclasses import dataclass, field
from .model import Project, Route, QCReport
from .standards import get_profile
from . import layout, routing, qc, bom, rack, clash, supports

ALL_OUTPUTS = ["ifc", "dxf", "iso_pdf", "iso_svg", "iso_dxf", "ga_pdf", "ga_dxf", "pcf", "stress", "design", "steel", "services", "bom_csv", "qc_report", "clash_report", "viewer", "step"]


@dataclass
class RunResult:
    project: Project
    routes: dict
    qc: QCReport
    files: list = field(default_factory=list)
    skipped: dict = field(default_factory=dict)   # output -> reason it was not produced
    seconds: float = 0.0

    @property
    def status(self):
        return "PASSED" if self.qc.passed else "FAILED"


def build_model(prj: Project, standard: str | None = None, keep: dict | None = None):
    """keep = previously computed routes to retain (incremental re-route after an edit)."""
    prj.standard = standard or prj.standard
    std = get_profile(prj.standard)
    if prj.steel_code:
        from .design import codes as _codes
        if prj.steel_code not in _codes.CODES:
            raise ValueError(f"steel_code {prj.steel_code!r} not supported; choose one of {_codes.CODES}")
        std = std.model_copy(update={"steel_code": prj.steel_code})
    snap = prj.model_copy(deep=True) if keep is None else None
    layout.apply_templates(prj)
    layout.place_equipment(prj, std)
    layout.auto_nozzles(prj, std)
    rack.finalize(prj, std)
    router = routing.Router(prj, std)
    routes = router.route_all(keep=keep)
    if snap is not None and any(r.status != "routed" for r in routes.values()) and (std.exchanger_pull_clear or std.pump_suction_straight_d > 0):
        # the layout rules for tube-bundle pull-out and the pump suction straight run left a line unroutable: lay the plant out again without them
        for k in type(prj).model_fields:
            setattr(prj, k, getattr(snap, k))
        std = std.model_copy(update={"exchanger_pull_clear": False, "pump_suction_straight_d": 0.0})
        prj.notes = list(prj.notes) + ["layout re-run without the exchanger tube-pull clearance and the pump suction straight run: the plant was too congested to route with them"]
        layout.apply_templates(prj)
        layout.place_equipment(prj, std)
        layout.auto_nozzles(prj, std)
        rack.finalize(prj, std)
        router = routing.Router(prj, std)
        routes = router.route_all(keep=keep)
    prj.supports = supports.generate(prj, routes, std)
    prj._stress = None
    if std.stress_enabled and prj.supports:
        from .stress import analysis as st_analysis, loop as st_loop, external as st_external
        sres = st_analysis.analyze(prj, routes, std)
        log = []
        if prj.stress_autofix:
            sres, log = st_loop.improve(prj, routes, std, sres)
        from .stress import springs as st_springs, dynamic as st_dyn
        n0 = len(log)
        sres = st_springs.auto_springs(prj, routes, std, sres, log)
        if prj.stress_autoloops and any(ls.r_exp > 1.0 for ls in sres.lines.values()):
            from .stress import flex as st_flex
            sres, log2 = st_flex.add_loops(prj, routes, std, sres, log)
            log = log + log2
            sres = st_springs.auto_springs(prj, routes, std, sres, log)
        if prj.joints_auto and any(ls.r_exp > 1.0 for ls in sres.lines.values()):
            from .stress import flex as st_flex2
            sres, log3 = st_flex2.add_joints(prj, routes, std, sres, log)
            log = log + log3
        sres = st_dyn.auto_snubbers(prj, routes, std, sres, log)
        unmatched = st_external.apply_loads(prj)
        if unmatched:
            prj.notes = [n for n in prj.notes if not n.startswith("external stress results")]
            prj.notes.append(f"external stress results: {len(unmatched)} support tag(s) match nothing in this model ({', '.join(unmatched[:4])}...)")
        prj._stress = (sres, log)
    from . import pipework
    prj._stems = pipework.finalize(prj, routes, std)
    from . import structure
    from .design import steel as steel_design
    from . import support_steel
    prj.platforms = []
    support_steel.generate(prj, routes, std)                      # primary pipe-support steel first; platforms are then placed clear of it
    structure.generate(prj, routes, std, prj._stems)
    prj._steel = steel_design.design(prj, routes, std)
    from . import steel_detail
    steel_detail.generate(prj, routes, std)
    from . import services
    services.generate(prj, routes, std)
    report = qc.run_qc(prj, routes, std)
    return std, routes, report


def run(prj: Project, outdir: str, outputs=None, standard: str | None = None, keep: dict | None = None) -> RunResult:
    from .export import ifc as x_ifc, dxf as x_dxf, iso as x_iso, scene as x_scene
    t0 = time.time()
    outputs = list(outputs or ALL_OUTPUTS)
    os.makedirs(outdir, exist_ok=True)
    std, routes, report = build_model(prj, standard, keep)
    rows = bom.build_bom(prj, routes)
    stamp = "QC PASSED" if report.passed else "DRAFT - QC FAILED"
    if not std.validated:
        stamp += " (UNVALIDATED DESIGN RULES)"
    res = RunResult(prj, routes, report)

    def out(name):
        p = os.path.join(outdir, name)
        res.files.append(name)
        return p

    x_scene.write_scene_json(prj, routes, out("scene.json"), stamp, report, rows)
    with open(out("model.json"), "w") as f:
        json.dump({"project": prj.model_dump(by_alias=True),
                   "routes": {k: v.model_dump() for k, v in routes.items()}}, f, indent=1)
    if "ifc" in outputs:
        x_ifc.write_ifc(prj, routes, out("plant.ifc"))
    if "dxf" in outputs:
        x_dxf.write_dxf(prj, routes, out("plant.dxf"), stamp)
    if "iso_svg" in outputs:
        os.makedirs(os.path.join(outdir, "iso"), exist_ok=True)
        for name in x_iso.write_svgs(prj, routes, os.path.join(outdir, "iso"), stamp):
            res.files.append("iso/" + name)
    if "stress" in outputs and prj._stress is not None:
        from .stress import report as st_report
        import json as _json
        with open(out("stress.json"), "w") as f:
            _json.dump(st_report.data(prj, *prj._stress), f)
        with open(out("stress_report.csv"), "w") as f:
            f.write(st_report.csv_text(st_report.rows(prj, prj._stress[0])))
        with open(out("stress_report.md"), "w") as f:
            f.write(st_report.markdown(prj, *prj._stress))
    if "design" in outputs:
        from .design import check as d_check
        from .stress import report as st_report
        with open(out("design_report.csv"), "w") as f:
            f.write(st_report.csv_text(d_check.rows(prj, routes, std)))
    if "steel" in outputs:
        from .stress import report as st_report
        with open(out("steel_schedule.csv"), "w") as f:
            f.write(st_report.csv_text([{k: v for k, v in r.items() if not (k.endswith("_n") or k == "e_mm")} for r in (prj._steel or [])]))
        with open(out("connection_schedule.csv"), "w") as f:
            f.write(st_report.csv_text((prj.steel_detail or {}).get("connections", [])))
        with open(out("bracing_schedule.csv"), "w") as f:
            f.write(st_report.csv_text([{k: v for k, v in b.items() if k not in ("a", "b")} for b in (prj.steel_detail or {}).get("braces", [])]))
        with open(out("base_plate_schedule.csv"), "w") as f:
            f.write(st_report.csv_text([{k: (round(v, 1) if isinstance(v, float) else v) for k, v in b.items()} for b in (prj.steel_detail or {}).get("base_plates", [])]))
        with open(out("platform_schedule.csv"), "w") as f:
            f.write(st_report.csv_text([{"platform": p["id"], "el_mm": p["el_mm"], "area_m2": p["area_m2"], "rail_m": p["rail_m"], "access": p["access"]["type"], "access_side": p["access"]["side"],
                                         "over_rack": p["over_rack"], "columns": len(p["columns"]), "weight_kg": p["weight_kg"],
                                         "serves": "; ".join(f"{s['line']} {s['valve']} (hw EL {s['hw_el']})" for s in p["serves"])} for p in prj.platforms]))
        if prj.level_basis:
            with open(out("level_basis.csv"), "w") as f:
                f.write(st_report.csv_text(prj.level_basis))
        if prj.level_decks:
            from . import levels as _lvl
            with open(out("level_schedule.csv"), "w") as f:
                f.write(st_report.csv_text([{"deck": d["id"], "level": d["level"], "el_mm": d["el_mm"], "area_m2": d["area_m2"], "columns": len(d["columns"]), "weight_kg": d["weight_kg"],
                                             "equipment": "; ".join(e.id for e in prj.equipment if e.level and _lvl.elevation_of(prj, e) == d["el_mm"])} for d in prj.level_decks]))
            with open(out("deck_openings.csv"), "w") as f:
                f.write(st_report.csv_text(_lvl.openings(prj, routes)))
    if "services" in outputs and prj.services:
        from .services import schedules as svc_sched
        for name, rows_ in svc_sched.tables(prj).items():
            from .stress import report as st_report
            with open(out(name + ".csv"), "w") as f:
                f.write(st_report.csv_text(rows_))
        for name, text in (prj.services.get("documents") or {}).items():
            with open(out(name), "w") as f:
                f.write(text)
    if "pcf" in outputs:
        from .export import pcf as x_pcf
        os.makedirs(os.path.join(outdir, "pcf"), exist_ok=True)
        for name in x_pcf.write_pcfs(prj, routes, os.path.join(outdir, "pcf")):
            res.files.append("pcf/" + name)
    if "ga_pdf" in outputs:
        x_iso.write_ga_pdf(prj, routes, out("general_arrangement.pdf"), stamp)
    if "ga_dxf" in outputs:
        x_iso.write_ga_dxf(prj, routes, out("general_arrangement.dxf"), stamp)
    if "iso_dxf" in outputs:
        os.makedirs(os.path.join(outdir, "iso_dxf"), exist_ok=True)
        for name in x_iso.write_dxfs(prj, routes, os.path.join(outdir, "iso_dxf"), stamp):
            res.files.append("iso_dxf/" + name)
    if "iso_pdf" in outputs:
        x_iso.write_pdf(prj, routes, rows, out("isometrics.pdf"), stamp)
    if "bom_csv" in outputs:
        with open(out("bom.csv"), "w") as f:
            f.write(bom.bom_csv(rows))
        with open(out("mto.csv"), "w") as f:
            f.write(bom.mto_csv(bom.build_mto(prj, routes)))
        with open(out("supports.csv"), "w") as f:
            f.write(bom.support_csv(bom.support_rows(prj)))
    if "qc_report" in outputs:
        with open(out("qc_report.json"), "w") as f:
            f.write(report.model_dump_json(indent=1))
        with open(out("qc_report.md"), "w") as f:
            f.write(_qc_md(prj, report, stamp))
    if "clash_report" in outputs:
        rs = clash.rows(report)
        with open(out("clash_report.csv"), "w") as f:
            f.write(clash.to_csv(rs))
        with open(out("clash_report.html"), "w") as f:
            f.write(clash.to_html(rs, prj.name, stamp))
    if "step" in outputs:
        from .export import step as x_step
        try:
            x_step.write_step(os.path.join(outdir, "scene.json"), out("plant.step"))
        except x_step.StepUnavailable as e:
            res.files.remove("plant.step")
            res.skipped["step"] = str(e)
    if "viewer" in outputs:
        x_scene.write_viewer(prj, routes, out("viewer.html"), stamp)
    res.seconds = time.time() - t0
    return res


def _qc_md(prj, r: QCReport, stamp):
    lines = [f"# QC report - {prj.name}", "", f"**Status: {stamp}**", "",
             f"Standard profile: `{r.standard}` (validated: {r.standard_validated})", "",
             f"Errors: {r.errors}  Warnings: {r.warnings}", "", "Checks run: " + ", ".join(r.checks_run), ""]
    if r.items:
        lines += ["| Severity | Check | Subject | Message |", "|---|---|---|---|"]
        lines += [f"| {i.severity} | {i.check} | {i.subject} | {i.message} |" for i in r.items]
    else:
        lines.append("No findings.")
    return "\n".join(lines) + "\n"
