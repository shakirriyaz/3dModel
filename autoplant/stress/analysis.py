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
from . import solver as S, code, materials, springs as spr, modal as modal_mod, transient as trans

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
    r_hydro: float = 0.0                     # hydrotest stress / (hydro_stress_factor x Sc); 0 when not evaluated
    worst_hydro: tuple | None = None
    r_occ: float = 0.0                       # (sustained + occasional) stress / (k Sh); 0 when no occasional case is evaluated
    worst_occ: tuple | None = None
    nodes: list = field(default_factory=list)
    material_source: str = ""


@dataclass
class StressResult:
    lines: dict = field(default_factory=dict)         # line id -> LineStress
    supports: dict = field(default_factory=dict)      # support tag -> dict
    nozzles: list = field(default_factory=list)
    failed_networks: list = field(default_factory=list)
    occ_enabled: bool = False
    hydro_enabled: bool = False
    modal: list = field(default_factory=list)
    transients: list = field(default_factory=list)
    joints: list = field(default_factory=list)
    occ_notes: list = field(default_factory=list)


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


def _nozzle_dir(prj, ref: str):
    from ..model import split_ref
    try:
        eid, nid = split_ref(ref)
        eq = prj.eq(eid)
        nz = next((n for n in eq.nozzles if n.id == nid), None)
    except (KeyError, ValueError):
        return None
    if nz is None or nz.direction is None:
        return None
    v = np.zeros(3)
    v["xyz".index(nz.direction[1])] = 1.0 if nz.direction[0] == "+" else -1.0
    return v


def _axial_split(prj, ref, ro) -> dict:
    """Force along the nozzle axis and bending moment (without the axial torque) of the operating reaction - for the flange-leakage check."""
    d = _nozzle_dir(prj, ref)
    if d is None:
        return {"F_axial_n": float(np.linalg.norm(ro[:3])), "M_bend_nm": float(np.linalg.norm(ro[3:])) / 1000.0}
    Fa = abs(float(ro[:3] @ d))
    M = np.asarray(ro[3:])
    Mb = math.sqrt(max(float(M @ M) - float(M @ d) ** 2, 0.0))
    return {"F_axial_n": Fa, "M_bend_nm": Mb / 1000.0}


def analyze_network(prj: Project, routes: dict, std: Profile, net: list, result: StressResult):
    rule = code.rule_for(prj)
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
        for j in ln.expansion_joints:
            half = float(j.get("length_mm", 400.0)) / 2
            for sj in (float(j["s"]) - half, float(j["s"]) + half):
                if 0 < sj < r_.L:
                    F.add(round(sj, 1))
        for ev in (prj.transients or []):
            if ev.get("line") == lid and ev.get("s") is not None and 0 < float(ev["s"]) < r_.L:
                F.add(round(float(ev["s"]), 1))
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
    line_E: dict = {}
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
        line_E[lid] = prop["E_cold"]
        ls.sh, ls.sc, ls.temp_c, ls.material_source = rule.sus_limit(prop["Sh"]), prop["Sc"], T, msrc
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
            A_el, I_el = A * stiff, I * stiff
            for j in ln.expansion_joints:
                half = float(j.get("length_mm", 400.0)) / 2
                if float(j["s"]) - half - 0.5 <= mid <= float(j["s"]) + half + 0.5:
                    Lj = 2 * half
                    ra = float(j.get("rate_n_mm") or 150.0 * ln.nps)
                    rl = float(j.get("lateral_rate_n_mm") or 3.0 * ra)
                    A_el, I_el, kind = ra * Lj / prop["E_cold"], rl * Lj ** 3 / (12.0 * prop["E_cold"]), "bellows"
            elems.append(S.Elem(na, nb, prop["E_cold"], A_el, I_el, 0.3, kfl, wdown, eps))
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
    spring_at: list = []                    # (restraint index, Support, node) of spring / constant supports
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
            if sp_.kind == "snubber":
                continue                                    # free in the static cases; added to the occasional cases below
            if sp_.kind in ("spring", "constant"):
                restr.append(S.Restraint(idx, (False,) * 6, False, sp_.id, spring=True))
                spring_at.append((len(restr) - 1, sp_, idx))
            elif sp_.kind == "anchor":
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
    jextra: dict = {}
    joints: list = []
    for lid, r_ in runs.items():
        ln = by[lid]
        for j in ln.expansion_joints:
            half = float(j.get("length_mm", 400.0)) / 2
            ka, kb = (lid, round(float(j["s"]) - half, 1)), (lid, round(float(j["s"]) + half, 1))
            if ka not in key_to_idx or kb not in key_to_idx:
                result.occ_notes.append(f"expansion joint on {lid} at s={j['s']} does not fit inside the line - ignored")
                continue
            leg = r_.leg_of(float(j["s"]))
            dvec = np.array(r_.pts[leg + 1], float) - np.array(r_.pts[leg], float)
            dvec /= np.linalg.norm(dvec)
            dmj = prj.dims(ln)
            area = float(j.get("area_mm2") or math.pi / 4 * dmj.od ** 2)
            Pg = (ln.design_pressure_bar if ln.design_pressure_bar is not None else std.default_design_pressure_bar) * 0.1
            thrust = Pg * area
            na, nb = key_to_idx[ka], key_to_idx[kb]
            for node_, sg in ((na, -1.0), (nb, 1.0)):
                v = jextra.setdefault(node_, np.zeros(6))
                v[:3] += sg * thrust * dvec
            joints.append({"line": lid, "s": float(j["s"]), "na": na, "nb": nb, "dir": dvec, "thrust_n": thrust, "capacity_mm": float(j.get("capacity_mm") or std.ej_default_capacity_mm),
                           "rate_n_mm": float(j.get("rate_n_mm") or 150.0 * ln.nps)})
    fr = S.Frame(nodes, elems, restr, loads)

    def spring_state(mode: str):
        """mode: rigid (design pass 1) | sus (hot load as a constant force) | ope (spring: cold load, rate k) | occ (hot load + rate k: event on the hot pipe)."""
        for ri, sp_, nidx in spring_at:
            r = restr[ri]
            if mode == "rigid":
                r.spring, r.fixed, r.unilateral_z = False, (False, False, True, False, False, False), True
            else:
                r.spring, r.fixed, r.unilateral_z = True, (False,) * 6, False
                r.k, r.preload = (sp_.spring_rate_n_mm, sp_.cold_load_n) if mode == "ope" else (sp_.spring_rate_n_mm, sp_.hot_load_n) if mode == "occ" else (0.0, sp_.hot_load_n)
    if spring_at:
        todo = [x for x in spring_at if x[1].auto or x[1].hot_load_n <= 0]
        if todo:                                                    # hot load / travel design
            spring_state("rigid")
            h = S.solve(fr, weight=True, thermal=False)
            for ri, sp_, nidx in todo:
                sp_.hot_load_n = max(float(h.reactions[ri][2]), 0.0)
            for ri, sp_, nidx in spring_at:
                r = restr[ri]
                r.spring, r.fixed, r.unilateral_z, r.k, r.preload = True, (False,) * 6, False, 0.0, sp_.hot_load_n
            tr = S.solve(fr, weight=True, thermal=True)
            for ri, sp_, nidx in todo:
                T = float(tr.u[nidx][2])
                choice = spr.select(sp_.hot_load_n, T, std)
                if choice is None:
                    hl = sp_.hot_load_n
                    why = ("carries too little load for a spring" if hl < max(spr.MIN_HOT_LOAD_N, std.spring_min_hot_load_n) else
                           "moves less than the minimum travel" if abs(T) < std.spring_min_travel_mm else "no catalogue spring / constant support covers it")
                    sp_.kind, sp_.hot_load_n, sp_.travel_mm = "rest", 0.0, round(T, 1)
                    sp_.note = (sp_.note + " | " if sp_.note else "") + f"SPRING NOT USED: hot load {hl:.0f} N, travel {T:.1f} mm - {why}; rigid rest kept"
                    result.occ_notes.append(f"{sp_.id}: spring support converted back to a rest ({why})")
                    r = restr[ri]
                    r.spring, r.fixed, r.unilateral_z, r.k, r.preload = False, (False, False, True, False, False, False), True, 0.0, 0.0
                    rmeta[ri]["kind"] = "rest"
                else:
                    spr.apply(sp_, choice)
                    rmeta[ri]["kind"] = sp_.kind
        spring_state("sus")
    sus = S.solve(fr, weight=True, thermal=False, extra=jextra or None)
    if spring_at:
        spring_state("ope")
    ope = S.solve(fr, weight=True, thermal=True, extra=jextra or None)
    for jt in joints:
        rel = ope.u[jt["nb"]][:3] - ope.u[jt["na"]][:3]
        ax = float(rel @ jt["dir"])
        result.joints.append({"line": jt["line"], "s": jt["s"], "axial_mm": ax, "lateral_mm": float(np.linalg.norm(rel - ax * jt["dir"])), "capacity_mm": jt["capacity_mm"],
                              "thrust_n": jt["thrust_n"], "rate_n_mm": jt["rate_n_mm"]})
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
            SL = rule.sustained(sl_f[0], meta["A"], mi_s, mo_s, ii, io, meta["Z"], P_mpa, meta["d"], meta["t"])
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
    # ---- occasional cases (static-equivalent seismic, relief-valve thrust) with snubbers
    occ_node: dict = {}
    occ_react: dict = {}
    snub_meta: list = []
    cases = []
    gsei = float(getattr(prj, "seismic_g", 0.0) or 0.0)
    rs_on = bool(getattr(prj, "response_spectrum", False)) and (gsei > 0 or bool(prj.rs_spectrum))
    if gsei > 0 and not rs_on:
        az = gsei * std.seismic_vertical_ratio
        for nm, (ax, ay) in (("+X", (gsei, 0.0)), ("-X", (-gsei, 0.0)), ("+Y", (0.0, gsei)), ("-Y", (0.0, -gsei))):
            cases.append((f"SEISMIC {nm}", (ax, ay, az), None, None))
    vwind = float(getattr(prj, "wind_speed_ms", 0.0) or 0.0)
    if vwind > 0:
        import dataclasses
        q = 0.5 * std.wind_air_density * vwind ** 2                              # N/m2 at the reference height
        for nm, wv in (("+X", (1.0, 0.0)), ("-X", (-1.0, 0.0)), ("+Y", (0.0, 1.0)), ("-Y", (0.0, -1.0))):
            welems = []
            for el, meta in zip(elems, elem_meta):
                a_, b_ = np.array(nodes[el.n1], float), np.array(nodes[el.n2], float)
                ex = (b_ - a_) / max(np.linalg.norm(b_ - a_), 1e-9)
                proj = math.sqrt(max(1.0 - (ex[0] * wv[0] + ex[1] * wv[1]) ** 2, 0.0))        # only the component of the wind normal to the pipe axis
                kz = max(0.7, (max((a_[2] + b_[2]) / 2, 1.0) / std.wind_reference_height_mm) ** (2.0 / 7.0))
                _l = by[meta["line"]]
                d_eff = meta["d"] + 2 * (_l.insulation_mm if _l.insulation_mm is not None else std.insulation_thickness_mm)
                f = q * kz * std.wind_drag_coefficient * d_eff * 1e-6 * proj           # N/mm
                welems.append(dataclasses.replace(el, w_x=wv[0] * f, w_y=wv[1] * f))
            cases.append((f"WIND {nm}", (0.0, 0.0, 0.0), None, welems))
        result.occ_notes.append(f"wind {vwind:g} m/s at {std.wind_reference_height_mm / 1000:g} m, Cd {std.wind_drag_coefficient:g} (static drag on the pipe; no gust factor / shielding)")
    if getattr(prj, "psv_thrust", False):
        for lid, r_ in runs.items():
            ln = by[lid]
            if ln.is_stub and any(v == "relief" for v in ln.valves):
                d_ = np.array(r_.pts[-1], float) - np.array(r_.pts[-2], float)
                d_ /= np.linalg.norm(d_)
                di = prj.dims(ln).od - 2 * prj.dims(ln).wall
                pg = ln.design_pressure_bar if ln.design_pressure_bar is not None else std.default_design_pressure_bar
                basis = "screening formula, replace with the relief-system calculation"
                thrust = std.psv_dynamic_factor * 1.26 * (pg * 0.1 + 0.101) * math.pi / 4 * di * di          # N (screening estimate, see README)
                if ln.relief and ln.relief.get("fluid") in ("gas", "steam"):
                    try:
                        from ..process import relief as _rl
                        jt = _rl.jet_thrust(ln.relief, math.pi / 4 * di * di)
                        thrust = std.psv_dynamic_factor * jt["thrust_n"]
                        basis = f"momentum balance of the {jt['regime']} jet at {jt['mass_flow_kg_s']:.1f} kg/s, DLF {std.psv_dynamic_factor:g}"
                    except (KeyError, ValueError, ZeroDivisionError):
                        pass
                f_ = -d_ * thrust
                cases.append((f"PSV THRUST {lid}", (0.0, 0.0, 0.0), {key_to_idx[(lid, round(r_.L, 1))]: np.array([f_[0], f_[1], f_[2], 0.0, 0.0, 0.0])}, None))
                result.occ_notes.append(f"{lid}: relief-valve thrust estimated at {thrust / 1000:.1f} kN ({basis})")
    th_events = [ev for ev in (prj.transients or []) if ev.get("type") == "base_acceleration" or ev.get("line") in runs]
    if cases or rs_on or th_events:
        result.occ_enabled = True
        snub_r = []
        for lid, r_ in runs.items():
            for sp_ in sups_by.get(lid, []):
                if sp_.kind == "snubber" and sp_.axis in ("x", "y", "z"):
                    ax_i = "xyz".index(sp_.axis)
                    fx = [False] * 6
                    fx[ax_i] = True
                    snub_r.append(S.Restraint(key_to_idx[(lid, round(sp_.s, 1))], tuple(fx), False, sp_.id))
                    snub_meta.append({"tag": sp_.id, "line": lid, "axis": ax_i, "node": key_to_idx[(lid, round(sp_.s, 1))]})
        if spring_at:
            spring_state("occ")
        n_base = len(restr)
        for cname, acc, extra, cel in cases:
            fr_occ = S.Frame(nodes, cel if cel is not None else elems, restr + snub_r, loads)
            try:
                oc = S.solve(fr_occ, weight=True, thermal=False, accel=acc, extra=extra)
            except ValueError:
                result.occ_notes.append(f"occasional case {cname} could not be solved for network {net[0].id}")
                continue
            for ei, (el, meta) in enumerate(zip(elems, elem_meta)):
                P_mpa = result.lines[meta["line"]].pressure_bar * 0.1
                for end, nidx in ((0, el.n1), (1, el.n2)):
                    f = oc.end_forces[ei][6 * end:6 * end + 6]
                    kind_, nrm, ii, io = node_kind.get(nidx, ("straight", None, 1.0, 1.0))
                    Mb = np.array([0.0, f[4], f[5]])
                    if nrm is None:
                        mi, mo = 0.0, float(np.linalg.norm(Mb))
                    else:
                        Mg = sus.axes[ei].T @ Mb
                        mi = abs(float(Mg @ nrm))
                        mo = math.sqrt(max(float(Mg @ Mg) - mi * mi, 0.0))
                    v = rule.sustained(f[0], meta["A"], mi, mo, ii, io, meta["Z"], P_mpa, meta["d"], meta["t"])
                    if v > occ_node.get(nidx, (0.0, ""))[0]:
                        occ_node[nidx] = (v, cname)
            for ri in range(len(restr) + len(snub_r)):
                rr = oc.reactions[ri]
                cur = occ_react.get(ri, np.zeros(6))
                occ_react[ri] = np.maximum(cur, np.abs(rr))
        if rs_on:
            pts = prj.rs_spectrum or modal_mod.builtin_points(gsei)
            try:
                rs = modal_mod.response_spectrum(S.Frame(nodes, elems, restr + snub_r, loads), modal_mod.spectrum_fn(pts), prj.rs_damping, prj.rs_combination,
                                                 std.seismic_vertical_ratio, std.rs_cutoff_hz)
            except ValueError as e:
                rs = None
                result.occ_notes.append(f"response-spectrum analysis of network {net[0].id} failed: {e}")
            if rs is not None:
                result.modal.append({"network": net[0].id, "freqs": [round(f, 3) for f in rs["freqs"][:20]], "n_modes": rs["n_modes"], "cutoff_hz": rs["cutoff_hz"],
                                     "mass_fraction": {"x": round(rs["fractions"][0], 3), "y": round(rs["fractions"][1], 3), "z": round(rs["fractions"][2], 3)},
                                     "missing_mass": bool(rs["missing_mass"])})
                for ei, (el, meta) in enumerate(zip(elems, elem_meta)):
                    for end, nidx in ((0, el.n1), (1, el.n2)):
                        q = rs["elem_q"][ei, end]
                        kind_, nrm, ii, io = node_kind.get(nidx, ("straight", None, 1.0, 1.0))
                        Mg = q[1:4]
                        if nrm is None:
                            mi, mo = 0.0, float(np.linalg.norm(Mg))
                        else:
                            mi = abs(float(Mg @ nrm))
                            mo = math.sqrt(max(float(Mg @ Mg) - mi * mi, 0.0))
                        srs = rule.sustained(q[0], meta["A"], mi, mo, ii, io, meta["Z"], 0.0, meta["d"], meta["t"])
                        v = per_node.get(nidx, {"SL": 0.0})["SL"] + srs
                        if v > occ_node.get(nidx, (0.0, ""))[0]:
                            occ_node[nidx] = (v, "RESPONSE SPECTRUM")
                for ri in range(len(restr) + len(snub_r)):
                    cur = occ_react.get(ri, np.zeros(6))
                    occ_react[ri] = np.maximum(cur, np.abs(rs["react"][ri]) + (np.abs(sus.reactions[ri]) if ri < len(restr) else 0.0))
                note = (f"response spectrum: {'user-defined spectrum' if prj.rs_spectrum else 'generic broad-band placeholder spectrum, PGA %g g' % gsei}, "
                                        f"damping {prj.rs_damping:.1%}, {prj.rs_combination.upper()} mode combination")
                if note not in result.occ_notes:
                    result.occ_notes.append(note)
        if th_events:
            try:
                tmodel = modal_mod.ModalModel(S.Frame(nodes, elems, restr + snub_r, loads), std.th_cutoff_hz)
            except ValueError as e:
                tmodel = None
                result.occ_notes.append(f"time-history analysis of network {net[0].id} failed: {e}")
            if tmodel is not None:
                nE = 2 * len(elems)
                einfo = {"A": np.zeros(nE), "Z": np.zeros(nE), "ii": np.ones(nE), "io": np.ones(nE), "nrm": np.zeros((nE, 3)), "has_nrm": np.zeros(nE, bool)}
                for ei, (el, meta) in enumerate(zip(elems, elem_meta)):
                    for end, nidx in ((0, el.n1), (1, el.n2)):
                        k_ = 2 * ei + end
                        kind_, nrm, ii, io = node_kind.get(nidx, ("straight", None, 1.0, 1.0))
                        einfo["A"][k_], einfo["Z"][k_], einfo["ii"][k_], einfo["io"][k_] = meta["A"], meta["Z"], ii, io
                        if nrm is not None:
                            einfo["nrm"][k_], einfo["has_nrm"][k_] = nrm, True
                ctx = {"prj": prj, "std": std, "model": tmodel, "runs": runs, "by": by, "key_to_idx": key_to_idx, "line_E": line_E}
                for ev in th_events:
                    try:
                        pats, tgrid, info = trans.build_event(ev, ctx)
                        out = trans.run_history(tmodel, pats, tgrid, prj.rs_damping, einfo)
                    except (ValueError, KeyError, IndexError) as e:
                        result.occ_notes.append(f"transient {ev.get('id', '?')} ({ev.get('type', '?')}) could not be evaluated: {e}")
                        continue
                    info["peak_dynamic_stress_mpa"] = round(out["peak_stress"], 3)
                    info["t_peak_s"] = round(out["t_peak"], 4)
                    result.transients.append(info)
                    for ei, (el, meta) in enumerate(zip(elems, elem_meta)):
                        for end, nidx in ((0, el.n1), (1, el.n2)):
                            v = per_node.get(nidx, {"SL": 0.0})["SL"] + float(out["smax"][2 * ei + end])
                            if v > occ_node.get(nidx, (0.0, ""))[0]:
                                occ_node[nidx] = (v, info["label"])
                    for ri in range(len(restr) + len(snub_r)):
                        cur = occ_react.get(ri, np.zeros(6))
                        occ_react[ri] = np.maximum(cur, out["react_max"][ri] + (np.abs(sus.reactions[ri]) if ri < len(restr) else 0.0))
    # ---- hydrotest: water-filled, ambient, test pressure, springs pinned (rigid), no thermal, snubbers free
    hydro_node: dict = {}
    hydro_react: dict = {}
    if getattr(prj, "hydrotest", False):
        import dataclasses
        result.hydro_enabled = True
        helems = []
        for el, meta in zip(elems, elem_meta):
            w = sup.weights(prj, by[meta["line"]], std)
            helems.append(dataclasses.replace(el, w_down=(w["pipe"] + w["hydro"] + w["ins"]) * G_ACC / 1000.0))
        if spring_at:
            spring_state("rigid")
        try:
            hy = S.solve(S.Frame(nodes, helems, restr, loads), weight=True, thermal=False)
        except ValueError:
            hy = None
            result.occ_notes.append(f"hydrotest case could not be solved for network {net[0].id}")
        if hy is not None:
            for ei, (el, meta) in enumerate(zip(elems, elem_meta)):
                P_t = result.lines[meta["line"]].pressure_bar * 0.1 * std.hydro_pressure_factor
                for end, nidx in ((0, el.n1), (1, el.n2)):
                    f = hy.end_forces[ei][6 * end:6 * end + 6]
                    kind_, nrm, ii, io = node_kind.get(nidx, ("straight", None, 1.0, 1.0))
                    Mb = np.array([0.0, f[4], f[5]])
                    if nrm is None:
                        mi, mo = 0.0, float(np.linalg.norm(Mb))
                    else:
                        Mg = sus.axes[ei].T @ Mb
                        mi = abs(float(Mg @ nrm))
                        mo = math.sqrt(max(float(Mg @ Mg) - mi * mi, 0.0))
                    v = rule.sustained(f[0], meta["A"], mi, mo, ii, io, meta["Z"], P_t, meta["d"], meta["t"])
                    hydro_node[nidx] = max(hydro_node.get(nidx, 0.0), v)
            for ri in range(len(restr)):
                hydro_react[ri] = hy.reactions[ri]
    # ---- summarise per line
    for lid, r_ in runs.items():
        ls = result.lines[lid]
        f = min(std.cycle_factor if hasattr(std, "cycle_factor") else 1.0, code.cycle_factor(getattr(prj, "cycles", 7000)))
        seen = {}
        for (l2, s), idx in key_to_idx.items():
            if l2 != lid or idx not in per_node:
                continue
            rec = per_node[idx]
            SL, SE = rec["SL"], rec["SE"]
            SA = max(rule.allowable_expansion(ls.sc, ls.sh, SL, f), 1.0)
            nr = NodeResult(tuple(round(v, 1) for v in nodes[idx]), SL, SE, ls.sh, SA, SL / ls.sh if ls.sh else 0.0, SE / SA,
                            tuple(round(v, 2) for v in ope.u[idx][:3]), rec["kind"])
            seen[(round(s, 1))] = nr
            if nr.r_sus > ls.r_sus:
                ls.r_sus, ls.worst_sus = nr.r_sus, (s, nr.p)
            if nr.r_exp > ls.r_exp:
                ls.r_exp, ls.worst_exp = nr.r_exp, (s, nr.p)
            ls.max_growth_mm = max(ls.max_growth_mm, float(np.linalg.norm(ope.u[idx][:3])))
            if idx in hydro_node:
                rh = hydro_node[idx] / (std.hydro_stress_factor * ls.sc) if ls.sc else 0.0
                if rh > ls.r_hydro:
                    ls.r_hydro, ls.worst_hydro = rh, (s, nr.p)
            if idx in occ_node:
                ro = occ_node[idx][0] / (rule.occ_k(std) * ls.sh) if ls.sh else 0.0
                if ro > ls.r_occ:
                    ls.r_occ, ls.worst_occ = ro, (s, nr.p, occ_node[idx][1])
        ls.nodes = [seen[k] for k in sorted(seen)]
        # sag between supports in the sustained case
        held = sorted([0.0, r_.L] + [s_.s for s_ in sups_by.get(lid, []) if s_.kind not in ("riser_guide", "snubber")])
        for (l2, s), idx in key_to_idx.items():
            if l2 == lid and not r_.vertical(s) and 0 < s < r_.L:
                ls.sag_mm = max(ls.sag_mm, -float(sus.u[idx][2]))
    # ---- reactions: nozzle loads and support loads
    for sm in snub_meta:
        sp_o = next(x for x in prj.supports if x.id == sm["tag"])
        ri = len(restr) + snub_meta.index(sm)
        occ = float(occ_react.get(ri, np.zeros(6))[sm["axis"]])
        result.supports[sm["tag"]] = {"line": sm["line"], "kind": "snubber", "axis": sp_o.axis, "occ_load_n": occ, "travel_axis_mm": float(abs(ope.u[sm["node"]][sm["axis"]])),
                                      "fz_sus": 0.0, "fz_ope": 0.0, "lateral_ope": 0.0, "axial_ope": 0.0, "lift_off": False, "moment_ope_nm": 0.0}
    for ri, meta in enumerate(rmeta):
        rs, ro = sus.reactions[ri], ope.reactions[ri]
        if meta["type"] == "nozzle":
            result.nozzles.append({"line": meta["line"], "end": meta["end"], "ref": meta["ref"],
                                   "F_sus_n": float(np.linalg.norm(rs[:3])), "Fz_sus_n": float(rs[2]), "Fx_ope_n": float(ro[0]), "F_ope_n": float(np.linalg.norm(ro[:3])),
                                   "M_sus_nm": float(np.linalg.norm(rs[3:])) / 1000.0, "M_ope_nm": float(np.linalg.norm(ro[3:])) / 1000.0,
                                   "F_occ_n": float(np.linalg.norm(occ_react[ri][:3])) if ri in occ_react else 0.0, **_axial_split(prj, meta["ref"], ro), "F_ope_xyz": [round(float(v), 1) for v in ro[:3]], "M_ope_xyz_nm": [round(float(v) / 1000.0, 1) for v in ro[3:]]})
        else:
            sp_o = next((x for x in prj.supports if x.id == meta["tag"]), None)
            extra = {}
            if meta["kind"] in ("spring", "constant") and sp_o is not None:
                extra = {"hot_load_n": sp_o.hot_load_n, "cold_load_n": sp_o.cold_load_n, "rate": sp_o.spring_rate_n_mm, "travel_mm": sp_o.travel_mm,
                         "variability": sp_o.variability, "code": sp_o.code}
            result.supports[meta["tag"]] = {**extra, "line": meta["line"], "kind": meta["kind"], "fz_sus": float(rs[2]), "fz_ope": float(ro[2]),
                                           "lateral_ope": float(math.hypot(ro[0], ro[1])), "axial_ope": float(abs(ro[0]) + abs(ro[1])),
                                           "lift_off": bool(meta["kind"] not in ("spring", "constant") and not ope.active[ri] and ope.reactions[ri].sum() == 0 and sus.active[ri]),
                                           "moment_ope_nm": float(np.linalg.norm(ro[3:])) / 1000.0,
                                           "occ_load_n": float(np.linalg.norm(occ_react[ri][:3])) if ri in occ_react else 0.0,
                                           "hydro_load_n": float(hydro_react[ri][2]) if ri in hydro_react else 0.0}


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
        ls.ok = ls.ok and ls.r_sus <= 1.0 and ls.r_exp <= 1.0 and ls.r_occ <= 1.0 and ls.r_hydro <= 1.0 and ls.sag_mm <= std.sag_limit_mm + 1e-6
    return res
