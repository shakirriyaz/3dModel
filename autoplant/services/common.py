"""Shared geometry for the plant-services disciplines (instruments, electrical, cable trays, HVAC, underground)."""
from __future__ import annotations
import math
from ..model import Project
from .. import rack as rackmod, pipework as pw, structure, steel_detail

Box = tuple


def ov(a, b, m=0.0):
    return all(a[0][k] < b[1][k] + m and b[0][k] < a[1][k] + m for k in range(3))


def box(lo, hi):
    return (tuple(float(v) for v in lo), tuple(float(v) for v in hi))


class Space:
    """Everything a cable tray, duct, instrument or buried line must not hit: equipment, rack steel, platforms, support steel, detail steel, pipes."""

    def __init__(self, prj: Project, routes: dict, with_pipes: bool = True):
        self.items: list = []
        for e in prj.equipment:
            self.items.append((f"equipment {e.id}", e.box()))
        for n, lo, hi in list(rackmod.boxes(prj)) + structure.members(prj) + steel_detail.members(prj):
            self.items.append((n, (lo, hi)))
        if with_pipes:
            for ln in prj.lines:
                rt = routes.get(ln.id)
                if rt is not None and rt.status == "routed":
                    rc = prj.dims(ln).rc
                    for a, b in zip(rt.points, rt.points[1:]):
                        self.items.append((f"line {ln.id}", pw._seg_box(a, b, rc)))
        self.extra: list = []                       # boxes added by the disciplines themselves (building, trays, ducts ...)

    def add(self, name, b):
        self.extra.append((name, b))
        self._arr = None

    def _arrays(self):
        if getattr(self, "_arr", None) is None:
            import numpy as np
            allit = self.items + self.extra
            self._names = [n for n, _ in allit]
            self._lo = np.array([o[0] for _, o in allit], dtype=float).reshape(-1, 3)
            self._hi = np.array([o[1] for _, o in allit], dtype=float).reshape(-1, 3)
            self._arr = True
        return self._lo, self._hi

    def hits(self, b, margin=0.0, ignore=()):
        import numpy as np
        lo, hi = self._arrays()
        if not len(lo):
            return []
        m = (lo < np.array(b[1]) + margin).all(axis=1) & (np.array(b[0]) < hi + margin).all(axis=1)
        out = [self._names[i] for i in np.nonzero(m)[0]]
        return [n for n in out if n not in ignore] if ignore else out

    def clear(self, b, margin=0.0, ignore=()):
        return not self.hits(b, margin, ignore)


def seg_boxes(a, b, w, h):
    """Box around the straight (axis-parallel) segment a-b, w wide (across) and h high, centred on the segment."""
    lo = [min(a[k], b[k]) for k in range(3)]
    hi = [max(a[k], b[k]) for k in range(3)]
    for k in range(3):
        if abs(a[k] - b[k]) < 1e-6:
            half = (h / 2 if k == 2 else w / 2)
            lo[k] -= half
            hi[k] += half
    return box(lo, hi)


def plant_extent(prj: Project):
    lo = [min(e.box()[0][k] for e in prj.equipment) for k in range(2)]
    hi = [max(e.box()[1][k] for e in prj.equipment) for k in range(2)]
    if prj.rack.active:
        lo[0] = min(lo[0], prj.rack.x0)
        hi[0] = max(hi[0], prj.rack.x1)
        lo[1] = min(lo[1], prj.rack.y_center - prj.rack.width / 2)
        hi[1] = max(hi[1], prj.rack.y_center + prj.rack.width / 2)
    return lo, hi


def manhattan(a, b, first="x"):
    """Two-leg orthogonal path in plan between a and b (z kept constant at a[2])."""
    pts = [tuple(a)]
    mid = (b[0], a[1], a[2]) if first == "x" else (a[0], b[1], a[2])
    if mid != tuple(a):
        pts.append(mid)
    end = (b[0], b[1], a[2])
    if end != pts[-1]:
        pts.append(end)
    return pts


def length(pts):
    return sum(math.dist(p, q) for p, q in zip(pts, pts[1:]))


def clear_spot(space, cx, cy, sx, sy, height, margin=300.0, max_ring=40, step=500.0, z0=0.0):
    """Nearest free footprint (sx x sy) to (cx, cy) on a `step` grid, as (x, y, box) or None."""
    for r in range(0, max_ring):
        for dx, dy in sorted({(a, b) for a in range(-r, r + 1) for b in range(-r, r + 1) if max(abs(a), abs(b)) == r}, key=lambda t: (abs(t[0]) + abs(t[1]), t)):
            x, y = round(cx / step) * step + dx * step, round(cy / step) * step + dy * step
            b = box((x - sx / 2, y - sy / 2, z0), (x + sx / 2, y + sy / 2, z0 + height))
            if space.clear(b, margin):
                return x, y, b
    return None
