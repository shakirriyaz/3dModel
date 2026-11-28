"""Build the beam model of each piping network from the routed lines + their supports, run the load cases and evaluate stresses.

Load cases: SUS = weight (pipe + operating content + insulation + valve weights); OPE = SUS + thermal growth; EXP = OPE - SUS
(algebraic, as stress tools do). Supports: rest = vertical one-way; guide = rest + lateral; anchor = fully fixed; riser guide = lateral on a
vertical run; equipment nozzles are rigid anchors (equipment growth ignored). Elbows: flexibility factor + SIF (B31.3 App. D); valves are stiff."""
from __future__ import annotations
import math
from dataclasses import dataclass, field
import numpy as np
from ..model import Project, Route
from ..standards import Profile
from .. import supports as sup
from ..drawing.spools import _cum, point_at
from . import solver as S, code, materials

G_ACC = 9.81
VALVE_STIFF = 5.0


@dataclass
class NodeResult:
    p: tuple
    sl: float = 0.0
    se: float = 0.0
    sh: float = 0.0
    sa: float = 0.0
    r_sus: float = 0.0
    r_exp: float = 0.0
    disp: tuple = (0.0, 0.0, 0.0)
    kind: str = "straight"


@dataclass
class LineStress:
    line: str
    ok: bool = True
    note: str = ""
    sh: float = 0.0
    sc: float = 0.0
    temp_c: float | None = None
    pressure_bar: float = 0.0
    r_sus: float = 0.0
    r_exp: float = 0.0
    sag_mm: float = 0.0
    worst_sus: tuple | None = None
    worst_exp: tuple | None = None
    max_growth_mm: float = 0.0
    nodes: list = field(default_factory=list)
    material_source: str = ""


@dataclass
class StressResult:
    lines: dict = field(default_factory=dict)         # line id -> LineStress
    supports: dict = field(default_factory=dict)      # support tag -> dict
    nozzles: list = field(default_factory=list)
    failed_networks: list = field(default_factory=list)


def networks(prj: Project) -> list[list]:
    by = {l.id: l for l in prj.lines}
    roots = [l for l in prj.lines if not l.branch_of]
    out = []
    for r in roots:
        net, todo = [r], [r.id]
        while todo:
            x = todo.pop()
            for l in prj.lines:
                if l.branch_of == x:
                    net.append(l)
                    todo.append(l.id)
        out.append(net)
    return out


def _temp(ln, std):
    return ln.design_temp_c if ln.design_temp_c is not None else std.default_design_temp_c


def analyze_network(prj: Project, routes: dict, std: Profile, net: list, result: StressResult):
    by = {l.id: l for l in prj.lines}
    runs = {l.id: sup.Run(prj, l, routes[l.id], std) for l in net if routes.get(l.id) is not None and routes[l.id].status == "routed"}
    if not runs:
        return
    sups_by = {}
    for s in prj.supports:
        if s.line in runs:
            sups_by.setdefault(s.line, []).append(s)
    nodes: list = []
    key_to_idx: dict = {}

    def node(lid, s, pos=None):
        k = (lid, round(s, 1))
        if k not in key_to_idx:
            r_ = runs[lid]
            key_to_idx[k] = len(nodes)
            nodes.append(tuple(pos) if pos is not None else tuple(point_at(r_.pts, r_.cum, s)))
        return key_to_idx[k]

    feats: dict = {}
    taps: dict = {}
    for lid, r_ in runs.items():
        ln = by[lid]
        F = {0.0, round(r_.L, 1)}
        tk = r_.tk
        for i in range(1, len(r_.pts) - 1):
            F |= {round(r_.cum[i] - tk, 1), round(r_.cum[i], 1), round(r_.cum[i] + tk, 1)}
        for z0, z1, kind, _ in r_.zones:
            if kind == "valve":
                F |= {round(z0, 1), round(z1, 1), round((z0 + z1) / 2, 1)}
        for s_ in sups_by.get(lid, []):
            F.add(round(s_.s, 1))
        for other in net:
            if other.branch_of == lid and other.id in runs:
                st = r_._s_of(routes[other.id].points[-1])
                taps[(other.id)] = st
                F.add(round(st, 1))
        feats[lid] = F
    # midspan nodes in long gaps (capture sag and mid-span moments)
    for lid, F in feats.items():
        sorted_f = sorted(F)
        for a, b in zip(sorted_f, sorted_f[1:]):
            if b - a > 1500:
                n_ = math.ceil((b - a) / 1500)
                for j in range(1, n_):
                    F.add(round(a + (b - a) * j / n_, 1))
    # nodes (merge each branch end with the header node at the tap)
    for lid, F in feats.items():
        for s in sorted(F):
            if by[lid].branch_of and abs(s - runs[lid].L) < 0.2 and lid in taps:
                hdr = by[lid].branch_of
                st = taps[lid]
                key_to_idx[(lid, round(s, 1))] = node(hdr, st)
                continue
            node(lid, s)
    # elements
    elems, elem_meta = [], []
    for lid, F in feats.items():
        ln, r_ = by[lid], runs[lid]
        dm = prj.dims(ln)
        d, t = dm.od, dm.wall
        di = d - 2 * t
        A = math.pi / 4 * (d * d - di * di)
        I = math.pi / 64 * (d ** 4 - di ** 4)
        tbl, msrc = materials.table_for(prj.spec_view(ln.spec).spec.material if prj.spec_view(ln.spec).spec else "", prj.spec_view(ln.spec).spec.material_data if prj.spec_view(ln.spec).spec else None)
        T = _temp(ln, std)
        prop = materials.properties(tbl, T if T is not None else prj.install_temp_c)
        eps = prop["alpha"] * (T - prj.install_temp_c) if T is not None else 0.0
        w = sup.weights(prj, ln, std)
        wdown = (w["pipe"] + w["op"] + w["ins"]) * G_ACC / 1000.0
        ls = result.lines.setdefault(lid, LineStress(lid))
        ls.sh, ls.sc, ls.temp_c, ls.material_source = prop["Sh"], prop["Sc"], T, msrc
        ls.pressure_bar = ln.design_pressure_bar if ln.design_pressure_bar is not None else std.default_design_pressure_bar
        sorted_f = sorted(F)
        for a, b in zip(sorted_f, sorted_f[1:]):
            if b - a < 1.0:
                continue
            na, nb = key_to_idx[(lid, a)], key_to_idx[(lid, b)]
            if na == nb:
                continue
            mid = (a + b) / 2
            kfl, stiff, kind = 1.0, 1.0, "straight"
            for i in range(1, len(r_.pts) - 1):
                if r_.cum[i] - r_.tk - 0.5 <= mid <= r_.cum[i] + r_.tk + 0.5:
                    f = code.elbow_factors(t, r_.tk, (d - t) / 2)
                    kfl, kind = f["k"], "elbow"
            for z0, z1, zk, _ in r_.zones:
                if zk == "valve" and z0 - 0.5 <= mid <= z1 + 0.5:
                    stiff, kind = VALVE_STIFF, "valve"
            elems.append(S.Elem(na, nb, prop["E_cold"], A * stiff, I * stiff, 0.3, kfl, wdown, eps))
            elem_meta.append({"line": lid, "s0": a, "s1": b, "kind": kind, "d": d, "t": t, "A": A, "I": I, "Z": I / (d / 2)})
    # node classification for SIF: elbow corners / tangents and tees
    node_kind: dict = {}
    for lid, r_ in runs.items():
        dm = prj.dims(by[lid])
        d, t = dm.od, dm.wall
        for i in range(1, len(r_.pts) - 1):
            din = np.array(r_.pts[i]) - np.array(r_.pts[i - 1])
            dout = np.array(r_.pts[i + 1]) - np.array(r_.pts[i])
            n_ = np.cross(din, dout)
            if np.linalg.norm(n_) < 1e-9:
                continue
            n_ /= np.linalg.norm(n_)
            f = code.elbow_factors(t, r_.tk, (d - t) / 2)
            for s_ in (r_.cum[i] - r_.tk, r_.cum[i], r_.cum[i] + r_.tk):
                k = key_to_idx.get((lid, round(s_, 1)))
                if k is not None:
                    node_kind[k] = ("elbow", n_, f["ii"], f["io"])
    for bid, st in taps.items():
        hdr = by[bid].branch_of
        hr, br = runs[hdr], runs[bid]
        hd = np.array(hr.pts[hr.leg_of(st) + 1]) - np.array(hr.pts[hr.leg_of(st)])
        bd = np.array(br.pts[-1]) - np.array(br.pts[-2])
        n_ = np.cross(hd, bd)
        if np.linalg.norm(n_) > 1e-9:
            n_ /= np.linalg.norm(n_)
            dm = prj.dims(by[hdr])
            f = code.tee_factors(dm.wall, (dm.od - dm.wall) / 2)
            node_kind[key_to_idx[(hdr, round(st, 1))]] = ("tee", n_, f["ii"], f["io"])
    # restraints
    restr, rmeta = [], []
    for lid, r_ in runs.items():
        ln = by[lid]
        ends = [(0.0, "start", ln.from_)]
        if ln.is_stub:
            ends.append((r_.L, "end", "BOUNDARY"))
        elif not ln.branch_of:
            ends.append((r_.L, "end", ln.to))
        for s_, which, ref in ends:
            restr.append(S.Restraint(key_to_idx[(lid, round(s_, 1))]))
            rmeta.append({"type": "nozzle", "line": lid, "end": which, "ref": ref})
        for sp_ in sups_by.get(lid, []):
            idx = key_to_idx[(lid, round(sp_.s, 1))]
            i = r_.leg_of(sp_.s)
            dvec = np.array(r_.pts[i + 1]) - np.array(r_.pts[i])
            vertical = abs(dvec[2]) > max(abs(dvec[0]), abs(dvec[1]))
            lat = [False, False, False]
            if not vertical:
                lat[1 if abs(dvec[0]) >= abs(dvec[1]) else 0] = True            # lateral = horizontal axis perpendicular to the pipe
            if sp_.kind == "anchor":
                restr.append(S.Restraint(idx, (True,) * 6, False, sp_.id))
            elif sp_.kind == "hanger":
                restr.append(S.Restraint(idx, (False, False, True, False, False, False), False, sp_.id))
            elif vertical or sp_.kind == "riser_guide" and vertical:
                restr.append(S.Restraint(idx, (True, True, False, False, False, False), False, sp_.id))
            elif sp_.kind == "guide" or sp_.kind == "riser_guide":
                restr.append(S.Restraint(idx, (lat[0], lat[1], True, False, False, False), True, sp_.id))
            else:
                restr.append(S.Restraint(idx, (False, False, True, False, False, False), True, sp_.id))
            rmeta.append({"type": "support", "line": lid, "tag": sp_.id, "kind": sp_.kind})
    # loads: valve weights as nodal forces at the valve centre
    loads: dict = {}
    for lid, r_ in runs.items():
        for (vt, p), (z0, z1) in zip(routes[lid].valve_positions, [(z[0], z[1]) for z in r_.zones if z[2] == "valve"]):
            idx = key_to_idx.get((lid, round((z0 + z1) / 2, 1)))
            if idx is not None:
                loads.setdefault(idx, np.zeros(6))[2] -= sup.valve_weight(prj, by[lid], vt) * G_ACC
    fr = S.Frame(nodes, elems, restr, loads)
    sus = S.solve(fr, weight=True, thermal=False)
    ope = S.solve(fr, weight=True, thermal=True)
    exp_forces = [fo - fs for fo, fs in zip(ope.end_forces, sus.end_forces)]
    # ---- stresses at every element end
    per_node: dict = {}
    for ei, (el, meta) in enumerate(zip(elems, elem_meta)):
        ln = by[meta["line"]]
        lsr = result.lines[meta["line"]]
        P_mpa = lsr.pressure_bar * 0.1
        R = sus.axes[ei]
        for end, nidx in ((0, el.n1), (1, el.n2)):
            sl_f, ex_f = sus.end_forces[ei][6 * end:6 * end + 6], exp_forces[ei][6 * end:6 * end + 6]
            kind, nrm, ii, io = node_kind.get(nidx, ("straight", None, 1.0, 1.0))

            def split(f):
                Mb = np.array([0.0, f[4], f[5]])
                if nrm is None:
                    return 0.0, float(np.linalg.norm(Mb))
                Mg = R.T @ Mb
                mi = abs(float(Mg @ nrm))
                return mi, math.sqrt(max(float(Mg @ Mg) - mi * mi, 0.0))
            mi_s, mo_s = split(sl_f)
            mi_e, mo_e = split(ex_f)
            SL = code.sustained(sl_f[0], meta["A"], mi_s, mo_s, ii, io, meta["Z"], P_mpa, meta["d"], meta["t"])
            SE = code.expansion(mi_e, mo_e, ex_f[3], ii, io, meta["Z"], (abs(ex_f[0]) / meta["A"]) if std.expansion_include_axial else 0.0)
            rec = per_node.setdefault(nidx, {"line": meta["line"], "SL": 0.0, "SE": 0.0, "kind": kind, "sl_line": meta["line"]})
            if SL > rec["SL"]:
                rec["SL"] = SL
            if SE > rec["SE"]:
                rec["SE"] = SE
            if kind != "straight":
                rec["kind"] = kind
    for nidx, rec in per_node.items():
        pass
    # ---- summarise per line
    for lid, r_ in runs.items():
        ls = result.lines[lid]
        f = (std.cycle_factor if hasattr(std, "cycle_factor") else 1.0)
        seen = {}
        for (l2, s), idx in key_to_idx.items():
            if l2 != lid or idx not in per_node:
                continue
            rec = per_node[idx]
            SL, SE = rec["SL"], rec["SE"]
            SA = max(code.allowable_expansion(ls.sc, ls.sh, SL, f), 1.0)
            nr = NodeResult(tuple(round(v, 1) for v in nodes[idx]), SL, SE, ls.sh, SA, SL / ls.sh if ls.sh else 0.0, SE / SA,
                            tuple(round(v, 2) for v in ope.u[idx][:3]), rec["kind"])
            seen[(round(s, 1))] = nr
            if nr.r_sus > ls.r_sus:
                ls.r_sus, ls.worst_sus = nr.r_sus, (s, nr.p)
            if nr.r_exp > ls.r_exp:
                ls.r_exp, ls.worst_exp = nr.r_exp, (s, nr.p)
            ls.max_growth_mm = max(ls.max_growth_mm, float(np.linalg.norm(ope.u[idx][:3])))
        ls.nodes = [seen[k] for k in sorted(seen)]
        # sag between supports in the sustained case
        held = sorted([0.0, r_.L] + [s_.s for s_ in sups_by.get(lid, []) if s_.kind != "riser_guide"])
        for (l2, s), idx in key_to_idx.items():
            if l2 == lid and not r_.vertical(s) and 0 < s < r_.L:
                ls.sag_mm = max(ls.sag_mm, -float(sus.u[idx][2]))
    # ---- reactions: nozzle loads and support loads
    for ri, meta in enumerate(rmeta):
        rs, ro = sus.reactions[ri], ope.reactions[ri]
        if meta["type"] == "nozzle":
            result.nozzles.append({"line": meta["line"], "end": meta["end"], "ref": meta["ref"],
                                   "F_sus_n": float(np.linalg.norm(rs[:3])), "Fz_sus_n": float(rs[2]), "Fx_ope_n": float(ro[0]), "F_ope_n": float(np.linalg.norm(ro[:3])),
                                   "M_sus_nm": float(np.linalg.norm(rs[3:])) / 1000.0, "M_ope_nm": float(np.linalg.norm(ro[3:])) / 1000.0,
                                   "F_ope_xyz": [round(float(v), 1) for v in ro[:3]], "M_ope_xyz_nm": [round(float(v) / 1000.0, 1) for v in ro[3:]]})
        else:
            result.supports[meta["tag"]] = {"line": meta["line"], "kind": meta["kind"], "fz_sus": float(rs[2]), "fz_ope": float(ro[2]),
                                           "lateral_ope": float(math.hypot(ro[0], ro[1])), "axial_ope": float(abs(ro[0]) + abs(ro[1])),
                                           "lift_off": bool(not ope.active[ri] and ope.reactions[ri].sum() == 0 and sus.active[ri]),
                                           "moment_ope_nm": float(np.linalg.norm(ro[3:])) / 1000.0}


def analyze(prj: Project, routes: dict, std: Profile) -> StressResult:
    res = StressResult()
    if not std.stress_enabled:
        return res
    for net in networks(prj):
        try:
            analyze_network(prj, routes, std, net, res)
        except ValueError as e:
            res.failed_networks.append({"lines": [l.id for l in net], "error": str(e)})
            for l in net:
                ls = res.lines.setdefault(l.id, LineStress(l.id))
                ls.ok, ls.note = False, str(e)
    for lid, ls in res.lines.items():
        ls.ok = ls.ok and ls.r_sus <= 1.0 and ls.r_exp <= 1.0 and ls.sag_mm <= std.sag_limit_mm + 1e-6
    return res
