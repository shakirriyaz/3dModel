"""Equipment list / line list import from an Excel workbook (.xlsx) - the usual hand-off from process engineering.

Sheets (case-insensitive): `Equipment`, `Nozzles` (optional), `Lines`. Column headers are matched by meaning, not by exact spelling (see SYNONYMS);
units are read from the header when written in brackets, e.g. `Design pressure (kPag)`, `Length (m)`, `Flow (m3/h)`, `Design temperature (F)`.
`autoplant.io_lists.template_xlsx()` writes a filled-in example. Anything ambiguous becomes a warning in the returned report; missing references are errors.
"""
from __future__ import annotations
import io, re
from .model import Project, Equipment, Nozzle, Line
from .catalog import PIPE_OD, EQUIP_TEMPLATES

SYNONYMS = {
    # equipment
    "tag": {"tag", "equipmenttag", "equipmentno", "equipmentnumber", "item", "id", "eqtag", "equipment"},
    "kind": {"type", "kind", "equipmenttype", "description", "equipmentdescription", "class"},
    "area": {"area", "unit", "plant", "zone"},
    "x": {"x", "easting", "locationx", "posx", "coordx"}, "y": {"y", "northing", "locationy", "posy", "coordy"},
    "elevation": {"elevation", "el", "baseelevation", "z", "elev", "boe", "bottomelevation"},
    "length": {"length", "len", "l"}, "width": {"width", "w"}, "height": {"height", "h", "tt", "tantotan", "tangenttotangent"}, "diameter": {"diameter", "dia", "od", "d", "internaldiameter", "idmm"},
    # nozzles
    "nozzle": {"nozzle", "nozzleno", "nozzleid", "nozzletag", "mark"}, "direction": {"direction", "orientation", "face", "dir"}, "nozzle_elev": {"nozzleelevation", "nozzleel", "elevationofnozzle", "centrelineelevation", "centerlineelevation"},
    # lines
    "line": {"line", "lineno", "linenumber", "linetag", "lineid", "pipeline"}, "from": {"from", "start", "source", "origin"}, "to": {"to", "end", "destination", "dest", "target"},
    "nps": {"size", "nps", "linesize", "nominalsize", "nominaldiameter", "dn", "pipesize"}, "spec": {"spec", "pipingclass", "class", "pipeclass", "linespec", "pipespec", "specification"},
    "service": {"service", "fluid", "fluidservice", "medium", "content"},
    "temp": {"designtemperature", "designtemp", "temperature", "temp", "dt", "maxtemp", "designt"}, "pressure": {"designpressure", "designpress", "pressure", "dp", "maxpressure", "designp"},
    "flow": {"flow", "flowrate", "volumetricflow", "volumeflow", "actualflow", "q"},
    "insulation": {"insulation", "insulationthickness", "insulationthk", "insthk"}, "slope": {"slope", "fall", "gradient"}, "corrosion": {"corrosionallowance", "ca", "corrosion"},
    "valves": {"valves", "valve", "inlinevalves", "inlineitems"},
}
KIND_WORDS = (("pump", "pump"), ("compressor", "generic"), ("exchanger", "exchanger"), ("cooler", "exchanger"), ("heater", "exchanger"), ("condenser", "exchanger"), ("reboiler", "exchanger"),
              ("hx", "exchanger"), ("tank", "tank"), ("column", "column"), ("tower", "column"), ("stripper", "column"), ("absorber", "column"), ("horizontal", "vessel_horizontal"), ("vertical", "vessel_vertical"),
              ("separator", "vessel_horizontal"), ("drum", "vessel_horizontal"), ("vessel", "vessel_vertical"), ("scrubber", "vessel_vertical"), ("knock", "vessel_vertical"))
VALVE_WORDS = {"gate": "gate", "gv": "gate", "ball": "ball", "bv": "ball", "globe": "globe", "glv": "globe", "check": "check", "nrv": "check", "chv": "check", "nonreturn": "check",
               "butterfly": "butterfly", "bfv": "butterfly", "relief": "relief", "psv": "relief", "prv": "relief", "safety": "relief"}
FACE = {"n": "+y", "north": "+y", "s": "-y", "south": "-y", "e": "+x", "east": "+x", "w": "-x", "west": "-x", "top": "+z", "up": "+z", "t": "+z", "bottom": "-z", "bot": "-z", "down": "-z", "b": "-z"}


class ListImportError(ValueError):
    def __init__(self, report):
        super().__init__("; ".join(report["errors"][:3]) or "import failed")
        self.report = report


def _norm(h) -> str:
    return re.sub(r"[^a-z0-9]", "", re.sub(r"[\(\[].*?[\)\]]", "", str(h or "").lower()))


def _unit(h) -> str:
    m = re.search(r"[\(\[]\s*([^\)\]]+?)\s*[\)\]]", str(h or ""))
    return re.sub(r"\s", "", m.group(1).lower()) if m else ""


def _num(v):
    if v is None or v == "":
        return None
    if isinstance(v, (int, float)):
        return float(v)
    m = re.search(r"-?\d+(?:[.,]\d+)?", str(v))
    return float(m.group().replace(",", ".")) if m else None


def parse_nps(v) -> float | None:
    """6, '6"', '6in', 'DN150', '150' (> 48 -> mm), '1-1/2', '1 1/2', '3/4'."""
    if v is None or v == "":
        return None
    if isinstance(v, (int, float)):
        x = float(v)
        return _snap(x if x <= 48 else x / 25.4)
    s = str(v).strip().lower().replace("”", '"').replace("″", '"')
    if s.startswith("dn"):
        return _snap(float(re.sub(r"[^\d.]", "", s)) / 25.4)
    m = re.match(r"^(\d+)[\s-]+(\d+)/(\d+)", s)
    if m:
        return _snap(int(m.group(1)) + int(m.group(2)) / int(m.group(3)))
    m = re.match(r"^(\d+)/(\d+)", s)
    if m:
        return _snap(int(m.group(1)) / int(m.group(2)))
    m = re.match(r"^(\d+(?:\.\d+)?)", s)
    if m:
        x = float(m.group(1))
        return _snap(x if x <= 48 or '"' in s or "in" in s else x / 25.4)
    return None


def _snap(x):
    return min(PIPE_OD, key=lambda k: abs(k - x))


LINE_NO = re.compile(r'^\s*(\d+(?:[.\-/ ]\d+/?\d*)?|DN\d+)\s*(?:"|”|in|inch)?\s*-\s*([A-Z]{1,4})\s*-\s*(\d{2,6})\s*-\s*([A-Z0-9]{1,6})(?:\s*-\s*([A-Z0-9]{1,6}))?', re.I)


def parse_line_number(s: str) -> dict:
    """6"-P-1001-A1A-IH -> size 6, service code P, class A1A, insulation code IH."""
    m = LINE_NO.match(str(s or ""))
    if not m:
        return {}
    return {"nps": parse_nps(m.group(1).replace("-", " ") if "/" in m.group(1) else m.group(1)), "service": m.group(2).upper(), "spec": m.group(4).upper(), "ins_code": (m.group(5) or "").upper()}


def _pressure_bar(v, unit):
    x = _num(v)
    if x is None:
        return None
    f = {"": 1.0, "bar": 1.0, "barg": 1.0, "bar(g)": 1.0, "kpa": 0.01, "kpag": 0.01, "kpa(g)": 0.01, "mpa": 10.0, "mpag": 10.0, "psi": 0.0689476, "psig": 0.0689476, "psi(g)": 0.0689476,
         "kg/cm2": 0.980665, "kg/cm2g": 0.980665, "kgf/cm2": 0.980665, "pa": 1e-5}.get(unit)
    return x * f if f is not None else x


def _temp_c(v, unit):
    x = _num(v)
    if x is None:
        return None
    return (x - 32.0) / 1.8 if unit in ("f", "°f", "degf") else (x - 273.15 if unit in ("k",) else x)


def _flow_m3h(v, unit, service, warn):
    x = _num(v)
    if x is None:
        return None
    f = {"": 1.0, "m3/h": 1.0, "m³/h": 1.0, "m3h": 1.0, "l/s": 3.6, "l/min": 0.06, "gpm": 0.2271247, "usgpm": 0.2271247, "m3/s": 3600.0, "bbl/d": 0.00662, "bpd": 0.00662}.get(unit)
    if f is None and unit in ("kg/h", "t/h"):
        from .standards import get_profile
        from .supports import density_for
        rho = density_for(service, get_profile("generic"))
        warn(f"mass flow converted with the design-rule density of {service or 'the default fluid'} ({rho:g} kg/m3)")
        return x * (1000.0 if unit == "t/h" else 1.0) / rho
    if f is None:
        warn(f"flow unit {unit!r} not recognised - taken as m3/h")
        f = 1.0
    return x * f


def _len_mm(v, unit):
    x = _num(v)
    if x is None:
        return None
    return x * {"": 1.0, "mm": 1.0, "m": 1000.0, "cm": 10.0, "in": 25.4, "ft": 304.8}.get(unit, 1.0)


SHEET_KEYS = {"equipment": {"tag", "kind", "area", "x", "y", "elevation", "length", "width", "height", "diameter"},
              "nozzles": {"tag", "nozzle", "direction", "nps", "nozzle_elev", "elevation"},
              "lines": {"line", "from", "to", "nps", "spec", "service", "temp", "pressure", "flow", "insulation", "slope", "corrosion", "valves"}}


def _rows(ws, sheet):
    it = ws.iter_rows(values_only=True)
    header = None
    for row in it:
        if row and any(c not in (None, "") for c in row):
            header = row
            break
    if header is None:
        return [], []
    cols = []
    for h in header:
        n = _norm(h)
        key = next((k for k, syn in SYNONYMS.items() if n in syn and k in SHEET_KEYS[sheet]), None)
        cols.append((key, _unit(h), str(h or "")))
    out = []
    for r_i, row in enumerate(it, 2):
        if row is None or all(c in (None, "") for c in row):
            continue
        out.append({(k or f"?{i}"): (v, u) for i, ((k, u, _), v) in enumerate(zip(cols, row)) if k is not None and v not in (None, "")})
    return out, [c[2] for c in cols if c[0] is None and c[2]]


def _sheet(wb, *names):
    for ws in wb.worksheets:
        if _norm(ws.title) in names:
            return ws
    return None


def read_workbook(data: bytes) -> tuple[Project, dict]:
    import openpyxl
    try:
        wb = openpyxl.load_workbook(io.BytesIO(data), data_only=True, read_only=True)
    except Exception as e:
        raise ListImportError({"errors": [f"not a readable .xlsx workbook: {e}"], "warnings": []})
    warnings, errors = [], []

    def warn(m):
        if m not in warnings:
            warnings.append(m)
    eq_ws = _sheet(wb, "equipment", "equipmentlist", "eqlist")
    ln_ws = _sheet(wb, "lines", "linelist", "pipinglinelist", "pipelines")
    nz_ws = _sheet(wb, "nozzles", "nozzleschedule", "nozzlelist")
    if ln_ws is None:
        errors.append("no 'Lines' sheet (also accepted: 'Line list')")
    if eq_ws is None:
        errors.append("no 'Equipment' sheet (also accepted: 'Equipment list')")
    if errors:
        raise ListImportError({"errors": errors, "warnings": warnings})
    eq_rows, eq_unknown = _rows(eq_ws, "equipment")
    ln_rows, ln_unknown = _rows(ln_ws, "lines")
    nz_rows = _rows(nz_ws, "nozzles")[0] if nz_ws is not None else []
    for name, unk in (("Equipment", eq_unknown), ("Lines", ln_unknown)):
        if unk:
            warn(f"{name} sheet: columns not used: {', '.join(unk[:8])}")
    equipment: dict[str, Equipment] = {}
    for i, r in enumerate(eq_rows, 2):
        tag = str(r.get("tag", ("", ""))[0]).strip()
        if not tag:
            errors.append(f"Equipment row {i}: no tag")
            continue
        if tag in equipment:
            errors.append(f"Equipment row {i}: duplicate tag {tag}")
            continue
        raw = str(r.get("kind", ("", ""))[0]).strip().lower()
        kind = raw if raw in EQUIP_TEMPLATES else next((k for w, k in KIND_WORDS if w in raw), "generic")
        if raw and kind == "generic" and raw != "generic":
            warn(f"equipment {tag}: type {raw!r} not recognised - generic box used")
        size = None
        L, Wd, H, Dm = (_len_mm(*r[k]) if k in r else None for k in ("length", "width", "height", "diameter"))
        if kind in ("vessel_vertical", "tank", "column") and Dm and H:
            size = (Dm, Dm, H)
        elif kind in ("vessel_horizontal", "exchanger") and Dm and L:
            size = (L, Dm, Dm)
        elif L and Wd and H:
            size = (L, Wd, H)
        elif any((L, Wd, H, Dm)):
            warn(f"equipment {tag}: incomplete dimensions - template size used")
        pos = None
        if "x" in r and "y" in r:
            pos = (round(_len_mm(*r["x"]) / 250.0) * 250.0, round(_len_mm(*r["y"]) / 250.0) * 250.0)
        elif "x" in r or "y" in r:
            warn(f"equipment {tag}: only one of x / y given - auto-placed")
        el = _len_mm(*r["elevation"]) if "elevation" in r else None
        equipment[tag] = Equipment(id=tag, kind=kind, size=size, position=pos, elevation=el, area=(str(r["area"][0]) if "area" in r else None))
    pending: list = []
    for i, r in enumerate(nz_rows, 2):
        tag = str(r.get("tag", ("", ""))[0]).strip()
        e = equipment.get(tag)
        nid = str(r.get("nozzle", ("", ""))[0]).strip()
        if e is None or not nid:
            errors.append(f"Nozzles row {i}: unknown equipment {tag!r} or no nozzle id")
            continue
        d = str(r.get("direction", ("", ""))[0]).strip().lower()
        direction = d if d in ("+x", "-x", "+y", "-y", "+z", "-z") else FACE.get(d)
        if d and direction is None:
            warn(f"nozzle {tag}.{nid}: direction {d!r} not understood - auto")
        nz = Nozzle(id=nid, direction=direction, nps=parse_nps(r["nps"][0]) if "nps" in r else None)
        if "elevation" in r and "nozzle_elev" not in r:
            r["nozzle_elev"] = r["elevation"]
        if "nozzle_elev" in r and direction:
            pending.append((e, nz, direction, _len_mm(*r["nozzle_elev"])))
        e.nozzles.append(nz)
    lines: list[Line] = []
    seen = set()
    for i, r in enumerate(ln_rows, 2):
        lid_raw = str(r.get("line", ("", ""))[0]).strip()
        lid = re.sub(r"[\"”″'’\s]+", "", lid_raw)                       # 6"-P-1001-A1A -> 6-P-1001-A1A (quotes break file names and web pages)
        if not lid:
            errors.append(f"Lines row {i}: no line number")
            continue
        if lid in seen:
            errors.append(f"Lines row {i}: duplicate line {lid}")
            continue
        seen.add(lid)
        parsed = parse_line_number(lid_raw)
        nps = parse_nps(r["nps"][0]) if "nps" in r else parsed.get("nps")
        if nps is None:
            warn(f"line {lid}: no size - NPS 4 assumed")
            nps = 4.0
        service = str(r["service"][0]).strip() if "service" in r else parsed.get("service", "")
        refs = []
        for k in ("from", "to"):
            v = str(r.get(k, ("", ""))[0]).strip()
            v = re.sub(r"\s*[/\\:]\s*", ".", v)
            if v.startswith("@"):
                v = "@" + re.sub(r"[\"”″'’\s]+", "", v[1:])
            if v.lower() in ("boundary", "free", "tie-in", "tiein", "battery limit", "bl", "off-page", "offpage"):
                v = "@FREE"
            if not v:
                errors.append(f"Lines row {i} ({lid}): no '{k}'")
            refs.append(v)
        if errors and any(not x for x in refs):
            continue
        valves = []
        for w in re.split(r"[,;/ ]+", str(r["valves"][0]).lower()) if "valves" in r else []:
            if not w:
                continue
            v = VALVE_WORDS.get(w.replace("valve", "").strip("-"))
            if v is None:
                warn(f"line {lid}: valve {w!r} not recognised - ignored")
            else:
                valves.append(v)
        ins = _len_mm(*r["insulation"]) if "insulation" in r else None
        if "insulation" in r and ins is None and str(r["insulation"][0]).strip().lower() not in ("n", "none", "no", "-", "0"):
            warn(f"line {lid}: insulation {r['insulation'][0]!r} is not a thickness - ignored (give mm)")
        ln = Line(id=lid, **{"from": refs[0]}, to=refs[1], nps=nps, spec=(str(r["spec"][0]).strip() if "spec" in r else parsed.get("spec", "A1")) or "A1", service=service, valves=valves,
                  design_temp_c=_temp_c(*r["temp"]) if "temp" in r else None, design_pressure_bar=_pressure_bar(*r["pressure"]) if "pressure" in r else None,
                  flow_m3h=_flow_m3h(*r["flow"], service, warn) if "flow" in r else None, insulation_mm=ins if ins else None,
                  slope_pct=_num(r["slope"][0]) if "slope" in r else None, corrosion_mm=_num(r["corrosion"][0]) if "corrosion" in r else None)
        lines.append(ln)
    known = set(equipment)
    ids = {l.id for l in lines}
    for ln in lines:
        for ref in (ln.from_, ln.to):
            if ref.startswith("@"):
                if ref != "@FREE" and ref[1:] not in ids:
                    errors.append(f"line {ln.id}: branch target {ref[1:]!r} is not in the line list")
            elif ref.split(".")[0] not in known:
                errors.append(f"line {ln.id}: equipment {ref.split('.')[0]!r} is not in the equipment list")
    if errors:
        raise ListImportError({"errors": errors, "warnings": warnings})
    prj = Project(name="lists", equipment=list(equipment.values()), lines=lines)
    from . import layout
    layout.apply_templates(prj)                                    # final (grid-snapped) equipment sizes, then the nozzle offsets from them
    for e, nz, direction, z_abs in pending:
        sx, sy, sz = e.size
        g = prj.grid_pitch
        z = round((z_abs - (e.elevation or 0.0)) / g) * g
        if direction in ("+z", "-z"):
            nz.offset = (0.0, 0.0, sz if direction == "+z" else 0.0)
        else:
            ox, oy = {"+x": (sx / 2, 0.0), "-x": (-sx / 2, 0.0), "+y": (0.0, sy / 2), "-y": (0.0, -sy / 2)}[direction]
            nz.offset = (ox, oy, z)
    prj.notes = [f"imported from Excel lists: {len(equipment)} equipment, {len(lines)} lines"] + ([f"{len(warnings)} import warning(s) - see the import report"] if warnings else [])
    return prj, {"equipment": len(equipment), "lines": len(lines), "warnings": warnings, "errors": []}


def template_xlsx() -> bytes:
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Equipment"
    ws.append(["Tag", "Type", "Area", "Diameter (mm)", "Height (mm)", "Length (mm)", "Elevation (mm)", "X (m)", "Y (m)"])
    ws.append(["V-101", "Vessel vertical", "U1", 1800, 5000, None, 0, 0, 0])
    ws.append(["P-101A", "Pump", "U1", None, None, None, 0, 12, 0])
    ws.append(["E-101", "Heat exchanger", "U1", 900, None, 5000, 600, 25, 0])
    ns = wb.create_sheet("Nozzles")
    ns.append(["Equipment", "Nozzle", "Size", "Direction", "Elevation (mm)"])
    ns.append(["V-101", "N1", 6, "+x", 4200])
    ns.append(["P-101A", "S", 6, "-x", 450])
    ns.append(["P-101A", "D", 4, "+x", 450])
    ns.append(["E-101", "N1", 4, "-x", 1050])
    ls = wb.create_sheet("Lines")
    ls.append(["Line number", "From", "To", "Size", "Class", "Service", "Design temp (C)", "Design pressure (barg)", "Flow (m3/h)", "Insulation (mm)", "Valves"])
    ls.append(['6"-P-1001-A1A', "V-101.N1", "P-101A.S", 6, "A1", "crude", 120, 16, 90, 50, "gate"])
    ls.append(['4"-P-1002-A1A', "P-101A.D", "E-101.N1", 4, "A1", "crude", 120, 25, 90, 50, "check, gate"])
    notes = wb.create_sheet("Notes")
    for line in ("Sheets: Equipment, Nozzles (optional), Lines. Header spelling is flexible; put the unit in brackets (m, mm, bar, kPa, psi, F, C, m3/h, l/s, gpm).",
                 "From / To: EQUIPMENT.NOZZLE, or just EQUIPMENT; 'boundary' = open end to the plant boundary; '@<line number>' = tee into that line (branch).",
                 "Valves: gate, ball, globe, check, butterfly, relief (or GV, BV, GLV, NRV, BFV, PSV)."):
        notes.append([line])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
