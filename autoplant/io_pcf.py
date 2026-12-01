"""PCF (Piping Component File) reader: the component list of an isometric with 3D coordinates (Plant 3D, Isogen, CADWorx, AVEVA and others write it).

`read_pcf(text)` -> list of PCFLine (one per PIPELINE-REFERENCE): units (converted to mm), components with kind, end / centre / branch points, SKEY, item code, description, attributes.
`PCFLine.polyline()` is the main run through the line (pipe pieces joined at elbow corner points); `summary()` gives the quantities used for comparisons: pipe length, elbows, tees, valves
(with position and type), flanges, supports, terminal points. The elbow CENTRE-POINT is the corner of the two tangents, so it is the bend vertex of the route."""
from __future__ import annotations
import math, re
from dataclasses import dataclass, field

UNIT_MM = {"MM": 1.0, "INCH": 25.4, "IN": 25.4, "METRES": 1000.0, "METER": 1000.0, "M": 1000.0, "FEET": 304.8, "FT": 304.8}
POINT_KEYS = ("END-POINT", "CENTRE-POINT", "CENTER-POINT", "BRANCH1-POINT", "BRANCH2-POINT", "CO-ORDS", "CO-ORD")
KIND_FROM_SKEY = (("VL", "valve"), ("VV", "valve"), ("FL", "flange"), ("FB", "flange"), ("EL", "elbow"), ("TE", "tee"), ("RC", "reducer"), ("RE", "reducer"))


@dataclass
class PCFComp:
    kind: str
    ends: list = field(default_factory=list)        # [(x, y, z, bore)] in mm
    centre: tuple | None = None
    branch: tuple | None = None                     # (x, y, z, bore)
    coords: tuple | None = None                     # CO-ORDS (supports, nulls)
    skey: str = ""
    code: str = ""
    desc: str = ""
    attrs: dict = field(default_factory=dict)


@dataclass
class PCFLine:
    ref: str
    units: dict = field(default_factory=dict)
    scale: float = 1.0
    bore_scale: float = 1.0
    spec: str = ""
    attrs: dict = field(default_factory=dict)
    comps: list = field(default_factory=list)
    materials: list = field(default_factory=list)

    def of(self, *kinds):
        return [c for c in self.comps if c.kind in kinds]

    def polyline(self) -> list:
        """Main run as a list of vertices (mm): start, elbow corners ..., end. Branches (tee outlets) are not followed."""
        comps = [c for c in self.comps if c.kind in ("pipe", "elbow", "valve", "flange", "reducer", "tee", "olet", "bend", "gasket") and len(c.ends) >= 2]
        if not comps:
            return []
        key = lambda p: (round(p[0], 1), round(p[1], 1), round(p[2], 1))
        nodes: dict = {}
        for i, c in enumerate(comps):
            for p in c.ends[:2]:
                nodes.setdefault(key(p), []).append(i)
        # start at a free end of the longest chain: a node touched by one component only
        starts = [k for k, v in nodes.items() if len(v) == 1]
        if not starts:
            return []
        used, best = set(), []
        for s in starts:
            path, cur, seen = [s], s, set()
            while True:
                nxt = None
                for i in nodes.get(cur, []):
                    if i in seen:
                        continue
                    c = comps[i]
                    ka, kb = key(c.ends[0]), key(c.ends[1])
                    other = kb if ka == cur else (ka if kb == cur else None)
                    if other is None:
                        continue
                    seen.add(i)
                    if c.kind == "elbow" and c.centre is not None:
                        path.append(key(c.centre))
                    path.append(other)
                    nxt = other
                    break
                if nxt is None:
                    break
                cur = nxt
            if len(seen) > len(best):
                best = path
                best_seen = seen
        out = []
        for p in best:                                   # drop duplicates and collinear points
            if not out or math.dist(out[-1], p) > 0.5:
                out.append(p)
        cleaned = [out[0]] if out else []
        for i in range(1, len(out) - 1):
            a, b, c_ = cleaned[-1], out[i], out[i + 1]
            ab = [b[k] - a[k] for k in range(3)]
            bc = [c_[k] - b[k] for k in range(3)]
            cross = [ab[1] * bc[2] - ab[2] * bc[1], ab[2] * bc[0] - ab[0] * bc[2], ab[0] * bc[1] - ab[1] * bc[0]]
            if math.sqrt(sum(v * v for v in cross)) > 1e-3 * max(math.sqrt(sum(v * v for v in ab)) * math.sqrt(sum(v * v for v in bc)), 1.0):
                cleaned.append(b)
        if out:
            cleaned.append(out[-1])
        return cleaned

    def summary(self) -> dict:
        pipes = self.of("pipe")
        length = sum(math.dist(c.ends[0][:3], c.ends[1][:3]) for c in pipes if len(c.ends) >= 2)
        vert = lambda c: (c.centre or (c.coords or (0, 0, 0)))
        valves = []
        for c in self.of("valve"):
            p = tuple((a + b) / 2 for a, b in zip(c.ends[0][:3], c.ends[1][:3])) if len(c.ends) >= 2 else (c.centre or (0, 0, 0))
            valves.append({"type": _valve_type(c), "pos": p, "code": c.code, "bore": c.ends[0][3] if c.ends else None, "desc": c.desc})
        pl = self.polyline()
        return {"ref": self.ref, "spec": self.spec, "pipe_length_mm": length, "pieces": len(pipes), "elbows": len(self.of("elbow")), "tees": len(self.of("tee", "olet")), "valves": valves,
                "flanges": len(self.of("flange")), "reducers": len(self.of("reducer")), "supports": [c.coords for c in self.of("support") if c.coords], "polyline": pl,
                "terminals": (pl[0], pl[-1]) if len(pl) >= 2 else None, "route_length_mm": sum(math.dist(a, b) for a, b in zip(pl, pl[1:])) if pl else 0.0,
                "bends": max(len(pl) - 2, 0), "bores_in": sorted({c.ends[0][3] for c in pipes if c.ends}), "attrs": self.attrs}


def _valve_type(c: PCFComp) -> str:
    d = (c.desc or "").lower()
    for k, v in (("gate", "gate"), ("globe", "globe"), ("ball", "ball"), ("check", "check"), ("butterfly", "butterfly"), ("relief", "relief"), ("safety", "relief"), ("control", "globe"), ("plug", "ball")):
        if k in d:
            return v
    return "gate"


def _nums(s: str) -> list[float]:
    return [float(x) for x in re.findall(r"[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?", s)]


def read_pcf(text: str) -> list[PCFLine]:
    lines: list[PCFLine] = []
    cur: PCFLine | None = None
    comp: PCFComp | None = None
    header = {}
    in_materials = False
    for raw in text.splitlines():
        if not raw.strip():
            continue
        indented = raw[:1] in (" ", "\t")
        s = raw.strip()
        key, _, rest = s.partition(" ")
        key = key.upper()
        rest = rest.strip()
        if not indented:
            in_materials = key == "MATERIALS"
            if key.startswith("UNITS-"):
                header[key] = rest.upper()
                continue
            if key == "PIPELINE-REFERENCE":
                cur = PCFLine(ref=rest, units=dict(header))
                cur.scale = UNIT_MM.get(header.get("UNITS-CO-ORDS", "MM"), 1.0)
                cur.bore_scale = UNIT_MM.get(header.get("UNITS-BORE", "MM"), 1.0)
                lines.append(cur)
                comp = None
                continue
            if key == "MATERIALS":
                comp = None
                continue
            if key == "ISOGEN-FILES":
                continue
            comp = PCFComp(kind=key.lower().replace("-", "_"))
            if cur is None:
                cur = PCFLine(ref="(no PIPELINE-REFERENCE)", units=dict(header))
                cur.scale = UNIT_MM.get(header.get("UNITS-CO-ORDS", "MM"), 1.0)
                cur.bore_scale = UNIT_MM.get(header.get("UNITS-BORE", "MM"), 1.0)
                lines.append(cur)
            comp.kind = {"reducer_concentric": "reducer", "reducer_eccentric": "reducer", "end_position_null": "null", "pipe_support": "support"}.get(comp.kind, comp.kind)
            cur.comps.append(comp)
            continue
        if in_materials or cur is None:
            continue
        if comp is None:                                # attributes of the pipeline header
            cur.attrs[key] = rest
            if key == "PIPING-SPEC":
                cur.spec = rest
            continue
        if key in POINT_KEYS:
            v = _nums(rest)
            if len(v) >= 3:
                p = tuple(x * cur.scale for x in v[:3])
                bore = (v[3] * cur.bore_scale) if len(v) >= 4 else None
                if key == "END-POINT":
                    comp.ends.append(p + (bore,))
                elif key in ("CENTRE-POINT", "CENTER-POINT"):
                    comp.centre = p
                elif key.startswith("BRANCH"):
                    comp.branch = p + (bore,)
                else:
                    comp.coords = p
        elif key == "SKEY":
            comp.skey = rest.upper()
            if comp.kind not in ("pipe", "elbow", "tee", "valve", "flange", "reducer", "olet", "support", "weld") and comp.skey[:2]:
                pass
        elif key == "ITEM-CODE":
            comp.code = rest
        elif key == "ITEM-DESCRIPTION":
            comp.desc = rest
        else:
            comp.attrs[key] = rest
        if comp.kind == "support" and key == "PIPING-SPEC":
            cur.spec = cur.spec or rest
    return lines
