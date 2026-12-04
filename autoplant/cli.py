from __future__ import annotations
import argparse, sys
from .io_neutral import load_project
from .pipeline import run, ALL_OUTPUTS
from .standards import PROFILES


def main(argv=None):
    ap = argparse.ArgumentParser("autoplant", description="Automated plant 3D design pipeline")
    ap.add_argument("input", help="project .json (neutral) or DEXPI Proteus .xml")
    ap.add_argument("-o", "--out", default="out", help="output directory")
    ap.add_argument("--standard", default=None, help=f"profile name {sorted(PROFILES)} or JSON path")
    ap.add_argument("--steel-code", default=None, choices=["EN1993", "AISC360"], help="governing steel design basis for the supporting steel (default: the profile's, EN1993)")
    ap.add_argument("--spec", default=None, help="piping spec: folder/.zip of CSVs, .xlsx or .json (see examples/spec_sample)")
    ap.add_argument("--drawing-standard", default=None, help="drawing standard: built-in name or a JSON file (see /api/drawing-standard/template)")
    ap.add_argument("--temp", type=float, default=None, help="design temperature (C) for all lines without their own (enables the thermal case)")
    ap.add_argument("--pressure", type=float, default=None, help="design pressure (barg) for all lines without their own")
    ap.add_argument("--no-autofix", action="store_true", help="do not let the stress loop adjust supports")
    ap.add_argument("--stress-results", default=None, help="CSV of external stress analysis results (see autoplant/stress/external.py)")
    ap.add_argument("--outputs", default=",".join(ALL_OUTPUTS), help="comma list: " + ",".join(ALL_OUTPUTS))
    a = ap.parse_args(argv)
    from .io_any import load_any, UnsupportedInput
    from .io_lists import ListImportError
    try:
        prj, imp = load_any(a.input, open(a.input, "rb").read())
    except (UnsupportedInput, ListImportError, ValueError) as e:
        print(f"cannot read {a.input}: {e}")
        return 2
    for w in imp.get("warnings", []):
        print(f"  import: {w}")
    if a.spec:
        from . import spec as specmod
        specs, rep = specmod.load_spec_path(a.spec)
        for i in rep.issues:
            print(f"  spec {i.severity}: {i.table}{'' if i.row is None else ' row ' + str(i.row)}: {i.message}")
        if not rep.ok:
            print("spec import failed - nothing run")
            return 2
        prj.specs = specs
        prj.spec_source = {"name": a.spec, "classes": rep.classes}
    if a.drawing_standard:
        from .drawing.standard import get_standard
        prj.drawing = get_standard(a.drawing_standard)
    for l in prj.lines:
        if a.temp is not None and l.design_temp_c is None:
            l.design_temp_c = a.temp
        if a.pressure is not None and l.design_pressure_bar is None:
            l.design_pressure_bar = a.pressure
    if a.steel_code:
        prj.steel_code = a.steel_code
    if a.no_autofix:
        prj.stress_autofix = False
    if a.stress_results:
        from .stress import external
        prj.stress_external = external.parse(a.stress_results, open(a.stress_results, "rb").read())
    res = run(prj, a.out, a.outputs.split(","), a.standard)
    from .io_any import save_report
    save_report(a.out, imp)
    print(f"QC {res.status}: {res.qc.errors} errors, {res.qc.warnings} warnings  ({res.seconds:.1f}s)")
    nr = sum(1 for r in res.routes.values() if r.note == "rack")
    print(f"pipe rack: {'active' if res.project.rack.active else 'not used'}, {nr} lines routed via rack")
    for n in res.project.notes:
        print("  note:", n)
    for i in res.qc.items[:30]:
        print(f"  [{i.severity}] {i.check} {i.subject}: {i.message}")
    for k, why in res.skipped.items():
        print(f"  skipped {k}: {why}")
    print("files:", ", ".join(res.files))
    return 0 if res.qc.passed else 2


if __name__ == "__main__":
    sys.exit(main())
