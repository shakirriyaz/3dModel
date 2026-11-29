"""Dimensions and schedules for the general arrangement sheets.

Plan view:      overall X and Y dimensions, a chain of equipment-centre distances along X and along Y (datum = south-west corner of the drawing extent),
                equipment coordinate table (tag, X, Y, base EL, top EL) in a strip at the right.
Elevation views: overall length, a vertical chain of the main elevations (grade, equipment bases / tops, rack tiers) and EL labels on the longest horizontal run of every line.
All values are millimetres from the plant datum (coordinates are the model's own); dimension text is skipped where it would not fit, never overlapped."""
from __future__ import annotations
import math
from .. import rack as rackmod


def _fmt(v: float) -> str:
    return f"{v:,.0f}".replace(",", " ")


def dim_linear(sh, std, a, b, off, text, side=1, color="black"):
    """Dimension between paper points a and b, the dimension line offset perpendicular by `off` (paper mm, sign = side)."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    L = math.hypot(dx, dy)
    if L < 0.8:
        return
    ux, uy = dx / L, dy / L
    nx, ny = -uy * side, ux * side
    a2, b2 = (a[0] + nx * off, a[1] + ny * off), (b[0] + nx * off, b[1] + ny * off)
    for p, q in ((a, a2), (b, b2)):
        e = (q[0] + nx * 1.5, q[1] + ny * 1.5)
        sh.line([(p[0] + nx * 1.0, p[1] + ny * 1.0), e], std.w_thin * 0.7, color, layer="DIM")
    sh.line([a2, b2], std.w_thin, color, layer="DIM")
    size = min(2.2, L / 3.0)
    sh.arrow(b2, a2, size, std.w_thin, color)
    sh.arrow(a2, b2, size, std.w_thin, color)
    w = len(text) * std.dim_h * 0.55
    if w < L - 2 * size:
        ang = math.degrees(math.atan2(dy, dx))
        flip = ang > 90 or ang < -90
        if flip:
            ang += 180 if ang < 0 else -180
        m = ((a2[0] + b2[0]) / 2, (a2[1] + b2[1]) / 2)
        t_off = 0.9
        tx, ty = m[0] + nx * t_off * (-1 if flip else 1), m[1] + ny * t_off * (-1 if flip else 1)
        sh.text(tx, ty, text, std.dim_h, rot=ang, anchor="c", color=color, layer="DIM")


def _unique_sorted(vals, tol):
    out = []
    for v in sorted(vals):
        if not out or v - out[-1] > tol:
            out.append(v)
    return out


def draw_plan(sh, prj, routes, std, T, ia, ib, lo, hi, area, scale):
    """Dimensions of the plan view. Returns the equipment table rows (tag, x, y, base, top)."""
    x0, y0 = lo[0], lo[1]
    cx = _unique_sorted([(e.box()[0][0] + e.box()[1][0]) / 2 for e in prj.equipment], 1.0)
    cy = _unique_sorted([(e.box()[0][1] + e.box()[1][1]) / 2 for e in prj.equipment], 1.0)
    base_y = T((lo[0], lo[1], 0))[1] if False else T([lo[0], lo[1], 0])[1]
    # chain along X below the drawing
    row_y = area[1] + 6
    pts = [lo[0]] + cx + [hi[0]]
    pts = _unique_sorted(pts, 1.0)
    for a, b in zip(pts, pts[1:]):
        dim_linear(sh, std, (T([a, lo[1], 0])[0], T([a, lo[1], 0])[1]), (T([b, lo[1], 0])[0], T([b, lo[1], 0])[1]), 14.0, _fmt(b - a), side=-1)
    dim_linear(sh, std, T([lo[0], lo[1], 0]), T([hi[0], lo[1], 0]), 23.0, _fmt(hi[0] - lo[0]), side=-1)
    # chain along Y at the left
    pts = _unique_sorted([lo[1]] + cy + [hi[1]], 1.0)
    for a, b in zip(pts, pts[1:]):
        dim_linear(sh, std, T([lo[0], a, 0]), T([lo[0], b, 0]), 14.0, _fmt(b - a), side=1)
    dim_linear(sh, std, T([lo[0], lo[1], 0]), T([lo[0], hi[1], 0]), 23.0, _fmt(hi[1] - lo[1]), side=1)
    rows = []
    for e in prj.equipment:
        a, b = e.box()
        rows.append((e.id, (a[0] + b[0]) / 2, (a[1] + b[1]) / 2, a[2], b[2]))
    return rows


def draw_elevation(sh, prj, routes, std, T, ia, ib, lo, hi, area, scale):
    levels = {0.0}
    for e in prj.equipment:
        a, b = e.box()
        levels.add(round(a[2], 0))
        levels.add(round(b[2], 0))
    if rackmod.wanted(prj) and prj.rack.active:
        levels |= {round(z, 0) for z in rackmod.tier_z(prj)}
    lv = _unique_sorted(levels, 1.0)
    px = lambda z: T([lo[0] if ia == 0 else lo[0], 0, z] if ib == 2 else [0, 0, z])
    x_left = T([lo[0], lo[1], 0])[0] if ia == 0 else T([lo[0], 0, 0])[0]
    for a, b in zip(lv, lv[1:]):
        pa = (x_left, T_z(T, ia, ib, lo[0], a)[1])
        pb = (x_left, T_z(T, ia, ib, lo[0], b)[1])
        dim_linear(sh, std, pa, pb, 14.0, _fmt(b - a), side=1)
    # overall length at the bottom
    pa, pb = T_z(T, ia, ib, lo[0], 0.0), T_z(T, ia, ib, hi[0], 0.0)
    dim_linear(sh, std, pa, pb, 16.0, _fmt(hi[0] - lo[0]), side=-1)
    # EL on the longest horizontal run of each line, staggered so labels do not overlap
    used = []
    for lid, r in sorted(routes.items()):
        if r.status != "routed":
            continue
        best = None
        for a, b in zip(r.points, r.points[1:]):
            if abs(a[2] - b[2]) < 1e-6:
                L = math.dist(a, b)
                if best is None or L > best[0]:
                    best = (L, a, b)
        if best is None:
            continue
        _, a, b = best
        pa, pb = T(a), T(b)
        x = max(pa[0], pb[0]) + 1.0
        y = pa[1]
        txt = f"EL {_fmt(a[2])}"
        w = len(txt) * std.dim_h * 0.5
        if any(abs(u[1] - y) < std.dim_h * 1.1 and abs(u[0] - x) < w + u[2] for u in used):
            continue
        used.append((x, y, w))
        sh.text(x, y + 0.4, txt, std.dim_h * 0.8, color="blue", layer="DIM")


def T_z(T, ia, ib, a, z):
    p = [0.0, 0.0, 0.0]
    p[ia] = a
    p[ib] = z
    return T(p)


def equipment_table(sh, std, x, y_top, rows, max_rows=None):
    """Coordinate table, top-left at (x, y_top) in paper mm. Returns the number of rows drawn."""
    h = 3.4
    cols = [("TAG", 24), ("X", 17), ("Y", 17), ("BASE EL", 17), ("TOP EL", 17)]
    w = sum(c[1] for c in cols)
    n = len(rows) if max_rows is None else min(len(rows), max_rows)
    sh.text(x, y_top + 2.0, "EQUIPMENT COORDINATES (mm)", std.text_h * 0.9, bold=True)
    yy = y_top
    sh.rect(x, yy - h, w, h, std.w_thin, None, "black", "TABLE")
    cx = x
    for name, cw in cols:
        sh.text(cx + 1.0, yy - h + 1.0, name, std.dim_h * 0.9, bold=True)
        cx += cw
    for r in sorted(rows)[:n]:
        yy -= h
        sh.rect(x, yy - h, w, h, std.w_thin * 0.7, None, "black", "TABLE")
        cx = x
        for val, (_, cw) in zip((r[0][-14:], _fmt(r[1]), _fmt(r[2]), _fmt(r[3]), _fmt(r[4])), cols):
            sh.text(cx + 1.0, yy - h + 1.0, val, std.dim_h * 0.85)
            cx += cw
    if n < len(rows):
        sh.text(x, yy - h - 3.5, f"... {len(rows) - n} more in equipment_schedule.csv", std.dim_h * 0.85, color="grey")
    return n
