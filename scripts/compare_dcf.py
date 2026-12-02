"""Compare generated routes with the routes built in a Plant 3D project (Piping.dcf).

usage: python scripts/compare_dcf.py Piping.dcf [spec_dir] [--max-tees N]
For each piping network that joins exactly two equipment items, the generator is given the real equipment
positions and the two nozzles the real pipe attaches to, and its pipe length / elbow count are compared with the
built network.  Equipment sizes are not stored in the database: a box around the nozzles is used (reported).
"""
import math, sys, collections
from autoplant.io_plant3d_dcf import read_dcf
from autoplant.model import Project, Equipment, Nozzle, Line
from autoplant.pipeline import build_model


VERBOSE = "--verbose" in sys.argv


def dirn(d):
    a = max(range(3), key=lambda i: abs(d[i]))
    return ("+" if d[a] >= 0 else "-") + "xyz"[a]


def main(path, spec_dir=None, max_tees=0):
    r = read_dcf(path)
    E = {e["tag"]: e for e in r["equipment"] if e["position"]}
    specs = {}
    if spec_dir:
        from autoplant.spec import load_spec_path
        specs, _ = load_spec_path(spec_dir)
    rows = []
    for n in r["networks"]:
        if len(n["ends"]) != 2 or n["fittings"].get("Tee", 0) > max_tees or n["fittings"].get("Olet", 0) or not n["pipe_length_mm"]:
            continue
        a, b = n["ends"]
        pa = next((p for t, p in n["touch"] if t == a), None); pb = next((p for t, p in n["touch"] if t == b), None)
        if not pa or not pb:
            continue
        def nz(tag, p):
            return min(E[tag]["nozzles"], key=lambda z: math.dist(z["position"], p), default=None)
        na, nb = nz(a, pa), nz(b, pb)
        if not na or not nb or na is nb:
            continue
        # a box around each equipment's nozzles; z shifted so the lowest nozzle is above grade
        z0 = min(z["position"][2] for e in (E[a], E[b]) for z in e["nozzles"]) - 1500
        eqs = []
        for t, nn in ((a, na), (b, nb)):
            ns = E[t]["nozzles"]
            ns = E[t]["nozzles"]
            P = [q["position"] for q in ns]
            lo = [min(x[k] for x in P) - 300 for k in range(3)]
            hi = [max(x[k] for x in P) + 300 for k in range(3)]
            for k in range(3):
                hi[k] = max(hi[k], lo[k] + 900)
            q = nn
            c0 = [(lo[k] + hi[k]) / 2 for k in range(3)]
            d = dirn([q["position"][k] - c0[k] for k in range(3)])
            k = "xyz".index(d[1])
            if d[0] == "+":
                hi[k] = q["position"][k]
                lo[k] = min(lo[k], hi[k] - 900)
            else:
                lo[k] = q["position"][k]
                hi[k] = max(hi[k], lo[k] + 900)
            cx, cy = (lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2
            sx, sy, h = hi[0] - lo[0], hi[1] - lo[1], hi[2] - lo[2]
            zb = lo[2] - z0
            off = (q["position"][0] - cx, q["position"][1] - cy, q["position"][2] - z0 - zb)
            eqs.append(Equipment(id=t.replace("?", "Q"), kind="generic", shape="box", size=(sx, sy, h), elevation=zb, position=(cx, cy),
                                 nozzles=[Nozzle(id="N", direction=d, offset=off, nps=q["nps"])]))
        nps = collections.Counter(n["nps"]).most_common(1)[0][0] if n["nps"] else 4.0
        sp = (n["specs"] or ["A1"])[0]
        try:
            prj = Project(name="cmp", equipment=eqs, lines=[Line(id="L1", **{"from": eqs[0].id + ".N"}, to=eqs[1].id + ".N", nps=nps, spec=sp if sp in specs else "A1")])
            if specs:
                prj.specs = dict(specs)
            std, routes, qc = build_model(prj)
            rt = routes["L1"]
            if VERBOSE:
                print(a, b, rt.status, [(i.check, i.severity, i.message[:90]) for i in qc.items if i.severity == 'error'])
            if rt.status != "routed":
                rows.append((a, b, nps, n["pipe_length_mm"], n["fittings"].get("Elbow", 0), None, None, qc.errors)); continue
            pts = rt.points
            L = sum(math.dist(p, q) for p, q in zip(pts, pts[1:]))
            bends = sum(1 for i in range(1, len(pts) - 1) if abs(sum(abs((pts[i][k] - pts[i-1][k]) * (pts[i+1][k] - pts[i][k])) for k in range(3))) < 1e-6 or True) 
            rows.append((a, b, nps, n["pipe_length_mm"], n["fittings"].get("Elbow", 0), L, len(pts) - 2, qc.errors))
        except Exception as ex:
            rows.append((a, b, nps, n["pipe_length_mm"], n["fittings"].get("Elbow", 0), None, str(ex)[:60], -1))
    print(f"{'from':12}{'to':12}{'NPS':>5}{'real pipe m':>12}{'gen route m':>12}{'straight m':>11}{'real elb':>9}{'gen bends':>10}{'QC err':>7}")
    for a, b, nps, rl, re, gl, gb, qe in rows:
        sd = math.dist(E[a]["position"], E[b]["position"]) / 1e3
        print(f"{a:12}{b:12}{nps:5}{rl/1e3:12.1f}{(gl or 0)/1e3:12.1f}{sd:11.1f}{re:9}{str(gb):>10}{qe:7}")
    ok = [x for x in rows if x[5]]
    if ok:
        print(f"\n{len(ok)}/{len(rows)} routed; generated/real length ratio median {sorted(x[5]/x[3] for x in ok)[len(ok)//2]:.2f}")
    return rows


if __name__ == "__main__":
    a = [x for x in sys.argv[1:] if not x.startswith("--")]
    mt = int(sys.argv[sys.argv.index("--max-tees") + 1]) if "--max-tees" in sys.argv else 0
    if "--max-tees" in sys.argv:
        a.remove(str(mt))
    main(a[0], a[1] if len(a) > 1 else None, mt)
