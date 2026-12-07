"""Sizing of the supporting steel from the support loads: rack tier beams, rack columns, pipe-support stanchions and platform framing.

Sections: European IPE (beams) and HEB (columns) with their published section properties (area, second moment, elastic modulus, depth).
Material: yield strength `steel_fy_mpa` (S275 placeholder) with `steel_gamma` -> design strength f_d = fy / gamma.
Checks (simplified, hand-calculation level - NOT a code check to EN 1993 / AISC 360, no connections, no lateral-torsional buckling of the beams, no seismic frame action):
  beams   simple span between the rack columns; M <= W f_d  and  deflection (live load) <= L / `steel_deflection_limit`
  columns axial + bending interaction  N / (chi A f_d) + M / (W f_d) <= 1  with chi from the European column curve b (Euler slenderness from the effective length)
  The horizontal load on a column is the guide / anchor load of the pipes on its bent plus a notional 0.5 % of the axial load; braced-frame assumption (K = 1.0) for the rack,
  free-standing cantilever (K = 2.0) for stanchions.
Results are written to supports (`steel_section`, `steel_util`) and to the steel schedule; the rack geometry in the 3D model keeps its nominal 300 mm members."""
from __future__ import annotations
import math
from .. import rack as rackmod
from . import codes as _codes

# name: (area cm2, Iy cm4, Wel,y cm3, depth mm)
IPE = {"IPE 100": (10.3, 171, 34.2, 100), "IPE 120": (13.2, 318, 53.0, 120), "IPE 140": (16.4, 541, 77.3, 140), "IPE 160": (20.1, 869, 109, 160), "IPE 180": (23.9, 1317, 146, 180),
       "IPE 200": (28.5, 1943, 194, 200), "IPE 240": (39.1, 3892, 324, 240), "IPE 270": (45.9, 5790, 429, 270), "IPE 300": (53.8, 8356, 557, 300), "IPE 330": (62.6, 11770, 713, 330),
       "IPE 360": (72.7, 16270, 904, 360), "IPE 400": (84.5, 23130, 1156, 400), "IPE 450": (98.8, 33740, 1500, 450), "IPE 500": (116, 48200, 1930, 500), "IPE 550": (134, 67120, 2440, 550),
       "IPE 600": (156, 92080, 3070, 600)}
HEB = {"HEB 100": (26.0, 450, 89.9, 100), "HEB 120": (34.0, 864, 144, 120), "HEB 140": (43.0, 1509, 216, 140), "HEB 160": (54.3, 2492, 311, 160), "HEB 180": (65.3, 3831, 426, 180),
       "HEB 200": (78.1, 5696, 570, 200), "HEB 220": (91.0, 8091, 736, 220), "HEB 240": (106, 11260, 938, 240), "HEB 260": (118, 14920, 1150, 260), "HEB 280": (131, 19270, 1380, 280),
       "HEB 300": (149, 25170, 1680, 300), "HEB 320": (161, 30820, 1930, 320), "HEB 340": (171, 36660, 2160, 340), "HEB 360": (181, 43190, 2400, 360)}
# weak-axis second moment (cm4) of the HEB sections, for the column buckling
HEB_IZ = {"HEB 100": 167, "HEB 120": 318, "HEB 140": 550, "HEB 160": 889, "HEB 180": 1363, "HEB 200": 2003, "HEB 220": 2843, "HEB 240": 3923, "HEB 260": 5135, "HEB 280": 6595,
          "HEB 300": 8563, "HEB 320": 9239, "HEB 340": 9690, "HEB 360": 10140}
E_MPA = 210000.0
G = 9.81


def mass_per_m(name) -> float:
    a = (IPE.get(name) or HEB.get(name))[0]
    return a * 0.785                                     # kg/m


def depth(name) -> float:
    return (IPE.get(name) or HEB.get(name))[3]


def beam_response(L, loads, w=0.0):
    """Simple span L (mm), point loads [(a mm, P N)], uniform w (N/mm). -> (M_max N*mm, V_max N, R_A, R_B, delta_coeff) where delta = coeff / (E I) at midspan."""
    RA = sum(P * (L - a) / L for a, P in loads) + w * L / 2
    RB = sum(P * a / L for a, P in loads) + w * L / 2
    pts = sorted({a for a, _ in loads} | {L / 2})
    M = 0.0
    for x in pts:
        m = RA * x - sum(P * (x - a) for a, P in loads if a < x) - w * x * x / 2
        M = max(M, m)
    x = L / 2
    coeff = 5 * w * L ** 4 / 384
    for a, P in loads:
        b = L - a
        coeff += P * b * x * (L * L - b * b - x * x) / (6 * L) if x <= a else P * a * (L - x) * (L * L - a * a - (L - x) ** 2) / (6 * L)
    return M, max(RA, RB), RA, RB, coeff


def design_beam(L, loads, std, w=0.0, live_fraction=1.0):
    """Lightest IPE (then HEB) that passes bending and deflection. -> (section | None, utilisation, governing)."""
    fd = _codes.design_strength(std)
    M, V, RA, RB, coeff = beam_response(L, loads, w)
    best = None
    for table in (IPE, HEB):
        for name in sorted(table, key=mass_per_m):
            A, I, W, h = table[name]
            wself = mass_per_m(name) * G / 1000.0
            Ms = M + wself * L * L / 8
            u_m = Ms / (W * 1e3 * fd)
            u_d = (coeff * live_fraction / (E_MPA * I * 1e4)) / (L / std.steel_deflection_limit)
            u = max(u_m, u_d)
            if u <= 1.0:
                return name, u, ("bending" if u_m >= u_d else "deflection"), RA + wself * L / 2, RB + wself * L / 2
        best = name
    return None, max(u_m, u_d), "no listed section", RA, RB


def chi(lam, std=None):
    """Column strength reduction (EN 1993 curve b by default; AISC E3 when `std.steel_code` is AISC360)."""
    if std is None:
        phi = 0.5 * (1 + 0.34 * (lam - 0.2) + lam * lam)
        return min(1.0, 1.0 / (phi + math.sqrt(max(phi * phi - lam * lam, 0.0)))) if lam > 0.2 else 1.0
    return _codes.chi(lam, std)


def design_column(N, Fh, H, K, std, e=50.0):
    """Lightest HEB for axial N (N), horizontal top load Fh, height H (mm), effective length factor K. -> (section | None, utilisation)."""
    M = Fh * H / (1.0 if K >= 2.0 else 4.0) + N * e
    u = 9.9
    for name in sorted(HEB, key=mass_per_m):
        A, I, W, h = HEB[name]
        Iz = HEB_IZ[name]
        iz = math.sqrt(Iz * 1e4 / (A * 1e2))
        lam = (K * H / iz) / (math.pi * math.sqrt(E_MPA / std.steel_fy_mpa))
        self_w = mass_per_m(name) * G * H / 1000.0
        Nt = N + self_w
        u = _codes.column_utilisation(Nt, M, A * 1e2, W * 1e3, lam, std)
        if u <= 1.0:
            return name, u
    return None, u


COL_NOM = 300.0


def design(prj, routes, std):
    """Size all supporting steel. Returns the schedule rows and sets steel_section / steel_util on the stanchion supports."""
    rows = []
    if not std.steel_design_enabled:
        return rows
    # ---- rack
    col_n: dict = {}
    col_h: dict = {}
    if prj.rack.active:
        from ..supports import BRACKET_MAX_MM
        r = prj.rack
        tz = rackmod.tier_z(prj)
        nb = int(round((r.x1 - r.x0) / r.bay))
        ya = r.y_center - r.width / 2
        top = tz[-1] - rackmod.BEAM_TOP_BELOW
        loads = {}
        xloads = {}
        lat = {}
        for s in prj.supports:
            if s.mounting != "rack_beam":
                continue
            t = min(range(len(tz)), key=lambda i: abs(tz[i] - s.pos[2]))
            k = int(round((s.pos[0] - r.x0) / r.bay))
            if abs(r.x0 + k * r.bay - s.pos[0]) > 1.0:                         # an added intermediate beam
                n = next((n for n, (bx, bz) in enumerate(r.extra_beams) if abs(bx - s.pos[0]) < BRACKET_MAX_MM and abs(bz - tz[t]) < 1.0), None)
                if n is not None:
                    xloads.setdefault(n, []).append((s.pos[1] - ya, max(s.load_op_n, s.load_hydro_n)))
                continue
            loads.setdefault((k, t), []).append((s.pos[1] - ya, max(s.load_op_n, s.load_hydro_n)))
            lat[k] = lat.get(k, 0.0) + s.lateral_n
        for k in range(nb + 1):
            for t in range(len(tz)):
                ls = [(min(max(a, 1.0), r.width - 1.0), P) for a, P in loads.get((k, t), [])]
                name, u, gov, RA, RB = design_beam(r.width, ls, std)
                tot = sum(P for _, P in ls)
                rows.append({"member": f"RK-B{k:02d}T{t + 1}", "kind": "rack beam", "section": name or "NONE", "length_mm": r.width, "util": round(u, 2), "governing": gov,
                             "load_kN": round(tot / 1000, 1), "mass_kg": round(mass_per_m(name) * r.width / 1000, 1) if name else 0.0, "count": 1, "RA_n": RA, "RB_n": RB})
                for side, R in ((0, RA), (1, RB)):
                    col_n[(k, side)] = col_n.get((k, side), 0.0) + R
        for n, (bx, bz) in enumerate(r.extra_beams):                         # intermediate beams: simple span across the lane, reactions go to the stringers (no column design here)
            ls = [(min(max(a, 1.0), r.width - 1.0), P) for a, P in xloads.get(n, [])]
            name, u, gov, RA, RB = design_beam(r.width, ls, std)
            rows.append({"member": f"RK-X{n + 1:02d}T{tz.index(bz) + 1 if bz in tz else 0}", "kind": "rack beam", "section": name or "NONE", "length_mm": r.width, "util": round(u, 2),
                         "governing": gov, "load_kN": round(sum(P for _, P in ls) / 1000, 1), "mass_kg": round(mass_per_m(name) * r.width / 1000, 1) if name else 0.0, "count": 1})
        for (k, side), N in sorted(col_n.items()):
            Fh = lat.get(k, 0.0) / 2 + 0.005 * N
            name, u = design_column(N, Fh, top, 1.0, std)
            rows.append({"member": f"RK-C{k:02d}{'SN'[side]}", "kind": "rack column", "section": name or "NONE", "length_mm": top, "util": round(u, 2),
                         "governing": "axial + bending", "load_kN": round(N / 1000, 1), "mass_kg": round(mass_per_m(name) * top / 1000, 1) if name else 0.0, "count": 1,
                         "N_n": N, "Fh_n": Fh})
    # ---- stanchions
    for s in prj.supports:
        s.steel_section, s.steel_util = "", 0.0
        if s.mounting != "stanchion" or s.height <= 150:
            continue
        N = max(s.load_op_n, s.load_hydro_n)
        Fh = max(s.lateral_n, 0.005 * N)
        name, u = design_column(N, Fh, s.height, 2.0, std)
        s.steel_section, s.steel_util = name or "NONE", round(u, 2)
        rows.append({"member": s.id, "kind": "stanchion", "section": name or "NONE", "length_mm": s.height, "util": round(u, 2), "governing": "axial + bending",
                     "load_kN": round(N / 1000, 2), "mass_kg": round(mass_per_m(name) * s.height / 1000 + 12.0, 1) if name else 0.0, "count": 1,
                     "N_n": N, "Fh_n": Fh})
    # ---- steel under off-grade supports (autoplant.support_steel): goalpost frames and riser brackets
    for fr in prj.support_steel:
        sec = None
        if fr["kind"] == "goalpost":
            Ntot = sum(l[1] for l in fr["loads"])
            Ftot = sum(l[2] for l in fr["loads"])
            span = fr["span_mm"]
            ls = [(min(max(l[4], 1.0), span - 1.0), l[1]) for l in fr["loads"]]
            name, u, gov, RA, RB = design_beam(span, ls, std)
            b = fr["beams"][0]
            rows.append({"member": b["id"], "kind": "support beam", "section": name or "NONE", "length_mm": span, "util": round(u, 2), "governing": gov, "load_kN": round(Ntot / 1000, 2),
                         "mass_kg": round(mass_per_m(name) * span / 1000, 1) if name else 0.0, "count": 1, "RA_n": RA, "RB_n": RB})
            for c, R in zip(fr["columns"], (RA, RB)):
                H = c["hi"][2]
                cn, cu = design_column(R, Ftot / 2, H, 2.0, std)
                rows.append({"member": c["id"], "kind": "support column", "section": cn or "NONE", "length_mm": H, "util": round(cu, 2), "governing": "axial + bending",
                             "load_kN": round(R / 1000, 2), "mass_kg": round(mass_per_m(cn) * H / 1000, 1) if cn else 0.0, "count": 1, "N_n": R, "Fh_n": Ftot / 2})
                sec = sec or cn
        elif fr["kind"] in ("pier", "cantilever", "bracket"):
            c = fr["columns"][0]
            H = c["hi"][2]
            Ntot = sum(l[1] for l in fr["loads"])
            Ftot = sum(l[2] for l in fr["loads"])
            arm = max(fr.get("arm_mm", 300.0), 100.0) if fr["kind"] != "pier" else 0.0
            cn, cu = design_column(Ntot, Ftot, H, 2.0, std, e=(arm + COL_NOM / 2) if fr["kind"] != "pier" else 50.0)
            rows.append({"member": c["id"], "kind": "support column", "section": cn or "NONE", "length_mm": H, "util": round(cu, 2), "governing": "axial + bending",
                         "load_kN": round(Ntot / 1000, 2), "mass_kg": round(mass_per_m(cn) * H / 1000, 1) if cn else 0.0, "count": 1,
                         "N_n": Ntot, "Fh_n": Ftot, "e_mm": (arm + COL_NOM / 2) if fr["kind"] != "pier" else 50.0})
            sec = cn
            for b, l in zip(fr["beams"], fr["loads"]):                                  # bracket arms: cantilever, checked as a simple span of 2L with 2P
                name, u, gov, RA, RB = design_beam(2 * arm, [(arm, 2 * l[1])], std)
                rows.append({"member": b["id"], "kind": "support beam", "section": name or "NONE", "length_mm": arm, "util": round(u, 2), "governing": gov, "load_kN": round(l[1] / 1000, 2),
                             "mass_kg": round(mass_per_m(name) * arm / 1000, 1) if name else 0.0, "count": 1, "RA_n": 2 * l[1], "RB_n": 0.0})
        for sp in prj.supports:
            if sp.steel_member == fr["id"]:
                sp.steel_section, sp.steel_util = sec or "NONE", 0.0
    # ---- platforms: deck beams (live load) and columns
    for p in prj.platforms:
        (x0, y0, z0), (x1, y1, z1) = p["deck"]
        short, long_ = sorted((x1 - x0, y1 - y0))
        q = (std.platform_live_load_kpa + std.platform_dead_load_kpa) * 1e-3                 # N/mm2
        spacing = min(1000.0, long_ / 2)
        name, u, gov, RA, RB = design_beam(short, [], std, w=q * spacing)
        nbeams = max(2, int(math.ceil(long_ / spacing)) + 1)
        rows.append({"member": f"{p['id']}-DECK", "kind": "platform deck beams", "section": name or "NONE", "length_mm": short, "util": round(u, 2), "governing": gov,
                     "load_kN": round(q * short * long_ / 1000, 1), "mass_kg": round(nbeams * mass_per_m(name) * short / 1000, 1) if name else 0.0, "count": nbeams})
        ncol = max(len(p.get("columns", [])), 1)
        if p.get("columns"):
            Nc = q * short * long_ / ncol + 3.0 * (short + long_) * 2 / ncol
            H = z0
            name, u = design_column(Nc, 0.005 * Nc + std.platform_horizontal_kn * 1000.0 / ncol, H, 2.0, std)
            for c in p["columns"]:
                rows.append({"member": c["id"], "kind": "platform column", "section": name or "NONE", "length_mm": H, "util": round(u, 2), "governing": "axial + bending",
                             "load_kN": round(Nc / 1000, 1), "mass_kg": round(mass_per_m(name) * H / 1000, 1) if name else 0.0, "count": 1,
                             "N_n": Nc, "Fh_n": 0.005 * Nc + std.platform_horizontal_kn * 1000.0 / ncol})
    from .. import levels as _lv
    rows += _lv.steel_rows(prj, std)
    return rows
