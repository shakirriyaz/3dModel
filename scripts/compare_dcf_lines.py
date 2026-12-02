"""Per-line comparison: generated route vs the line built in a Plant 3D project.

usage: python scripts/compare_dcf_lines.py Piping.dcf [spec_dir] [--drawing 1-PE-001.dwg] [--verbose]
Takes every line number (the tag stored on the components) of a drawing that runs between two equipment items,
gives the generator the real equipment / nozzle positions, and compares pipe length and bends with the real line.
Equipment sizes are not in the database: a box on the nozzle's side is used (see compare_dcf.py).
"""
import math, sys
from autoplant.io_plant3d_dcf import read_dcf
from autoplant.model import Project, Equipment, Nozzle, Line
from autoplant.pipeline import build_model
from compare_dcf import dirn


def box(E, tag, nz):
    P = [q["position"] for q in E[tag]["nozzles"]]
    lo = [min(x[k] for x in P) - 300 for k in range(3)]
    hi = [max(x[k] for x in P) + 300 for k in range(3)]
    for k in range(3):
        hi[k] = max(hi[k], lo[k] + 900)
    c0 = [(lo[k] + hi[k]) / 2 for k in range(3)]
    d = dirn([nz["position"][k] - c0[k] for k in range(3)])
    k = "xyz".index(d[1])
    if d[0] == "+":
        hi[k] = nz["position"][k]; lo[k] = min(lo[k], hi[k] - 900)
    else:
        lo[k] = nz["position"][k]; hi[k] = max(hi[k], lo[k] + 900)
    return lo, hi, d


def main(path, spec_dir=None, drawing="1-PE-001.dwg", verbose=False):
    r = read_dcf(path)
    E = {e["tag"]: e for e in r["equipment"] if e["position"] and e["nozzles"]}
    specs = {}
    if spec_dir:
        from autoplant.spec import load_spec_path
        specs, _ = load_spec_path(spec_dir)
    out = []
    for ln in r["lines"]:
        if ln["drawing"] != drawing:
            continue
        ends = {}
        for t, p in ln["ends"]:
            ends.setdefault(t, p)
        if len(ends) != 2 or not ln["pipe_length_mm"] or any(t not in E for t in ends):
            continue
        (a, pa), (b, pb) = ends.items()
        na = min(E[a]["nozzles"], key=lambda z: math.dist(z["position"], pa)); nb = min(E[b]["nozzles"], key=lambda z: math.dist(z["position"], pb))
        z0 = min(z["position"][2] for t in (a, b) for z in E[t]["nozzles"]) - 1500
        eqs = []
        for t, nz in ((a, na), (b, nb)):
            lo, hi, d = box(E, t, nz)
            cx, cy = (lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2
            eqs.append(Equipment(id=t.replace("?", "Q"), kind="generic", shape="box", size=(hi[0] - lo[0], hi[1] - lo[1], hi[2] - lo[2]), elevation=lo[2] - z0, position=(cx, cy),
                                 nozzles=[Nozzle(id="N", direction=d, offset=(nz["position"][0] - cx, nz["position"][1] - cy, nz["position"][2] - lo[2]), nps=nz["nps"])]))
        sp = ln["spec"] if ln["spec"] in specs else "A1"
        row = {"tag": ln["tag"], "a": a, "b": b, "nps": ln["nps"], "real_m": ln["pipe_length_mm"] / 1e3, "real_elb": ln["fittings"].get("Elbow", 0), "real_valves": ln["fittings"].get("Valve", 0),
               "real_tees": ln["fittings"].get("Tee", 0), "straight_m": math.dist(pa, pb) / 1e3, "gen_m": None, "gen_bends": None, "qc": None, "clash": 0}
        try:
            prj = Project(name="cmp", equipment=eqs, lines=[Line(id="L1", **{"from": eqs[0].id + ".N"}, to=eqs[1].id + ".N", nps=ln["nps"] or 4.0, spec=sp)])
            if specs:
                prj.specs = dict(specs)
            std, routes, qc = build_model(prj)
            rt = routes["L1"]
            row["qc"] = qc.errors
            row["clash"] = sum(1 for i in qc.items if i.severity == "error" and i.check == "equipment_clash")
            if rt.status == "routed":
                pts = rt.points
                row["gen_m"] = sum(math.dist(p, q) for p, q in zip(pts, pts[1:])) / 1e3
                row["gen_bends"] = len(pts) - 2
            if verbose:
                print(ln["tag"], rt.status, [(i.check, i.message[:70]) for i in qc.items if i.severity == "error"])
        except Exception as ex:
            row["qc"] = f"ERR {str(ex)[:40]}"
        out.append(row)
    print(f"{'line':6}{'from':9}{'to':9}{'NPS':>5}{'real m':>8}{'gen m':>7}{'ratio':>6}{'straight':>9}{'real elb':>9}{'gen bnd':>8}{'valves':>7}{'tees':>5}{'QC err':>7}{'clash':>6}")
    for x in out:
        g = x["gen_m"]
        print(f"{x['tag']:6}{x['a']:9}{x['b']:9}{x['nps'] or 0:5}{x['real_m']:8.1f}{(g or 0):7.1f}{(g / x['real_m'] if g else 0):6.2f}{x['straight_m']:9.1f}{x['real_elb']:9}{str(x['gen_bends']):>8}{x['real_valves']:7}{x['real_tees']:5}{str(x['qc']):>7}{x['clash']:6}")
    ok = [x for x in out if x["gen_m"]]
    if ok:
        rs = sorted(x["gen_m"] / x["real_m"] for x in ok)
        print(f"\n{len(ok)}/{len(out)} routed; generated/real length: median {rs[len(rs)//2]:.2f}, range {rs[0]:.2f}-{rs[-1]:.2f}; "
              f"bends gen {sum(x['gen_bends'] for x in ok)} vs real elbows {sum(x['real_elb'] for x in ok)}; clean QC {sum(1 for x in ok if x['qc'] == 0)}/{len(ok)}")
    return out


if __name__ == "__main__":
    a = [x for x in sys.argv[1:] if not x.startswith("--")]
    dr = sys.argv[sys.argv.index("--drawing") + 1] if "--drawing" in sys.argv else "1-PE-001.dwg"
    if "--drawing" in sys.argv:
        a.remove(dr)
    main(a[0], a[1] if len(a) > 1 else None, dr, "--verbose" in sys.argv)
