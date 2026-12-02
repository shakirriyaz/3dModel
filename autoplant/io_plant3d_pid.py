"""Plant 3D P&ID Data Manager exports (Excel) -> a project.

Inputs (all optional except the first two): the *Lines* workbook (sheet `Primary Line Segment`), the *Equipment* workbook (sheet `Equipment` and the class sheets with sizes), the *Nozzles*
and *Instrumentation* workbooks (reported only). A Plant 3D P&ID stores PIPE SEGMENTS: each has a tag `size"-spec-service-number` and From / To that are either an equipment tag or the
tag of another segment. Segments with the same line number form one pipeline (size changes = reducers); a From / To that names a segment of a DIFFERENT line number is a tee into that line.

Rules:  line number with >= 2 equipment terminals -> a line from the first source to the first target (flow: equipment named in From first);
        one equipment terminal and a link to another line number -> a branch tee'd into that line; one equipment terminal and nothing else -> a stub to the plant boundary;
        extra equipment terminals not already served by a branch line -> branches. Line size = the largest size on the line (reducer sizes are reported).
What the export does NOT contain (and is therefore left empty / assumed, and listed in the report): design and operating pressure / temperature, insulation, flow, the in-line valves
(only control valves and orifices were exported, without the line they sit on), nozzle-to-equipment links, nozzle orientation / elevation, equipment elevations and positions."""
from __future__ import annotations
import re
from collections import Counter, defaultdict
from .model import Project, Equipment, Line
from .io_lists import parse_nps, _len_mm

LINE_TAG = re.compile(r'^\s*(\d+(?:\.\d+)?)\s*"?\s*-\s*([A-Z0-9]+)\s*-\s*([A-Z]+)\s*-\s*(\d+)\s*$', re.I)
KIND = (("column", "column"), ("pump", "pump"), ("air cooled", "exchanger"), ("exchanger", "exchanger"), ("cone roof", "tank"), ("tank", "tank"), ("vessel", "vessel_vertical"), ("drum", "vessel_horizontal"))
SERVICE = {"P": "process", "PW": "water", "CW": "water", "ST": "steam", "FG": "gas", "A": "air", "FL": "flare"}


def _sheet_rows(ws):
    it = list(ws.iter_rows(values_only=True))
    if not it:
        return []
    h = [str(c).strip() if c is not None else "" for c in it[0]]
    return [dict(zip(h, r)) for r in it[1:] if any(c is not None for c in r)]


def _rows(path, *sheets):
    import openpyxl
    wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
    for name in sheets:
        for ws in wb.worksheets:
            if ws.title.strip().lower() == name.lower():
                return _sheet_rows(ws)
    return None


def _all_rows(path):
    import openpyxl
    wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
    return {ws.title.strip(): _sheet_rows(ws) for ws in wb.worksheets}


def parse_tag(tag):
    m = LINE_TAG.match(str(tag or ""))
    return (m.group(1), m.group(2).upper(), m.group(3).upper(), int(m.group(4))) if m else None


def convert(lines_xlsx: str, equipment_xlsx: str, nozzles_xlsx: str | None = None, instrumentation_xlsx: str | None = None, specs: dict | None = None) -> tuple[Project, dict]:
    rep: dict = {"warnings": [], "equipment": 0, "lines": 0, "segments": 0, "lines_detail": [], "not_in_export": [], "unmapped": {}}
    warn = rep["warnings"].append
    seg_rows = _rows(lines_xlsx, "Primary Line Segment", "Pipe Line Segments")
    if not seg_rows:
        raise ValueError("no 'Primary Line Segment' sheet in the Lines workbook (export Lines from Data Manager with all class sheets)")
    eq_sheets = _all_rows(equipment_xlsx)
    eq_rows = eq_sheets.get("Equipment") or []
    if not eq_rows:
        raise ValueError("no 'Equipment' sheet in the Equipment workbook")
    # ---- equipment
    detail = {}
    for name, rows in eq_sheets.items():
        if name == "Equipment":
            continue
        for r in rows:
            d = detail.setdefault(r.get("Tag"), {})
            for k, v in r.items():
                if v not in (None, "") and k not in d:
                    d[k] = v
    equipment: dict[str, Equipment] = {}
    for r in eq_rows:
        tag = str(r.get("Tag") or "").strip()
        if not tag or tag in equipment:
            continue
        text = f"{r.get('Description') or ''} {r.get('Class Name') or ''}".lower()
        kind = next((k for w, k in KIND if w in text), "generic")
        d = detail.get(tag, {})
        H, D = _len_mm(*_val_unit(d.get("Height"))), _len_mm(*_val_unit(d.get("Diameter")))
        size = (D, D, H) if (D and H and kind in ("vessel_vertical", "column", "tank")) else None
        equipment[tag] = Equipment(id=tag, kind=kind, size=size, area=str(r.get("Area") or "") or None)
        if kind == "generic":
            warn(f"equipment {tag}: class {r.get('Class Name')!r} not recognised - generic box used")
        if not size:
            rep["not_in_export"].append(f"{tag}: no dimensions (template size used)")
    rep["equipment"] = len(equipment)
    # ---- segments -> line numbers
    seen = set()
    by_n: dict[int, dict] = defaultdict(lambda: {"sizes": [], "spec": Counter(), "svc": Counter(), "src": [], "dst": [], "links": [], "dwg": set(), "segs": 0})
    for s in seg_rows:
        p = parse_tag(s.get("Tag"))
        key = (s.get("Tag"), s.get("From"), s.get("To"), s.get("DWG Number"))
        if p is None:
            rep["unmapped"].setdefault("segments with an unparsable tag", []).append(str(s.get("Tag")))
            continue
        if key in seen:
            continue
        seen.add(key)
        size, spec, svc, n = p
        d = by_n[n]
        d["segs"] += 1
        nps = parse_nps(s.get("Size") or size)
        d["sizes"].append(nps)
        d["spec"][s.get("Spec") or spec] += 1
        d["svc"][svc] += 1
        d["dwg"].add(s.get("DWG Number"))
        for end, lst in (("From", d["src"]), ("To", d["dst"])):
            ref = s.get(end)
            if not ref:
                continue
            ref = str(ref).strip()
            if ref in equipment:
                if ref not in lst:
                    lst.append(ref)
            else:
                q = parse_tag(ref)
                if q and q[3] != n:
                    if q[3] not in d["links"]:
                        d["links"].append(q[3])
                elif not q:
                    rep["unmapped"].setdefault("references to unknown items", []).append(f"{s.get('Tag')} {end} {ref}")
    rep["segments"] = len(seen)
    # ---- lines
    lines: dict[int, Line] = {}
    served: dict[int, set] = defaultdict(set)          # header line number -> equipment already served by a branch line
    for n, d in by_n.items():
        for eqtag in d["src"] + d["dst"]:
            for tgt in d["links"]:
                served[tgt].add(eqtag)

    def lid(n):
        d = by_n[n]
        nps = max(x for x in d["sizes"] if x)
        spec = d["spec"].most_common(1)[0][0]
        svc = d["svc"].most_common(1)[0][0]
        return f"{nps:g}-{spec}-{svc}-{n}"
    for n in sorted(by_n):
        d = by_n[n]
        nps = max((x for x in d["sizes"] if x), default=4.0)
        spec = d["spec"].most_common(1)[0][0]
        svc = SERVICE.get(d["svc"].most_common(1)[0][0], d["svc"].most_common(1)[0][0])
        if len({x for x in d["sizes"] if x}) > 1:
            rep["not_in_export"].append(f"line {n}: size changes {sorted({x for x in d['sizes'] if x})} (reducer) - modelled at NPS {nps:g}")
        terms = list(dict.fromkeys(d["src"] + d["dst"]))
        base = dict(nps=nps, spec=spec, service=svc)
        i = lid(n)
        if len(terms) >= 2:
            free = [t for t in terms if t not in served.get(n, set())] or terms           # equipment already served by a branch line is better left to that branch
            up = next((t for t in d["src"] if t in free), d["src"][0] if d["src"] else free[0])
            down = next((t for t in d["dst"] if t in free and t != up), None) or next((t for t in free if t != up), None) or next(t for t in terms if t != up)
            lines[n] = Line(id=i, **{"from": up}, to=down, **base)
            rep["lines_detail"].append({"line": i, "kind": "line", "from": up, "to": down})
            for j, t in enumerate([t for t in terms if t not in (up, down) and t not in served.get(n, set())], 1):
                lines[(n, j)] = Line(id=f"{i}-B{j}", **{"from": t}, to="@" + i, **{**base, "nps": min(nps, 2.0)})
                rep["lines_detail"].append({"line": f"{i}-B{j}", "kind": "branch (extra equipment on the line)", "from": t, "to": i})
        elif len(terms) == 1 and d["links"]:
            tgt = next((t for t in d["links"] if t in by_n), None)
            lines[n] = Line(id=i, **{"from": terms[0]}, to="@" + lid(tgt), **base)
            rep["lines_detail"].append({"line": i, "kind": "branch", "from": terms[0], "to": lid(tgt)})
        elif len(terms) == 1:
            lines[n] = Line(id=i, **{"from": terms[0]}, to="@FREE", **base)
            rep["lines_detail"].append({"line": i, "kind": "stub to the boundary (off-page connection assumed)", "from": terms[0], "to": "boundary"})
        else:
            warn(f"line {n}: no equipment terminal and no link to another line - not modelled")
            rep["unmapped"].setdefault("lines not modelled", []).append(str(n))
    # branches must point at lines that exist and are not themselves branches of something that loops
    ids = {l.id for l in lines.values()}
    out_lines = []
    for l in lines.values():
        if l.to.startswith("@") and l.to != "@FREE" and l.to[1:] not in ids:
            warn(f"line {l.id}: branch target {l.to[1:]} is not a modelled line - changed to a stub")
            l = l.model_copy(update={"to": "@FREE"})
        out_lines.append(l)
    rep["lines"] = len(out_lines)
    touched = {t.split(".")[0] for l in out_lines for t in (l.from_, l.to) if not t.startswith("@")}
    for tag in equipment:
        if tag not in touched:
            warn(f"equipment {tag} is not connected to any modelled line - left out")
    prj = Project(name="Plant 3D sample (P&ID export)", equipment=[e for t, e in equipment.items() if t in touched], lines=out_lines)
    if specs:
        prj.specs = specs
        missing = sorted({l.spec for l in out_lines} - set(specs))
        if missing:
            warn(f"piping classes not in the imported specs: {', '.join(missing)} (generic catalogue used for them)")
    # ---- what is in the other workbooks
    if nozzles_xlsx:
        nz = _rows(nozzles_xlsx, "Nozzles") or []
        rep["unmapped"]["nozzles (no equipment link, orientation or elevation in the export)"] = [f"{r.get('Tag')} {r.get('Size')} {r.get('Spec')}" for r in nz[:60]]
    if instrumentation_xlsx:
        cv = _rows(instrumentation_xlsx, "Control Valve") or []
        rep["unmapped"]["control valves / orifices (the line they sit on is not in the export)"] = [f"{r.get('Tag')} {r.get('Size')}" for r in cv] + [f"{r.get('Tag')} {r.get('Size')}" for r in (_rows(instrumentation_xlsx, "Orifice") or [])]
    rep["not_in_export"] += ["design / operating pressure and temperature, insulation, flow: not exported (the stress, wall-thickness and sizing checks need them)",
                             "gate / ball / check valves: not exported (only control valves and orifices) - lines are modelled without in-line valves",
                             "equipment elevations and positions, nozzle orientation and elevation: not in the P&ID (layout assumed)"]
    prj.notes = [f"converted from Plant 3D P&ID Data Manager exports: {len(prj.equipment)} equipment, {len(out_lines)} lines from {len(seen)} segments - connectivity and sizes only; conditions, valves and geometry are assumed"]
    return prj, rep


def _val_unit(v):
    """'25ft' -> (25.0, 'ft'); 10 -> (10.0, ''); None -> (None, '')."""
    if v in (None, ""):
        return None, ""
    if isinstance(v, (int, float)):
        return float(v), ""
    m = re.match(r"^\s*([-+]?\d*\.?\d+)\s*([a-zA-Z\"']*)\s*$", str(v))
    if not m:
        return None, ""
    u = m.group(2).lower().replace('"', "in").replace("'", "ft")
    return float(m.group(1)), u
