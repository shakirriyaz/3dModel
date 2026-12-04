"""Steel detailing on top of the member layout: base plates + anchor bolts, bracing, stringers, platform framing and bolted connections.

Everything here is RULE-BASED and sized by SIMPLIFIED hand calculations with placeholder inputs (standards.py) - it makes the model, the schedules and the
bill of materials complete enough for estimating, clash checking and as a starting point for a structural engineer. It is NOT a code check to EN 1993 / AISC 360
and not a fabrication detail: there are no weld sizes, no connection-specific prying / block-tearing / bearing checks, no seismic detailing, no foundation design.

Members      pipe-rack stringers (every tier, both sides, below the cross beams; moved to the outer column face where a pipe is in the way) and,
             for platforms, perimeter beams + joists under the deck.
Bracing      pipe rack: vertical X-bracing in the end bays and every `brace_every_bays`-th bay on both column lines (nearest bay clear of pipes when the nominal
             one is blocked), knee braces under the lowest tier beams; support steel: knee braces on goalposts, struts under cantilever / bracket arms;
             platforms: X-bracing on the side faces that are not the access side.  Angle sections (tension-only design: A f_d >= T, L / i_min <= limit).
Base plates  every column: plate sized from the bearing pressure on concrete (fjd = beta_j kj fck / gamma_c), thickness from the cantilever projection, 4 anchor bolts
             sized for tension (base moment) and shear (class 8.8), embedment max(300, 12 d), grout bed.
Connections  beam end plates (rack cross beams, support-steel beams), brace gussets, stringer cleats: bolted, bolts counted from the design shear, class 8.8.
Not modelled: welds, bolt-hole clearances, nut/washer details beyond a box nut, connections to existing structure, foundations / pedestals, seismic detailing."""
from __future__ import annotations
import math
from .model import Project, QCItem
from . import rack as rackmod, pipework as pw, structure
from .design import steel as sd, codes as cd

# equal angles: name, area cm2, i_min cm, leg mm
ANGLES = [("L 50x5", 4.8, 0.97, 50), ("L 60x6", 6.91, 1.17, 60), ("L 70x7", 9.40, 1.37, 70), ("L 80x8", 12.3, 1.57, 80), ("L 100x10", 19.2, 1.96, 100),
          ("L 120x12", 27.5, 2.34, 120), ("L 150x15", 43.0, 2.93, 150)]
BOLTS = {16: 157.0, 20: 245.0, 24: 353.0, 30: 561.0, 36: 817.0}          # tensile stress area mm2
STEEL_KG_M3 = 7850.0
COL_B = {n: d for n, (_, _, _, d) in sd.HEB.items()}                      # HEB: width = depth up to HEB 300; good enough for the plate layout
STR_D = 160.0                                                            # IPE 160 depth
STR_W = 120.0


def _ov(a, b, m=0.0):
    return all(a[0][k] < b[1][k] + m and b[0][k] < a[1][k] + m for k in range(3))


def _box(lo, hi):
    return (tuple(lo), tuple(hi))


def angle_for(T, L, std, leff_factor=1.0):
    fd = cd.design_strength(std)
    for name, A, imin, leg in ANGLES:
        if T <= A * 100.0 * fd and leff_factor * L / (imin * 10.0) <= std.brace_slenderness_limit:
            return name, T / (A * 100.0 * fd), leg
    return None, 9.9, ANGLES[-1][3]


def _bolt_cap(d, std, anchor=False):
    return cd.bolt_resistance(d, BOLTS[d], std, anchor)                                     # shear, tension (N), per the selected steel code


def shear_bolts(V, std, min_n=2, sizes=(16, 20, 24)):
    """Smallest bolt group (even count) carrying shear V (N). -> (n, d, util)."""
    for d in sizes:
        Fv, _ = _bolt_cap(d, std)
        n = max(min_n, int(math.ceil(V / Fv)))
        n += n % 2
        if n <= 8:
            return n, d, V / (n * Fv)
    d = sizes[-1]
    Fv, _ = _bolt_cap(d, std)
    n = int(math.ceil(V / Fv))
    return n + n % 2, d, V / ((n + n % 2) * Fv)


def base_plate(section, N, Fh, M, std, h_geo=0.0):
    """-> dict(L, B, t, nb, d, embed, util_bear, util_bolt) for a column of `section` carrying N (compression), horizontal Fh and base moment M (N mm)."""
    h = max(float(sd.depth(section)) if section and section != "NONE" else 200.0, h_geo)         # at least the drawn column footprint
    b = h
    fjd = cd.bearing_strength(std)
    Areq = max(N, 1.0) / fjd
    c = std.base_plate_edge_mm
    while (b + 2 * c) * (h + 2 * c) < Areq and c < 400:
        c += 10.0
    L, B = math.ceil((h + 2 * c) / 25.0) * 25.0, math.ceil((b + 2 * c) / 25.0) * 25.0
    cproj = max((L - h) / 2, (B - b) / 2)
    p_act = min(fjd, N / (L * B) + (M / (B * L * L / 6.0) if M > 0 else 0.0))                  # actual bearing pressure incl. the base moment (capped at fjd)
    t = cd.plate_thickness(cproj, max(p_act, 0.05), std)
    t = max(std.base_plate_min_thickness_mm, math.ceil(t / 2.0) * 2.0)
    z = L - 2 * 50.0                                                       # lever between the two bolt lines
    Tt = max(0.0, M / z - N / 2)                                           # total anchor tension
    done = False
    for nb in (4, 6, 8):                                                   # more anchors before a bigger bolt is not enough
        T1, V1 = Tt / (nb / 2), Fh / nb
        for d in (20, 24, 30, 36):
            Fv, Ft = _bolt_cap(d, std, anchor=True)
            u = cd.bolt_interaction(V1, T1, Fv, Ft, std)
            if u <= 1.0:
                done = True
                break
        if done:
            break
    return {"L": L, "B": B, "t": t, "nb": nb, "d": d, "embed": max(std.anchor_embed_min_mm, 12.0 * d), "util_bear": round(N / (L * B * fjd), 2), "util_bolt": round(u, 2),
            "T_bolt_n": T1, "V_bolt_n": V1}


def _clear_seg(a, b, w, obst):
    L = math.dist(a, b)
    n = max(2, int(L / 100.0))
    for i in range(1, n):
        t = i / n
        p = [a[k] + (b[k] - a[k]) * t for k in range(3)]
        for lo, hi in obst:
            if all(lo[k] - w / 2 - 25 < p[k] < hi[k] + w / 2 + 25 for k in range(3)):
                return False
    return True


def generate(prj: Project, routes: dict, std):
    prj.steel_detail = {"members": [], "braces": [], "plates": [], "bolts": [], "connections": [], "notes": []}
    d = prj.steel_detail
    if not std.steel_detail_enabled or not std.steel_design_enabled:
        return
    rows = {r["member"]: r for r in (prj._steel or [])}
    boxes = {n: (lo, hi) for n, lo, hi in rackmod.boxes(prj)}
    pmem = {n: (lo, hi) for n, lo, hi in structure.members(prj)}
    obst = [e.box() for e in prj.equipment]
    for ln in prj.lines:
        rt = routes.get(ln.id)
        if rt is not None and rt.status == "routed":
            rc = prj.dims(ln).rc
            obst += [pw._seg_box(a, b, rc) for a, b in zip(rt.points, rt.points[1:])]
    obst_steel = [b for n, b in pmem.items() if not n.startswith("SS-")] + [b for n, b in pmem.items() if n.startswith("SS-")]
    mass = {"plates": 0.0}
    cn = [0]

    def cid(prefix):
        cn[0] += 1
        return f"{prefix}{cn[0]:04d}"

    def add_bolts(cx, cy, cz, axis, offsets, dia, length, tag):
        for (u, v) in offsets:
            p = [cx, cy, cz]
            o = [k for k in range(3) if k != axis]
            p[o[0]] += u
            p[o[1]] += v
            d["bolts"].append({"id": f"{tag}-{len(d['bolts']) + 1}", "p": [round(x, 1) for x in p], "axis": axis, "d": dia, "len": length})

    def add_plate(tag, lo, hi, kind):
        d["plates"].append({"id": tag, "lo": [round(v, 1) for v in lo], "hi": [round(v, 1) for v in hi], "kind": kind})
        mass["plates"] += (hi[0] - lo[0]) * (hi[1] - lo[1]) * (hi[2] - lo[2]) * 1e-9 * STEEL_KG_M3

    def conn(kind, member, joins, plate, nb, dia, force_n, util, note=""):
        d["connections"].append({"id": cid("CN"), "kind": kind, "member": member, "joins": joins, "plate_mm": plate, "bolts": f"{nb} x M{dia} 8.8", "force_kN": round(force_n / 1000, 1),
                                 "util": round(util, 2), "note": note})

    # ------------------------------------------------------------------ columns -> base plates + anchor bolts
    cols = []
    for n, (lo, hi) in boxes.items():
        if n.startswith("RK-C"):
            cols.append((n, lo, hi, 1.0))
    for n, (lo, hi) in pmem.items():
        if "-C" in n and (n.startswith("SS-") or n.startswith("PL-")) and n in rows:
            cols.append((n, lo, hi, 2.0))
    for s in prj.supports:
        if s.mounting == "stanchion" and s.height > 150 and s.id in rows:
            sec = 125.0
            cols.append((s.id, (s.pos[0] - sec, s.pos[1] - sec, 0.0), (s.pos[0] + sec, s.pos[1] + sec, s.height), 2.0))
    for n, lo, hi, K in cols:
        r = rows.get(n)
        if r is None:
            continue
        N, Fh, H = r.get("N_n", r["load_kN"] * 1000), r.get("Fh_n", 0.005 * r["load_kN"] * 1000), r["length_mm"]
        e = r.get("e_mm", 50.0)
        M = Fh * H / (1.0 if K >= 2.0 else 4.0) + N * e
        bp = base_plate(r["section"], N, Fh, M, std, h_geo=max(hi[0] - lo[0], hi[1] - lo[1]))
        cx, cy = (lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2
        add_plate(f"BP-{n}", (cx - bp["L"] / 2, cy - bp["B"] / 2, -bp["t"]), (cx + bp["L"] / 2, cy + bp["B"] / 2, 0.0), "base plate")
        add_bolts(cx, cy, -bp["t"] - std.base_plate_grout_mm - bp["embed"] / 2 + 1.2 * bp["d"] / 2, 2, ([(sx * (bp["L"] / 2 - 50.0), sy * (bp["B"] / 2 - 50.0)) for sx in (-1, 1) for sy in (-1, 1)]
                                                                                                    + [(0.0, sy * (bp["B"] / 2 - 50.0)) for sy in (-1, 1)][: max(0, bp["nb"] - 4)]
                                                                                                    + [(sx * (bp["L"] / 2 - 50.0), 0.0) for sx in (-1, 1)][: max(0, bp["nb"] - 6)]),
                  bp["d"], bp["embed"] + bp["t"] + std.base_plate_grout_mm + 1.2 * bp["d"], f"AB-{n}")
        conn("base plate", n, "column to foundation", f"{bp['L']:.0f}x{bp['B']:.0f}x{bp['t']:.0f}", bp["nb"], bp["d"], N, max(bp["util_bear"], bp["util_bolt"]),
             f"anchors embed {bp['embed']:.0f} mm; bearing {bp['util_bear']:.2f}, bolts {bp['util_bolt']:.2f}; grout {std.base_plate_grout_mm:.0f} mm; foundation by others")
        d.setdefault("base_plates", []).append({"member": n, **{k: v for k, v in bp.items()}, "N_kN": round(N / 1000, 1), "section": r["section"]})

    # ------------------------------------------------------------------ pipe rack: stringers, bracing, beam end plates
    rk = prj.rack
    if rk.active:
        tz = rackmod.tier_z(prj)
        nb = int(round((rk.x1 - rk.x0) / rk.bay))
        ya, yb = rk.y_center - rk.width / 2, rk.y_center + rk.width / 2
        top = tz[-1] - rackmod.BEAM_TOP_BELOW
        xs = [rk.x0 + k * rk.bay for k in range(nb + 1)]
        # stringers
        for t, z in enumerate(tz):
            zt = z - rackmod.BEAM_TOP_BELOW
            for k in range(nb):
                for side, y in (("S", ya), ("N", yb)):
                    mid = None
                    for yc in (y, y - 225.0 if side == "S" else y + 225.0):              # inner (under the beams) first, then the outer column face
                        bx = _box((xs[k] + 150.0, yc - STR_W / 2, zt - 300.0 - STR_D), (xs[k + 1] - 150.0, yc + STR_W / 2, zt - 300.0))
                        if not any(_ov(bx, o) for o in obst):
                            mid = bx
                            break
                    if mid is None:
                        d["notes"].append(f"rack stringer bay {k} tier {t + 1} side {side}: no clear position")
                        continue
                    sid = f"RK-S{k:02d}T{t + 1}{side}"
                    d["members"].append({"id": sid, "lo": list(mid[0]), "hi": list(mid[1]), "kind": "rack stringer", "section": "IPE 160"})
                    for xe, sg in ((mid[0][0], 1), (mid[1][0], -1)):                    # cleats to the columns: 2 bolts each end
                        yc = (mid[0][1] + mid[1][1]) / 2
                        add_plate(f"{sid}-CL{'AB'[sg < 0]}", (xe - 6, yc - 50.0, mid[0][2] + 30), (xe + 6, yc + 50.0, mid[1][2] - 30), "stringer cleat")
                        add_bolts(xe, yc, mid[0][2] + STR_D / 2, 0, [(-30.0, 0.0), (30.0, 0.0)], 16, 60.0, f"BT-{sid}")
                    conn("stringer cleat", sid, f"column line {side}, bay {k}", "100x2x12", 2, 16, 15000.0, 15000.0 / (2 * _bolt_cap(16, std)[0]), "tie / carries the added intermediate beams")
        # beam end plates (cross beams)
        for t, z in enumerate(tz):
            zt = z - rackmod.BEAM_TOP_BELOW
            for k, x in enumerate(xs):
                r = rows.get(f"RK-B{k:02d}T{t + 1}")
                if r is None:
                    continue
                for side, y, sg in (("S", ya, 1), ("N", yb, -1)):
                    V = r.get("RA_n" if side == "S" else "RB_n", 20000.0)
                    nbo, dia, u = shear_bolts(V, std, min_n=4)
                    h = sd.depth(r["section"]) if r["section"] != "NONE" else 300.0
                    yface = y + sg * 150.0
                    add_plate(f"RK-B{k:02d}T{t + 1}{side}-EP", (x - 70, yface - 6, zt - 270), (x + 70, yface + 6, zt - 30), "end plate")
                    rowsb = nbo // 2
                    add_bolts(x, yface, zt - 150.0, 1, [(sx * 45.0, (i - (rowsb - 1) / 2) * 70.0) for sx in (-1, 1) for i in range(rowsb)], dia, 70.0, f"BT-RK-B{k:02d}T{t + 1}{side}")
                    conn("beam end plate", f"RK-B{k:02d}T{t + 1}", f"column RK-C{k:02d}{side}", f"140x240x12", nbo, dia, V, u, "bolted end plate, S275")
        for n_, (bx, bz) in enumerate(rk.extra_beams):
            r = rows.get(f"RK-X{n_ + 1:02d}T{tz.index(bz) + 1 if bz in tz else 0}")
            if r is not None:
                for side in ("A", "B"):
                    V = r.get("RA_n" if side == "A" else "RB_n", 10000.0)
                    nbo, dia, u = shear_bolts(V, std, min_n=4)
                    conn("beam end plate", r["member"], "rack stringer", "140x240x12", nbo, dia, V, u, "added intermediate beam: cleat to stringer")
        # vertical bracing
        Vtot = sum(r.get("load_kN", 0.0) * 1000 for r in rows.values() if r["kind"] == "rack beam")
        Lat = sum(s.lateral_n for s in prj.supports if s.mounting == "rack_beam")
        Htot = std.brace_notional_fraction * Vtot + Lat
        targets = sorted({0, nb - 1} | {k for k in range(0, nb, max(1, int(std.brace_every_bays)))})
        planes = []
        for side, y in (("S", ya), ("N", yb)):
            used = set()
            for kt in targets:
                for off in (0, 1, -1, 2, -2, 3, -3):
                    k = kt + off
                    if not (0 <= k < nb) or k in used:
                        continue
                    a1, b1 = (xs[k] + 150.0, y, 300.0), (xs[k + 1] - 150.0, y, top)
                    a2, b2 = (xs[k + 1] - 150.0, y, 300.0), (xs[k] + 150.0, y, top)
                    ob = obst
                    if _clear_seg(a1, b1, 100.0, ob) and _clear_seg(a2, b2, 100.0, ob):
                        used.add(k)
                        planes.append((side, k, (a1, b1), (a2, b2)))
                        break
                else:
                    d["notes"].append(f"rack bracing: no clear bay near bay {kt} on side {side}")
        if planes:
            Hp = Htot / len(planes)
            for side, k, d1, d2 in planes:
                Ld = math.dist(*d1)
                T = Hp * Ld / (rk.bay - 300.0)
                sec, u, leg = angle_for(T, Ld, std, 0.5)                              # X pair joined at the crossing: half length out of plane
                cx_ = [(d1[0][q] + d1[1][q]) / 2 for q in range(3)]
                add_plate(f"RK-BR{k:02d}{side}-XP", (cx_[0] - 90, cx_[1] - 6, cx_[2] - 90), (cx_[0] + 90, cx_[1] + 6, cx_[2] + 90), "gusset")
                add_bolts(cx_[0], cx_[1], cx_[2], 1, [(-40.0, -40.0), (40.0, 40.0)], 16, 40.0, f"BT-RK-BR{k:02d}{side}X")
                for j, (a, b) in enumerate((d1, d2)):
                    bid = f"RK-BR{k:02d}{side}{'AB'[j]}"
                    d["braces"].append({"id": bid, "a": [round(v, 1) for v in a], "b": [round(v, 1) for v in b], "w": leg, "section": sec or "NONE", "kind": "rack vertical bracing",
                                        "force_kN": round(T / 1000, 1), "util": round(u, 2)})
                    for end in (a, b):
                        add_plate(f"{bid}-GP{len(d['plates'])}", (end[0] - 80, end[1] - 6, end[2] - 80), (end[0] + 80, end[1] + 6, end[2] + 80), "gusset")
                    nbo, dia, uu = shear_bolts(T, std, min_n=2)
                    conn("brace gusset", bid, f"columns RK-C{k:02d}{side}/RK-C{k + 1:02d}{side}", "160x160x10", nbo, dia, T, max(uu, u), f"{sec or 'NONE'} tension-only diagonal, both ends")
        # knee braces under the lowest tier (transverse stability)
        z0 = tz[0] - rackmod.BEAM_TOP_BELOW - 300.0
        for k, x in enumerate(xs):
            for side, y, sg in (("S", ya, 1), ("N", yb, -1)):
                a, b = (x, y + sg * 150.0, z0 - 700.0), (x, y + sg * (150.0 + 700.0), z0)
                if _clear_seg(a, b, 80.0, obst):
                    bid = f"RK-KN{k:02d}{side}"
                    sec, u, leg = angle_for(15000.0, math.dist(a, b), std)
                    d["braces"].append({"id": bid, "a": [round(v, 1) for v in a], "b": [round(v, 1) for v in b], "w": leg, "section": sec or "NONE", "kind": "rack knee brace", "force_kN": 15.0, "util": round(u, 2)})
                    nbo, dia, uu = shear_bolts(15000.0, std, min_n=2)
                    conn("brace gusset", bid, f"beam RK-B{k:02d}T1 / column RK-C{k:02d}{side}", "160x160x10", nbo, dia, 15000.0, max(uu, u), "knee brace 15 kN (placeholder transverse frame action)")

    # ------------------------------------------------------------------ support steel: knee braces, struts
    for fr in prj.support_steel:
        beams = fr["beams"]
        cols_ = fr["columns"]
        F = max(sum(l[2] for l in fr["loads"]), 2000.0)
        if fr["kind"] == "goalpost":
            b = beams[0]
            ax = 0 if (b["hi"][0] - b["lo"][0]) > (b["hi"][1] - b["lo"][1]) else 1
            zb = b["lo"][2]
            for ci, c in enumerate(cols_):
                inner = c["hi"][ax] if c["hi"][ax] <= b["lo"][ax] + 1 else c["lo"][ax]
                sgn = 1.0 if c["hi"][ax] <= b["lo"][ax] + 1 else -1.0
                oth = 1 - ax
                cy = (c["lo"][oth] + c["hi"][oth]) / 2
                leg = min(600.0, fr["span_mm"] / 4)
                pa, pb = [0, 0, zb - leg], [0, 0, zb]
                pa[ax], pa[oth] = inner, cy
                pb[ax], pb[oth] = inner + sgn * leg, cy
                if _clear_seg(tuple(pa), tuple(pb), 80.0, obst):
                    sec, u, w = angle_for(F, math.dist(pa, pb), std)
                    bid = f"{fr['id']}-KN{ci + 1}"
                    d["braces"].append({"id": bid, "a": pa, "b": pb, "w": w, "section": sec or "NONE", "kind": "support knee brace", "force_kN": round(F / 1000, 1), "util": round(u, 2)})
                    nbo, dia, uu = shear_bolts(F, std, min_n=2)
                    conn("brace gusset", bid, f"{fr['id']} column / beam", "160x160x10", nbo, dia, F, max(uu, u), "knee brace")
            for ci, c in enumerate(cols_):                                           # beam end plates
                R = rows.get(b["id"], {}).get("RA_n" if ci == 0 else "RB_n", 5000.0)
                nbo, dia, u = shear_bolts(R, std, min_n=4)
                add_plate(f"{b['id']}-EP{ci + 1}", (c["lo"][0] + 0, c["lo"][1] + 0, b["lo"][2] + 20), (c["lo"][0] + 12, c["lo"][1] + 12, b["hi"][2] - 20), "end plate")
                conn("beam end plate", b["id"], f"column {c['id']}", "140x200x12", nbo, dia, R, u, "bolted end plate")
        elif fr["kind"] in ("cantilever", "bracket"):
            c = cols_[0]
            for b in beams:
                ax = 0 if (b["hi"][0] - b["lo"][0]) > (b["hi"][1] - b["lo"][1]) else 1
                oth = 1 - ax
                cy = (b["lo"][oth] + b["hi"][oth]) / 2
                away = b["lo"][ax] if abs(b["lo"][ax] - c["hi"][ax]) < 5 or abs(b["lo"][ax] - c["lo"][ax]) < 5 else b["hi"][ax]
                tip = b["hi"][ax] if away == b["lo"][ax] else b["lo"][ax]
                sg = 1.0 if tip > away else -1.0
                leg = min(500.0, abs(tip - away) * 0.8)
                if leg < 250.0:
                    continue
                pa, pb = [0, 0, b["lo"][2] - leg], [0, 0, b["lo"][2]]
                pa[ax], pa[oth] = away, cy
                pb[ax], pb[oth] = away + sg * leg, cy
                if _clear_seg(tuple(pa), tuple(pb), 80.0, obst):
                    sec, u, w = angle_for(F, math.dist(pa, pb), std)
                    bid = f"{b['id']}-ST"
                    d["braces"].append({"id": bid, "a": pa, "b": pb, "w": w, "section": sec or "NONE", "kind": "support strut", "force_kN": round(F / 1000, 1), "util": round(u, 2)})
                    nbo, dia, uu = shear_bolts(F, std, min_n=2)
                    conn("brace gusset", bid, f"{fr['id']} column / arm", "160x160x10", nbo, dia, F, max(uu, u), "strut under the arm")
            for b in beams:
                R = rows.get(b["id"], {}).get("RA_n", 5000.0)
                nbo, dia, u = shear_bolts(R, std, min_n=4)
                conn("beam end plate", b["id"], f"column {c['id']}", "140x200x12", nbo, dia, R, u, "bolted arm connection")

    # ------------------------------------------------------------------ short brackets from an added rack beam to a support that sits beside it
    for s in prj.supports:
        if s.mounting == "rack_beam" and "BRACKET from the adjacent added rack beam" in s.note and rk.active:
            bx = min((e for e in rk.extra_beams if abs(e[1] - s.pos[2]) < 1.0), key=lambda e: abs(e[0] - s.pos[0]), default=None)
            if bx is None:
                continue
            ln = next((l for l in prj.lines if l.id == s.line), None)
            hw = max(110.0, (prj.dims(ln).r if ln else 60.0) * 1.15)
            ztop = s.pos[2] - rackmod.BEAM_TOP_BELOW
            x_a, x_b = (bx[0] + 100.0, s.pos[0] + hw) if s.pos[0] > bx[0] else (s.pos[0] - hw, bx[0] - 100.0)
            d["members"].append({"id": f"{s.id}-BRK", "lo": [x_a, s.pos[1] - 60.0, ztop - 150.0], "hi": [x_b, s.pos[1] + 60.0, ztop], "kind": "support bracket", "section": "IPE 100"})
            conn("beam end plate", f"{s.id}-BRK", "added rack beam", "100x150x12", 4, 16, max(s.load_op_n, s.load_hydro_n), max(s.load_op_n, s.load_hydro_n) / (4 * _bolt_cap(16, std)[0]),
                 f"bracket outstand {abs(s.pos[0] - bx[0]):.0f} mm from the beam axis")

    # ------------------------------------------------------------------ platforms: framing under the deck, bracing between columns
    for p in prj.platforms:
        (x0, y0, z0), (x1, y1, z1) = p["deck"]
        r = rows.get(f"{p['id']}-DECK")
        sect = r["section"] if r else "IPE 140"
        zt = z0
        zb_ = zt - 200.0
        per = [("PB1", (x0, y0, zb_), (x1, y0 + 100.0, zt)), ("PB2", (x0, y1 - 100.0, zb_), (x1, y1, zt)), ("PB3", (x0, y0 + 100.0, zb_), (x0 + 100.0, y1 - 100.0, zt)),
               ("PB4", (x1 - 100.0, y0 + 100.0, zb_), (x1, y1 - 100.0, zt))]
        for nme, lo, hi in per:
            d["members"].append({"id": f"{p['id']}-{nme}", "lo": list(lo), "hi": list(hi), "kind": "platform framing", "section": sect})
        longx = (x1 - x0) >= (y1 - y0)
        spacing = 1000.0
        L = (x1 - x0) if longx else (y1 - y0)
        nj = max(1, int(math.ceil(L / spacing)) - 1)
        for j in range(1, nj + 1):
            t_ = j / (nj + 1)
            if longx:
                xj = x0 + (x1 - x0) * t_
                lo, hi = (xj - 50.0, y0 + 100.0, zb_), (xj + 50.0, y1 - 100.0, zt)
            else:
                yj = y0 + (y1 - y0) * t_
                lo, hi = (x0 + 100.0, yj - 50.0, zb_), (x1 - 100.0, yj + 50.0, zt)
            d["members"].append({"id": f"{p['id']}-J{j:02d}", "lo": list(lo), "hi": list(hi), "kind": "platform framing", "section": sect})
        cs = p.get("columns", [])
        if cs and z0 >= 2500.0:
            F = std.platform_horizontal_kn * 1000.0 / 2
            faces = [("y0", cs[0], cs[1]), ("x1", cs[1], cs[2]), ("y1", cs[3], cs[2]), ("x0", cs[0], cs[3])]
            acc = p["access"]
            abox = (tuple(acc["lo"]), tuple(acc["hi"]))
            for fn, ca, cb in faces:
                ac = [(ca["lo"][k] + ca["hi"][k]) / 2 for k in range(2)]
                bc = [(cb["lo"][k] + cb["hi"][k]) / 2 for k in range(2)]
                zt_ = z0 - 20.0
                d1 = ((ac[0], ac[1], 300.0), (bc[0], bc[1], zt_))
                d2 = ((bc[0], bc[1], 300.0), (ac[0], ac[1], zt_))
                mid = ((ac[0] + bc[0]) / 2, (ac[1] + bc[1]) / 2)
                probe = _box((min(ac[0], bc[0]) - 60, min(ac[1], bc[1]) - 60, 0.0), (max(ac[0], bc[0]) + 60, max(ac[1], bc[1]) + 60, zt_))
                if _ov(probe, abox) or not (_clear_seg(*d1, 90.0, obst) and _clear_seg(*d2, 90.0, obst)):
                    continue
                for j, (a, b) in enumerate((d1, d2)):
                    sec, u, w = angle_for(F * math.dist(a, b) / max(math.dist(ac, bc), 1.0), math.dist(a, b), std, 0.5)
                    bid = f"{p['id']}-BR{fn}{'AB'[j]}"
                    d["braces"].append({"id": bid, "a": [round(v, 1) for v in a], "b": [round(v, 1) for v in b], "w": w, "section": sec or "NONE", "kind": "platform bracing",
                                        "force_kN": round(F / 1000, 1), "util": round(u, 2)})
                    nbo, dia, uu = shear_bolts(F, std, min_n=2)
                    conn("brace gusset", bid, f"{p['id']} columns", "160x160x10", nbo, dia, F, max(uu, u), "X-bracing, tension-only")

    # ------------------------------------------------------------------ pipe shoes: U-bolts, guide plates, anchor stops (rests / guides / anchors)
    from .supports import _dseg
    byl = {l.id: l for l in prj.lines}
    for s in prj.supports:
        if s.kind not in ("rest", "guide", "anchor"):
            continue
        ln = byl.get(s.line)
        rt = routes.get(s.line)
        if ln is None or rt is None or rt.status != "routed":
            continue
        best = min(zip(rt.points, rt.points[1:]), key=lambda ab: _dseg(s.pos, ab[0], ab[1]))
        dv = [best[1][k] - best[0][k] for k in range(3)]
        if abs(dv[2]) > max(abs(dv[0]), abs(dv[1])):
            continue                                                       # riser: clamped, no shoe
        dm = prj.dims(ln)
        r, rc = dm.r, dm.rc
        axx = abs(dv[0]) >= abs(dv[1])                                      # pipe runs along x?
        hw = max(110.0, r * 1.15)
        zb = s.pos[2] - rc - 100.0                                          # shoe underside (= support steel top)
        udia = 12 if ln.nps <= 6 else 16 if ln.nps <= 12 else 20
        ulen = 100.0 + rc + 0.6 * r
        off = (0.0, rc + udia) if axx else (rc + udia, 0.0)                  # U-bolt legs either side of the pipe, across the shoe
        add_bolts(s.pos[0], s.pos[1], zb + ulen / 2, 2, [(-off[0], -off[1]), (off[0], off[1])], udia, ulen, f"BT-{s.id}-UB")
        add_plate(f"{s.id}-SH", (s.pos[0] - hw, s.pos[1] - hw, zb), (s.pos[0] + hw, s.pos[1] + hw, zb + 12.0), "pipe shoe plate")
        F_ub = max(s.lateral_n, 0.1 * max(s.load_op_n, s.load_hydro_n))
        conn("pipe shoe U-bolt", s.id, f"{s.line} / support steel", "shoe plate 12 mm", 2, udia, F_ub, F_ub / (2 * _bolt_cap(max(udia, 16), std)[0]),
             f"U-bolt M{udia} x 2 restrains uplift / lateral slip" if s.kind == "rest" else f"U-bolt M{udia} x 2 + guide plates")
        gap = 3.0
        if s.kind == "guide":                                               # two guide plates along the pipe axis, either side of the shoe, welded to the steel
            for q, sg in enumerate((-1, 1)):
                if axx:
                    lo, hi = (s.pos[0] - 100.0, s.pos[1] + sg * (hw + gap) - (0 if sg > 0 else 10.0), zb), (s.pos[0] + 100.0, s.pos[1] + sg * (hw + gap) + (10.0 if sg > 0 else 0), zb + 50.0)
                else:
                    lo, hi = (s.pos[0] + sg * (hw + gap) - (0 if sg > 0 else 10.0), s.pos[1] - 100.0, zb), (s.pos[0] + sg * (hw + gap) + (10.0 if sg > 0 else 0), s.pos[1] + 100.0, zb + 50.0)
                add_plate(f"{s.id}-GP{q + 1}", lo, hi, "guide plate")
            conn("guide plate", s.id, "shoe / support steel", "2 x 200x50x10", 2, 12, s.lateral_n, s.lateral_n / (2 * _bolt_cap(16, std)[0]), "welded stops, 3 mm gap each side")
        if s.kind == "anchor":                                              # stop plates at both ends of the shoe (anchor = no axial or lateral movement)
            for q, sg in enumerate((-1, 1)):
                if axx:
                    lo, hi = (s.pos[0] + sg * (hw + gap) - (0 if sg > 0 else 10.0), s.pos[1] - hw, zb), (s.pos[0] + sg * (hw + gap) + (10.0 if sg > 0 else 0), s.pos[1] + hw, zb + 60.0)
                else:
                    lo, hi = (s.pos[0] - hw, s.pos[1] + sg * (hw + gap) - (0 if sg > 0 else 10.0), zb), (s.pos[0] + hw, s.pos[1] + sg * (hw + gap) + (10.0 if sg > 0 else 0), zb + 60.0)
                add_plate(f"{s.id}-ST{q + 1}", lo, hi, "anchor stop")
            conn("anchor stop", s.id, "shoe / support steel", "2 x 300x60x10", 4, 16, s.lateral_n, s.lateral_n / (4 * _bolt_cap(16, std)[0]), "welded stops, no gap")

    # ------------------------------------------------------------------ chainwheel valves: a chain drop that really clears pipes, steel and equipment
    allsol = list(obst) + list(boxes.values()) + list(pmem.values()) + [(tuple(m["lo"]), tuple(m["hi"])) for m in d["members"]]
    for c in prj.chainwheels:
        ln = byl.get(c["line"])
        if ln is None:
            continue
        r = prj.dims(ln).rc
        p = c["pos"]
        hz = p[2] + 250.0 + 35.0 * ln.nps
        hwc = max(160.0, r * 2.2)
        floor = 1000.0
        chosen = None
        for dist in (hwc * 0.9, hwc * 0.9 + 300.0, hwc * 0.9 + 600.0, hwc * 0.9 + 900.0):      # the first is the rim itself, the others use a chain guide bracket
            for dx, dy in ((0, 1), (0, -1), (1, 0), (-1, 0)):
                sx, sy = p[0] + dx * dist, p[1] + dy * dist
                strand = ((sx - 40.0, sy - 40.0, floor), (sx + 40.0, sy + 40.0, hz - hwc * 0.3))
                if not any(_ov(strand, o, 30.0) for o in allsol):
                    chosen = (dx, dy, dist)
                    break
            if chosen:
                break
        c["chain"] = {"dir": list(chosen[:2]) if chosen else [0, 1], "offset_mm": round(chosen[2]) if chosen else round(hwc * 0.9), "guide_mm": round(max(0.0, chosen[2] - hwc * 0.9)) if chosen else 0, "length_mm": round(hz - hwc * 0.3 - floor), "ok": chosen is not None, "wheel_dia_mm": round(2 * hwc), "wheel_el": round(hz)}
        if chosen is None:
            d["notes"].append(f"chainwheel on {c['line']} {c['valve']}: no clear chain drop to 1.0 m above grade (pipes / steel / equipment in the way) - move the valve or add a platform")

    # ------------------------------------------------------------------ schedule rows (mass) + summary
    for b in d["braces"]:
        L = math.dist(b["a"], b["b"])
        sec = next((a for a in ANGLES if a[0] == b["section"]), None)
        b["mass_kg"] = round((sec[1] * 0.785 if sec else 0.0) * L / 1000.0, 1)
        b["length_mm"] = round(L)
    for m in d["members"]:
        L = max(m["hi"][k] - m["lo"][k] for k in range(3))
        m["length_mm"] = round(L)
        m["mass_kg"] = round(sd.mass_per_m(m["section"]) * L / 1000.0, 1)
    d["plate_mass_kg"] = round(mass["plates"], 1)
    d["bolt_counts"] = {}
    for bl in d["bolts"]:
        d["bolt_counts"][bl["d"]] = d["bolt_counts"].get(bl["d"], 0) + 1


def members(prj: Project) -> list[tuple[str, tuple, tuple]]:
    """Detail steel boxes: stringers, platform framing, plates."""
    sdl = getattr(prj, "steel_detail", None) or {}
    out = [(m["id"], tuple(m["lo"]), tuple(m["hi"])) for m in sdl.get("members", [])]
    out += [(p["id"], tuple(p["lo"]), tuple(p["hi"])) for p in sdl.get("plates", [])]
    return out


def check(prj: Project, routes: dict, std) -> list[QCItem]:
    items = []
    d = getattr(prj, "steel_detail", None) or {}

    def add(check_, sev, subj, msg, at=None):
        items.append(QCItem(check=check_, severity=sev, subject=subj, message=msg, at=at, key=f"{check_}|{subj}|{msg}"))
    for b in d.get("braces", []):
        if b["section"] == "NONE":
            add("steel_detail", "error", b["id"], f"brace {b['id']}: no listed angle carries {b['force_kN']} kN over {b['length_mm'] / 1000:.1f} m (tension-only, slenderness limit {std.brace_slenderness_limit:g})")
    for c in d.get("connections", []):
        if c["util"] > 1.0 + 1e-9:
            add("steel_detail", "error", c["member"], f"{c['kind']} of {c['member']}: utilisation {c['util']:.2f} > 1 ({c['bolts']}, {c['force_kN']} kN)")
    for n in d.get("notes", []):
        add("steel_detail", "warning", "steel detail", n)
    eq = [e.box() for e in prj.equipment]
    for pl in d.get("plates", []):
        if pl["kind"] == "base plate" and any(_ov((tuple(pl["lo"]), tuple(pl["hi"])), b) for b in eq):
            add("steel_detail", "warning", pl["id"], f"base plate {pl['id']} overlaps equipment")
    return items
