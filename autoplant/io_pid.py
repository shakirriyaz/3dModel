"""P&ID recognition from VECTOR drawings (PDF with real vector graphics and text, or DXF) -> a draft project.

What it does (no machine learning, no OCR - deterministic geometry + text rules, so every result can be traced):
 1. reads line segments, closed shapes (rectangles, circles, polygons, DXF blocks) and text with positions;
 2. equipment: a text that looks like an equipment tag (P-101A, V-201, E-105, TK-301, C-101 ...) is attached to the nearest closed shape of equipment size;
    the tag prefix gives the type (P pump, V/D vessel, E/H exchanger, T/C column, TK tank, R reactor, K compressor ...);
 3. piping: the thick orthogonal segments are snapped into networks (T-junctions included); a network that touches two equipment shapes becomes a line between them,
    three or more become a header with branches, one becomes a stub to the plant boundary;
 4. valves: small closed shapes sitting on a pipe; the type comes from a nearby tag (NRV / CV check, PSV relief, BV ball, GLV globe, BFV butterfly) else gate;
 5. line numbers (6"-P-1001-A1A-IH) near a network give its size, service code and piping class;
 6. everything uncertain is listed in the report; `overlay_svg` draws what was recognised on top of the drawing geometry for the human review.
It cannot read scanned / raster drawings or DWG (proprietary), does not know flow direction (assumed by equipment type, then left to right: review it), does not
recognise instruments or control loops, and expects drawing conventions in which process lines are drawn thicker than instrument / signal lines.
Equipment sizes and positions are NOT taken from the drawing (a P&ID is not to scale): the layout engine places the equipment, like for DEXPI input."""
from __future__ import annotations
import math, re
from dataclasses import dataclass, field
from .model import Project, Equipment, Line
from .io_lists import parse_line_number, parse_nps, LINE_NO

EQUIP_PREFIX = {"P": "pump", "PP": "pump", "V": "vessel_vertical", "D": "vessel_horizontal", "S": "vessel_horizontal", "E": "exchanger", "HX": "exchanger", "H": "exchanger", "AC": "exchanger",
                "T": "column", "C": "column", "TK": "tank", "R": "vessel_vertical", "K": "generic", "F": "generic", "B": "generic", "M": "generic", "FD": "vessel_vertical"}
EQUIP_TAG = re.compile(r"^([A-Z]{1,2})[-_ ]?(\d{2,4})([A-Z]{0,2})$")
INSTRUMENT_PREFIX = {"PT", "PI", "PIC", "PIT", "PDI", "PDT", "TT", "TI", "TIC", "TE", "TW", "FT", "FI", "FIC", "FE", "FQ", "LT", "LI", "LIC", "LG", "LS", "LSH", "LSL", "LAH", "LAL", "AT", "AI", "PSH", "PSL", "PAH",
                     "PAL", "TSH", "TSL", "FSH", "FSL", "ZT", "ZI", "XV", "ESDV", "HV", "PCV", "TCV", "FCV", "LCV", "SV", "PSE", "PSV", "PRV", "NRV", "CHV", "BV", "GV", "GLV", "BFV", "CV", "SDV", "BDV", "XT", "XS"}
VALVE_TAGS = {"PSV": "relief", "PRV": "relief", "NRV": "check", "CHV": "check", "CV": "check", "BV": "ball", "GLV": "globe", "BFV": "butterfly", "GV": "gate", "HV": "gate", "XV": "ball", "ESDV": "ball", "SDV": "ball"}
SERVICE_CODES = {"P": "hydrocarbon", "PW": "water", "CW": "water", "BW": "water", "FW": "water", "W": "water", "ST": "steam", "S": "steam", "FG": "gas", "G": "gas", "NG": "gas", "N": "gas",
                 "A": "air", "IA": "air", "PA": "air", "FL": "flare", "F": "flare", "HC": "hydrocarbon", "O": "oil", "L": "oil", "C": "condensate"}
KIND_RANK = {"tank": 0, "vessel_vertical": 1, "vessel_horizontal": 1, "pump": 2, "exchanger": 3, "column": 4, "generic": 5}


@dataclass
class Shape:
    kind: str                       # rect | circle | poly | block
    bbox: tuple                     # x0, y0, x1, y1
    filled: bool = False
    npts: int = 0
    name: str = ""

    @property
    def w(self): return self.bbox[2] - self.bbox[0]
    @property
    def h(self): return self.bbox[3] - self.bbox[1]
    @property
    def c(self): return ((self.bbox[0] + self.bbox[2]) / 2, (self.bbox[1] + self.bbox[3]) / 2)


@dataclass
class Prims:
    segs: list = field(default_factory=list)       # (x1, y1, x2, y2, width)
    shapes: list = field(default_factory=list)
    texts: list = field(default_factory=list)      # (x, y, text, height)
    page: tuple = (0, 0, 1000, 1000)


# ---------------------------------------------------------------------------------- readers
def from_pdf(data: bytes, page_no: int = 0) -> Prims:
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        import fitz
    doc = fitz.open(stream=data, filetype="pdf")
    if page_no >= len(doc):
        raise ValueError(f"the PDF has only {len(doc)} page(s)")
    pg = doc[page_no]
    pr = Prims(page=(0, 0, pg.rect.width, pg.rect.height))
    for d in pg.get_drawings():
        items = d.get("items", [])
        w = float(d.get("width") or 0.0)
        fill = d.get("fill") is not None
        rect = d.get("rect")
        kinds = {it[0] for it in items}
        if kinds == {"l"}:
            pts = [items[0][1]] + [it[2] for it in items]
            closed = bool(d.get("closePath")) or (len(pts) > 2 and abs(pts[0].x - pts[-1].x) < 1e-3 and abs(pts[0].y - pts[-1].y) < 1e-3)
            if (closed or fill) and len(items) >= 3 and rect is not None:
                pr.shapes.append(Shape("poly", (rect.x0, rect.y0, rect.x1, rect.y1), fill, len(items)))
            else:
                for it in items:
                    pr.segs.append((it[1].x, it[1].y, it[2].x, it[2].y, w))
        elif "c" in kinds and rect is not None:
            round_ = abs(rect.width - rect.height) < 0.2 * max(rect.width, rect.height, 1e-6)
            pr.shapes.append(Shape("circle" if round_ else "poly", (rect.x0, rect.y0, rect.x1, rect.y1), fill, len(items)))
        else:
            for it in items:
                if it[0] == "l":
                    pr.segs.append((it[1].x, it[1].y, it[2].x, it[2].y, w))
                elif it[0] in ("re", "qu"):
                    r = it[1].rect if it[0] == "qu" else it[1]
                    pr.shapes.append(Shape("rect", (r.x0, r.y0, r.x1, r.y1), fill, 4))
    for b in pg.get_text("words"):
        x0, y0, x1, y1, txt = b[:5]
        pr.texts.append(((x0 + x1) / 2, (y0 + y1) / 2, txt, y1 - y0))
    return pr


def from_dxf(data: bytes) -> Prims:
    import ezdxf, io
    try:
        doc = ezdxf.read(io.StringIO(data.decode("utf-8", "ignore")))
    except Exception as e:
        raise ValueError(f"not a readable DXF file: {e}")
    msp = doc.modelspace()
    pr = Prims()
    xs, ys = [], []
    for e in msp:
        t = e.dxftype()
        lw = max(float(getattr(e.dxf, "lineweight", 0) or 0) / 100.0, 0.0)             # 1/100 mm
        if t == "LINE":
            a, b = e.dxf.start, e.dxf.end
            pr.segs.append((a.x, -a.y, b.x, -b.y, lw))
            xs += [a.x, b.x]
            ys += [-a.y, -b.y]
        elif t == "LWPOLYLINE":
            pts = [(p[0], -p[1]) for p in e.get_points()]
            if e.closed or (len(pts) >= 4 and pts[0] == pts[-1]):
                x0, x1 = min(p[0] for p in pts), max(p[0] for p in pts)
                y0, y1 = min(p[1] for p in pts), max(p[1] for p in pts)
                pr.shapes.append(Shape("rect" if len(pts) == 4 and abs((x1 - x0) * (y1 - y0)) > 0 and all(p[0] in (x0, x1) and p[1] in (y0, y1) for p in pts) else "poly", (x0, y0, x1, y1), False, len(pts)))
            else:
                for a, b in zip(pts, pts[1:]):
                    pr.segs.append((a[0], a[1], b[0], b[1], lw))
            xs += [p[0] for p in pts]
            ys += [p[1] for p in pts]
        elif t == "CIRCLE":
            c, r = e.dxf.center, e.dxf.radius
            pr.shapes.append(Shape("circle", (c.x - r, -c.y - r, c.x + r, -c.y + r), False, 0))
        elif t in ("TEXT", "MTEXT"):
            p = e.dxf.insert
            txt = e.dxf.text if t == "TEXT" else e.plain_text()
            pr.texts.append((p.x, -p.y, txt.strip(), float(getattr(e.dxf, "height", 2.5) or getattr(e.dxf, "char_height", 2.5))))
            xs.append(p.x)
            ys.append(-p.y)
        elif t == "INSERT":
            p = e.dxf.insert
            try:
                from ezdxf import bbox as _bb
                bb = _bb.extents(e.virtual_entities())
                shp = Shape("block", (bb.extmin.x, -bb.extmax.y, bb.extmax.x, -bb.extmin.y), False, 0, e.dxf.name)
            except Exception:
                shp = Shape("block", (p.x - 5, -p.y - 5, p.x + 5, -p.y + 5), False, 0, e.dxf.name)
            pr.shapes.append(shp)
            for a in getattr(e, "attribs", []):
                pr.texts.append((p.x, -p.y, a.dxf.text.strip(), 2.5))
    if xs:
        pr.page = (min(xs), min(ys), max(xs), max(ys))
    return pr


# ---------------------------------------------------------------------------------- recognition
def _dist_pt_seg(px, py, s):
    x1, y1, x2, y2 = s[:4]
    dx, dy = x2 - x1, y2 - y1
    d = dx * dx + dy * dy
    t = 0.0 if d == 0 else max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / d))
    return math.hypot(px - (x1 + t * dx), py - (y1 + t * dy))


def _dist_pt_box(px, py, b):
    dx = max(b[0] - px, 0.0, px - b[2])
    dy = max(b[1] - py, 0.0, py - b[3])
    return math.hypot(dx, dy)


class _UF:
    def __init__(self, n): self.p = list(range(n))
    def f(self, a):
        while self.p[a] != a:
            self.p[a] = self.p[self.p[a]]
            a = self.p[a]
        return a
    def u(self, a, b): self.p[self.f(a)] = self.f(b)


def recognise(pr: Prims, min_pipe_width: float | None = None, tol: float | None = None) -> tuple[Project, dict]:
    W = pr.page[2] - pr.page[0]
    Hh = pr.page[3] - pr.page[1]
    tol = tol or max(1.5, 0.002 * max(W, Hh))
    report = {"equipment": [], "lines": [], "valves": 0, "warnings": [], "unlabelled_networks": 0, "unattached_tags": []}
    warn = report["warnings"].append
    # ---- pipe segments: orthogonal, thick, not the drawing frame
    segs = [s for s in pr.segs if (abs(s[0] - s[2]) < 1e-6 or abs(s[1] - s[3]) < 1e-6) and math.hypot(s[2] - s[0], s[3] - s[1]) > tol]
    segs = [s for s in segs if math.hypot(s[2] - s[0], s[3] - s[1]) < 0.8 * max(W, Hh)]
    if not segs:
        raise ValueError("no pipe-like line segments found in the drawing (is it a scanned image?)")
    widths = sorted(s[4] for s in segs)
    wmax = widths[-1]
    thr = min_pipe_width if min_pipe_width is not None else (0.6 * wmax if wmax > 0 else 0.0)
    pipes = [s for s in segs if s[4] >= thr - 1e-9]
    if len(pipes) < len(segs):
        report["warnings"].append(f"{len(segs) - len(pipes)} thin segment(s) treated as instrument / signal / annotation lines (width < {thr:.2f})")
    # ---- equipment from tags
    texts = pr.texts
    equip = []
    for x, y, txt, h in texts:
        m = EQUIP_TAG.match(txt.strip().upper().replace(" ", ""))
        if not m or m.group(1) in INSTRUMENT_PREFIX or (m.group(1) + m.group(3)) in INSTRUMENT_PREFIX:
            continue
        pre = m.group(1)
        kind = EQUIP_PREFIX.get(pre) or EQUIP_PREFIX.get(pre[0])
        if kind is None:
            continue
        equip.append({"tag": f"{pre}-{m.group(2)}{m.group(3)}", "kind": kind, "x": x, "y": y, "h": h})
    big = [s for s in pr.shapes if s.w > 4 * tol and s.h > 4 * tol and not (s.w > 0.9 * W and s.h > 0.9 * Hh)]      # not the drawing frame
    big.sort(key=lambda s: s.w * s.h)
    used = set()
    for e in equip:
        cand = [(s, _dist_pt_box(e["x"], e["y"], s.bbox)) for s in big if id(s) not in used]
        cand = [(s, d) for s, d in cand if d <= max(6 * e["h"], 30.0)]
        if not cand:
            report["unattached_tags"].append(e["tag"])
            warn(f"equipment tag {e['tag']} has no symbol next to it - ignored")
            e["shape"] = None
            continue
        inside = [c for c in cand if c[1] == 0.0]
        s = min(inside, key=lambda c: c[0].w * c[0].h)[0] if inside else min(cand, key=lambda c: c[1])[0]
        e["shape"] = s
        used.add(id(s))
    equip = [e for e in equip if e.get("shape") is not None]
    seen = {}
    for e in equip:                                             # a tag drawn twice (symbol + label) keeps the first
        seen.setdefault(e["tag"], e)
    equip = list(seen.values())
    if not equip:
        raise ValueError("no equipment tags (like P-101, V-201, E-105) with a symbol were found")
    # ---- networks of pipe segments
    n = len(pipes)
    uf = _UF(n)
    for i in range(n):
        a = pipes[i]
        for j in range(i + 1, n):
            b = pipes[j]
            ends_a = ((a[0], a[1]), (a[2], a[3]))
            ends_b = ((b[0], b[1]), (b[2], b[3]))
            if any(math.hypot(p[0] - q[0], p[1] - q[1]) <= tol for p in ends_a for q in ends_b) or \
               any(_dist_pt_seg(p[0], p[1], b) <= tol for p in ends_a) or any(_dist_pt_seg(q[0], q[1], a) <= tol for q in ends_b):
                uf.u(i, j)
    comps: dict[int, list] = {}
    for i in range(n):
        comps.setdefault(uf.f(i), []).append(pipes[i])
    # valves: small closed shapes that sit on a pipe
    vsize = 0.05 * max(W, Hh)
    valve_shapes = [s for s in pr.shapes if 0 < s.w <= vsize and 0 < s.h <= vsize and id(s) not in used and s.kind in ("poly", "block", "rect", "circle") and s.w > tol * 0.8]
    vtags = [(x, y, VALVE_TAGS[t.split("-")[0].upper()]) for x, y, t, h in texts if re.match(r"^[A-Za-z]{2,4}[-_ ]?\d*[A-Za-z]?$", t) and t.split("-")[0].upper() in VALVE_TAGS]
    lnos = [(x, y, t) for x, y, t, h in texts if LINE_NO.match(t.replace("”", '"'))]
    # equipment contact
    equip_boxes = [(e, (e["shape"].bbox[0] - tol, e["shape"].bbox[1] - tol, e["shape"].bbox[2] + tol, e["shape"].bbox[3] + tol)) for e in equip]
    networks = []
    for cid, cs in comps.items():
        touched = []
        for e, bx in equip_boxes:
            hit = False
            for s in cs:
                for (px, py) in ((s[0], s[1]), (s[2], s[3])):
                    if bx[0] <= px <= bx[2] and bx[1] <= py <= bx[3]:
                        hit = True
                if not hit:
                    mx, my = (s[0] + s[2]) / 2, (s[1] + s[3]) / 2
                    # a segment crossing the symbol boundary
                    if min(s[0], s[2]) <= bx[2] and max(s[0], s[2]) >= bx[0] and min(s[1], s[3]) <= bx[3] and max(s[1], s[3]) >= bx[1] and \
                       (bx[0] <= mx <= bx[2] and bx[1] <= my <= bx[3]):
                        hit = True
                if hit:
                    break
            if hit:
                touched.append(e)
        if not touched:
            continue
        length = sum(math.hypot(s[2] - s[0], s[3] - s[1]) for s in cs)
        vals = []
        for sh in valve_shapes:
            cx, cy = sh.c
            if any(_dist_pt_seg(cx, cy, s) <= tol + 0.5 * max(sh.w, sh.h) for s in cs) and not any(e["shape"] is sh for e in equip):
                near = [(math.hypot(x - cx, y - cy), v) for x, y, v in vtags if math.hypot(x - cx, y - cy) <= 3 * vsize]
                vals.append((cx, min(near)[1] if near else "gate"))
        lab = [(min(_dist_pt_seg(x, y, s) for s in cs), t) for x, y, t in lnos]
        lab = [l for l in lab if l[0] <= 0.04 * max(W, Hh)]
        networks.append({"segs": cs, "equip": touched, "valves": vals, "label": min(lab)[1] if lab else None, "length": length})
    if not networks:
        raise ValueError("no piping connects any equipment symbol - check the line widths / tolerance")
    # ---- build the project
    eq_objs = {e["tag"]: Equipment(id=e["tag"], kind=e["kind"]) for e in equip}
    lines, used_ids = [], set()

    def order(es):
        return sorted(es, key=lambda e: (KIND_RANK.get(e["kind"], 5), e["shape"].c[0], e["shape"].c[1]))
    for k, net in enumerate(sorted(networks, key=lambda n: (-n["length"]))):
        parsed = parse_line_number(net["label"].replace("”", '"')) if net["label"] else {}
        base = re.sub(r"[\"”″'’\s]+", "", net["label"]) if net["label"] else f"L-{k + 1:03d}"
        lid = base
        while lid in used_ids:
            lid += "_"
        used_ids.add(lid)
        es = order(net["equip"])
        nps = parsed.get("nps")
        if nps is None:
            nps = 4.0
            warn(f"line {lid}: no line number / size found - NPS 4 assumed")
        if not net["label"]:
            report["unlabelled_networks"] += 1
        valves = [v for _, v in sorted(net["valves"], key=lambda t: t[0])]
        spec = parsed.get("spec", "A1") or "A1"
        service = SERVICE_CODES.get(parsed.get("service", ""), parsed.get("service", ""))
        if len(es) == 1:
            lines.append(Line(id=lid, **{"from": es[0]["tag"]}, to="@FREE", nps=nps, spec=spec, service=service, valves=valves))
        else:
            lines.append(Line(id=lid, **{"from": es[0]["tag"]}, to=es[1]["tag"], nps=nps, spec=spec, service=service, valves=valves))
            for j, e in enumerate(es[2:], 1):
                bid = f"{lid}-B{j}"
                lines.append(Line(id=bid, **{"from": e["tag"]}, to="@" + lid, nps=min(nps, 2.0), spec=spec, service=service))
            if len(es) > 2:
                warn(f"line {lid}: {len(es)} equipment on one network - header between the first two, the others branch off (branch size assumed)")
        report["valves"] += len(valves)
        report["lines"].append({"id": lid, "nps": nps, "from": es[0]["tag"], "to": es[1]["tag"] if len(es) > 1 else "boundary", "valves": valves, "label": net["label"]})
    touched_tags = {t for l in lines for t in (l.from_, l.to) if not t.startswith("@")}
    equipment = [eq_objs[t] for t in eq_objs if t in touched_tags]
    for t in eq_objs:
        if t not in touched_tags:
            warn(f"equipment {t} is not connected to any recognised piping - left out")
    report["equipment"] = [{"tag": e.id, "kind": e.kind} for e in equipment]
    warn("flow direction is not read from the drawing: lines run from the upstream-type equipment (tank, vessel, pump, exchanger, column) or left to right - review")
    prj = Project(name="pid", equipment=equipment, lines=lines)
    prj.notes = [f"recognised from a P&ID drawing: {len(equipment)} equipment, {len(lines)} lines, {report['valves']} valves - DRAFT, review against the drawing (sizes from line numbers; "
                 f"{report['unlabelled_networks']} network(s) without a line number)"]
    report["_networks"] = [{"segs": n["segs"], "equip": [e["tag"] for e in n["equip"]], "valves": n["valves"]} for n in networks]
    report["_equip"] = [(e["tag"], e["shape"].bbox) for e in equip]
    return prj, report


def overlay_svg(pr: Prims, report: dict) -> str:
    """The recognised networks (one colour each), equipment boxes and valves drawn over the drawing geometry, for review."""
    x0, y0, x1, y1 = pr.page
    pal = ["#d32f2f", "#1976d2", "#388e3c", "#f57c00", "#7b1fa2", "#00796b", "#c2185b", "#5d4037"]
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{x0} {y0} {x1 - x0} {y1 - y0}" width="1000">', f'<rect x="{x0}" y="{y0}" width="{x1 - x0}" height="{y1 - y0}" fill="white"/>']
    for s in pr.segs:
        out.append(f'<line x1="{s[0]:.1f}" y1="{s[1]:.1f}" x2="{s[2]:.1f}" y2="{s[3]:.1f}" stroke="#bbb" stroke-width="{max(s[4], 0.3):.2f}"/>')
    for i, n in enumerate(report.get("_networks", [])):
        c = pal[i % len(pal)]
        for s in n["segs"]:
            out.append(f'<line x1="{s[0]:.1f}" y1="{s[1]:.1f}" x2="{s[2]:.1f}" y2="{s[3]:.1f}" stroke="{c}" stroke-width="{max(s[4], 1.0) * 1.3:.2f}"/>')
        for cx, v in n["valves"]:
            out.append(f'<text x="{cx:.1f}" y="{s[1] - 4:.1f}" font-size="8" fill="{c}">{v}</text>')
    for tag, b in report.get("_equip", []):
        out.append(f'<rect x="{b[0]:.1f}" y="{b[1]:.1f}" width="{b[2] - b[0]:.1f}" height="{b[3] - b[1]:.1f}" fill="none" stroke="#1565c0" stroke-width="1.5"/>')
        out.append(f'<text x="{b[0]:.1f}" y="{b[1] - 3:.1f}" font-size="9" fill="#1565c0">{tag}</text>')
    out.append("</svg>")
    return "\n".join(out)
