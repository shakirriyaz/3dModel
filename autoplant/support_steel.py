"""Supporting steel for pipe supports that stand off grade (mounting 'needs_steel': above the stanchion limit, or on a vertical run).

Rule-based, clash-free, deterministic; sections come from `design.steel` (simplified hand-calc level, see there). Geometry is nominal (COL square columns,
BEAM_D deep beams); the schedule carries the section the loads need.

  horizontal pipe  -> goalpost frame: one column each side of the pipe (smallest clear offset per side, <= MAX_OFFSET, span <= MAX_SPAN) and a cross beam
                      whose top is RISE under the pipe bottom; the support shoe sits on the beam.
  vertical pipe    -> column beside the riser (smallest clear offset, any of the four sides) with a bracket arm to a clamp at the support elevation;
                      several supports on the same riser share the column.
Every candidate is tested against equipment, rack steel, platform steel, all pipe (with `MARGIN`) and steel already generated.  Nothing clear -> the support
keeps `needs_steel`, gets a note and a QC warning (it is never silently left hanging).
Not modelled: base plates and bolts, bracing, connections, foundations, the effect of the frame stiffness on the stress model (the supports there are rigid)."""
from __future__ import annotations
import math
from .model import Project
from . import rack as rackmod, pipework as pw
from .supports import _dseg

COL = 300.0
BEAM_D = 250.0
BEAM_W = 150.0
ARM = 200.0
RISE = 100.0           # beam top to pipe bottom = shoe height (same convention as the stanchions: h = z - r - 100)
TIP = 150.0            # a cantilever arm runs this far past the pipe axis so the whole shoe sits on it
MARGIN = 100.0
MAX_OFFSET = 3500.0
MAX_SPAN = 6000.0
STEP = 100.0


def _ov(a, b, m=0.0):
    """Overlap with clearance m in plan (the vertical clearance is zero: the steel top sits just under the pipe it carries)."""
    return all(a[0][k] < b[1][k] + (m if k < 2 else 0.0) and b[0][k] < a[1][k] + (m if k < 2 else 0.0) for k in range(3))


def _box(lo, hi):
    return (tuple(lo), tuple(hi))


def generate(prj: Project, routes: dict, std):
    from . import structure
    prj.support_steel = []
    for s in prj.supports:
        s.steel_member = ""
        s.note = " | ".join(p for p in s.note.split(" | ") if not p.startswith("SUPPORT STEEL"))
    todo = [s for s in prj.supports if s.mounting == "needs_steel"]
    if not todo:
        return
    solids = [e.box() for e in prj.equipment] + [(lo, hi) for _, lo, hi in rackmod.boxes(prj)] + [(lo, hi) for _, lo, hi in structure.members(prj)]
    segs = []
    for ln in prj.lines:
        rt = routes.get(ln.id)
        if rt is not None and rt.status == "routed":
            rc = prj.dims(ln).rc
            segs += [(ln.id, pw._seg_box(a, b, rc)) for a, b in zip(rt.points, rt.points[1:])]
    placed: list = []                                   # boxes of steel generated so far
    n_frame = 0
    by_riser: dict = {}
    byid = {l.id: l for l in prj.lines}

    def clear(box, m=MARGIN, own=None):
        return not any(_ov(box, b, m) for b in solids) and not any(_ov(box, b, m) for _, b in segs) and not any(_ov(box, b, 0.0) for b in placed)

    names = [(f"equipment {e.id}", e.box()) for e in prj.equipment] + [(n, (lo, hi)) for n, lo, hi in list(rackmod.boxes(prj)) + structure.members(prj)]

    def blockers(box):
        return sorted({n for n, b in names if _ov(box, b, MARGIN)} | {f"line {l}" for l, b in segs if _ov(box, b, MARGIN)})

    for s in sorted(todo, key=lambda s: (s.line, s.s)):
        ln = byid.get(s.line)
        rt = routes.get(s.line)
        if ln is None or rt is None:
            continue
        rc = prj.dims(ln).rc
        p = s.pos
        best, bd = None, 1e18
        for a, b in zip(rt.points, rt.points[1:]):
            d = _dseg(p, a, b)
            if d < bd:
                bd, best = d, (a, b)
        a, b = best
        dv = [b[i] - a[i] for i in range(3)]
        vertical = abs(dv[2]) > max(abs(dv[0]), abs(dv[1]))
        N = max(s.load_op_n, s.load_hydro_n)
        Fh = max(s.lateral_n, 0.005 * N)
        if vertical:
            key = (s.line, round(p[0]), round(p[1]))
            fr = by_riser.get(key)
            top = p[2] + ARM / 2
            if fr is not None:                                           # same riser: share the column, add an arm
                col = fr["columns"][0]
                trial = _box((col["lo"][0], col["lo"][1], col["hi"][2]), (col["hi"][0], col["hi"][1], top + 0.0)) if top > col["hi"][2] else None
                ax = fr["axis"]
                arm = _arm_box(col, p, ax, rc, p[2])
                if (trial is None or clear(trial)) and clear(arm, 0.0):
                    if trial is not None:
                        col["hi"] = (col["hi"][0], col["hi"][1], top)
                        placed.append(trial)
                    fr["beams"].append({"id": f"{fr['id']}-B{len(fr['beams']) + 1}", "lo": arm[0], "hi": arm[1]})
                    placed.append(arm)
                    fr["loads"].append((s.id, N, Fh, p[2]))
                    s.steel_member = fr["id"]
                    s.note = (s.note + " | " if s.note else "") + f"SUPPORT STEEL: bracket on {fr['id']}"
                    continue
            cands = sorted(((o, ax) for ax in ((1, 0), (-1, 0), (0, 1), (0, -1)) for o in _range(rc + 300.0, MAX_OFFSET)), key=lambda t: (t[0], t[1]))
            done = False
            for o, ax in cands:
                cx, cy = p[0] + ax[0] * o, p[1] + ax[1] * o
                cbox = _box((cx - COL / 2, cy - COL / 2, 0.0), (cx + COL / 2, cy + COL / 2, top))
                col = {"cx": cx, "cy": cy, "lo": cbox[0], "hi": cbox[1]}
                arm = _arm_box(col, p, ax, rc, p[2])
                if clear(cbox) and clear(arm, 0.0):
                    n_frame += 1
                    fid = f"SS-{n_frame:02d}"
                    fr = {"id": fid, "kind": "bracket", "axis": ax, "columns": [{"id": f"{fid}-C1", "cx": cx, "cy": cy, "lo": cbox[0], "hi": cbox[1]}],
                          "beams": [{"id": f"{fid}-B1", "lo": arm[0], "hi": arm[1]}], "loads": [(s.id, N, Fh, p[2])], "line": s.line, "arm_mm": o - COL / 2 - rc}
                    placed += [cbox, arm]
                    prj.support_steel.append(fr)
                    by_riser[key] = fr
                    s.steel_member = fid
                    s.note = (s.note + " | " if s.note else "") + f"SUPPORT STEEL: column {fid} with bracket {o - COL / 2 - rc:.0f} mm"
                    done = True
                    break
            if not done:
                s.note = (s.note + " | " if s.note else "") + "SUPPORT STEEL NOT PLACED: no clear column position beside the riser"
            continue
        # horizontal pipe: goalpost frame
        ax = (0, 1) if abs(dv[0]) >= abs(dv[1]) else (1, 0)             # perpendicular horizontal axis
        z_top = p[2] - rc - RISE
        offs = list(_range(rc + 300.0, MAX_OFFSET))
        okside = {}
        for sg in (-1, 1):
            okside[sg] = []
            for o in offs:
                cx, cy = p[0] + sg * ax[0] * o, p[1] + sg * ax[1] * o
                cb = _box((cx - COL / 2, cy - COL / 2, 0.0), (cx + COL / 2, cy + COL / 2, z_top))
                if clear(cb):
                    okside[sg].append((o, cb))
        pair = None
        for tot in sorted({a_[0] + b_[0] for a_ in okside[-1] for b_ in okside[1]}):
            if tot > MAX_SPAN:
                break
            for a_ in okside[-1]:
                b_ = next((c for c in okside[1] if abs(c[0] + a_[0] - tot) < 1e-6), None)
                if b_ is None:
                    continue
                lo = (p[0] - ax[0] * (a_[0] - COL / 2) - (BEAM_W / 2 if ax[0] == 0 else 0), p[1] - ax[1] * (a_[0] - COL / 2) - (BEAM_W / 2 if ax[1] == 0 else 0), z_top - BEAM_D)
                hi = (p[0] + ax[0] * (b_[0] - COL / 2) + (BEAM_W / 2 if ax[0] == 0 else 0), p[1] + ax[1] * (b_[0] - COL / 2) + (BEAM_W / 2 if ax[1] == 0 else 0), z_top)
                bx = _box(tuple(min(lo[k], hi[k]) for k in range(3)), tuple(max(lo[k], hi[k]) for k in range(3)))
                if clear(bx, 0.0):
                    pair = (a_, b_, bx)
                    break
            if pair:
                break
        if pair is None:
            # fallbacks: a pier straight under the pipe, then a single column beside the pipe with a cantilever arm
            from .design import steel as _sd
            opts = [("pier", 0.0, (0, 0))] + [("cantilever", o, (sg * ax[0], sg * ax[1])) for o in offs for sg in (-1, 1)]
            opts[1:] = sorted(opts[1:], key=lambda t: (t[1], t[2]))
            ua = (1, 0) if ax == (0, 1) else (0, 1)                       # along the pipe: a column off the pipe's end of reach, beam running under the pipe
            opts += sorted(((("cantilever", o, (sg * ua[0], sg * ua[1])) for o in offs for sg in (-1, 1))), key=lambda t: (t[1], t[2]))
            for kind, o, d in opts:
                if kind == "pier":
                    cx, cy = p[0], p[1]
                    arm_len = 0.0
                else:
                    cx, cy = p[0] + d[0] * o, p[1] + d[1] * o
                    arm_len = o - COL / 2
                cbox = _box((cx - COL / 2, cy - COL / 2, 0.0), (cx + COL / 2, cy + COL / 2, z_top))
                if not clear(cbox):
                    continue
                arm = None
                if kind == "cantilever":
                    lo = (min(cx, p[0]) - (BEAM_W / 2 if d[0] == 0 else 0), min(cy, p[1]) - (BEAM_W / 2 if d[1] == 0 else 0), z_top - BEAM_D)
                    hi = (max(cx, p[0]) + (BEAM_W / 2 if d[0] == 0 else 0), max(cy, p[1]) + (BEAM_W / 2 if d[1] == 0 else 0), z_top)
                    arm = _box((lo[0] + (COL / 2 * (1 if cx < p[0] else 0)) if d[0] else lo[0], lo[1] + (COL / 2 * (1 if cy < p[1] else 0)) if d[1] else lo[1], lo[2]),
                               (hi[0] - (COL / 2 * (1 if cx > p[0] else 0)) if d[0] else hi[0], hi[1] - (COL / 2 * (1 if cy > p[1] else 0)) if d[1] else hi[1], hi[2]))
                    arm = _box((arm[0][0] - (TIP if d[0] and cx > p[0] else 0.0), arm[0][1] - (TIP if d[1] and cy > p[1] else 0.0), arm[0][2]),
                               (arm[1][0] + (TIP if d[0] and cx < p[0] else 0.0), arm[1][1] + (TIP if d[1] and cy < p[1] else 0.0), arm[1][2]))
                    if not clear(arm, 0.0):
                        continue
                if _sd.design_column(N, Fh, z_top, 2.0, std, e=50.0 + arm_len)[0] is None:
                    continue
                n_frame += 1
                fid = f"SS-{n_frame:02d}"
                fr = {"id": fid, "kind": kind, "axis": ax, "line": s.line, "z_top": z_top, "arm_mm": arm_len,
                      "columns": [{"id": f"{fid}-C1", "lo": cbox[0], "hi": cbox[1]}], "beams": ([{"id": f"{fid}-B1", "lo": arm[0], "hi": arm[1]}] if arm else []),
                      "loads": [(s.id, N, Fh, p[2])]}
                placed += [cbox] + ([arm] if arm else [])
                prj.support_steel.append(fr)
                s.steel_member = fid
                s.note = (s.note + " | " if s.note else "") + f"SUPPORT STEEL: {kind} {fid}" + (f", arm {arm_len:.0f} mm" if arm else "")
                break
            else:
                why = blockers(_box((p[0] - COL / 2, p[1] - COL / 2, 0.0), (p[0] + COL / 2, p[1] + COL / 2, z_top)))
                s.note = (s.note + " | " if s.note else "") + "SUPPORT STEEL NOT PLACED: no clear or adequate column position near the pipe" + (f" (a pier under it is blocked by {', '.join(why[:3])})" if why else "")
            continue
        (oa, ca), (ob, cb), bx = pair
        n_frame += 1
        fid = f"SS-{n_frame:02d}"
        fr = {"id": fid, "kind": "goalpost", "axis": ax, "line": s.line, "span_mm": oa + ob, "z_top": z_top,
              "columns": [{"id": f"{fid}-C1", "lo": ca[0], "hi": ca[1]}, {"id": f"{fid}-C2", "lo": cb[0], "hi": cb[1]}],
              "beams": [{"id": f"{fid}-B1", "lo": bx[0], "hi": bx[1]}], "loads": [(s.id, N, Fh, p[2], oa)]}
        placed += [ca, cb, bx]
        prj.support_steel.append(fr)
        s.steel_member = fid
        s.note = (s.note + " | " if s.note else "") + f"SUPPORT STEEL: goalpost frame {fid}, span {oa + ob:.0f} mm"


def _range(a, b):
    x = a
    while x <= b:
        yield x
        x += STEP


def _arm_box(col, p, ax, rc, z):
    """Bracket arm from the column to the pipe surface (stops 20 mm short of it)."""
    cx, cy = col["cx"], col["cy"]
    ex, ey = p[0] + ax[0] * (rc + 20.0), p[1] + ax[1] * (rc + 20.0)
    cx, cy = cx - ax[0] * COL / 2, cy - ax[1] * COL / 2            # the arm starts at the column face
    hw = BEAM_W / 2
    lo = (min(cx, ex) - (hw if ax[0] == 0 else 0), min(cy, ey) - (hw if ax[1] == 0 else 0), z - ARM / 2)
    hi = (max(cx, ex) + (hw if ax[0] == 0 else 0), max(cy, ey) + (hw if ax[1] == 0 else 0), z + ARM / 2)
    return (lo, hi)
