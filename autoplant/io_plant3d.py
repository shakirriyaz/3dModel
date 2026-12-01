"""Plant 3D piping specs: `.pspx` (spec sheet, an OPC zip of XML) and `.pspc` (the compiled spec content, a SQLite database) -> PipeSpec.

Both are read as data files through their documented containers (zip / XML / plain SQLite); nothing from Autodesk's software is used and nothing is written back.
* `.pspc` (best): per size the pipe (OD, schedule -> wall by ASME B36.10M), 90 degree elbows (centre-to-end = curve radius), valves (face-to-face length, rating, ends, weight, type from the
  family description), flanges (rating, type), reducers (length), tees / olets (existence), gaskets, the material and the pressure class.
* `.pspx`: the branch table (header x branch -> tee / reducing tee / olet / stub-in) and the part families per size. Used alone (no `.pspc`), the pipe schedule and valve list come from the
  family descriptions and every dimension falls back to the generic catalogue - reported as warnings.
The corrosion allowance and the design pressure-temperature tables are not in these files (warning). Class code = the file name (CS300.pspx -> CS300)."""
from __future__ import annotations
import collections, io, os, re, sqlite3, tempfile, zipfile
import xml.etree.ElementTree as ET
from .spec import PipeSpec, PipeRow, FittingRow, ValveRow, FlangeRow, BranchRow, SupportRow, ImportReport, Issue
from . import catalog
from .design.thickness import SCHEDULES

TO_MM = {"in": 25.4, "mm": 1.0, "cm": 10.0, "m": 1000.0, "ft": 304.8}
VALVE_TYPES = (("gate", "gate"), ("globe", "globe"), ("ball", "ball"), ("check", "check"), ("butterfly", "butterfly"), ("plug", "ball"), ("needle", "globe"))
SCH_ALIAS = {"STD": "40", "XS": "80", "XH": "80"}


def _mm(v, unit):
    return None if v is None else float(v) * TO_MM.get((unit or "in").lower(), 25.4)


def _nps(nd, unit):
    if nd is None:
        return None
    x = float(nd) if (unit or "in").lower() == "in" else float(nd) / 25.4
    return min(catalog.PIPE_OD, key=lambda k: abs(k - x)) if x > 0 else None


def _wall_for(nps, sch):
    s = SCH_ALIAS.get(str(sch).upper(), str(sch))
    tbl = SCHEDULES.get(s)
    if tbl is None:
        return None
    return tbl.get(nps) or tbl[min(tbl, key=lambda k: abs(k - nps))]


def _vtype(desc: str):
    d = (desc or "").lower()
    return next((v for k, v in VALVE_TYPES if k in d), None)


def read_pspx(data: bytes) -> dict:
    """{'branches': [(header_nps, branch_nps, symbol)], 'symbols': {name: (description, [part types])}, 'families': {part type: {nps: [family names]}}}."""
    z = zipfile.ZipFile(io.BytesIO(data))
    out = {"branches": [], "symbols": {}, "families": collections.defaultdict(dict)}
    if "content/branchtable.xml" in z.namelist():
        bt = ET.fromstring(z.read("content/branchtable.xml"))
        for s in bt.iter("BranchSymbol"):
            n = s.find("Name")
            if n is not None:
                out["symbols"][n.text] = ((s.findtext("Description") or ""), [p.get("PartType") for p in s.iter("PartReference")])
        for it in bt.iter("BranchTableItem"):
            h, b = it.find("Header"), it.find("Branch")
            sy = it.find("./BranchOptions/BranchSymbol")
            if h is not None and b is not None and sy is not None:
                out["branches"].append((_nps(h.get("Value"), h.get("Units")), _nps(b.get("Value"), b.get("Units")), sy.text))
    if "content/PartUsePriorities.xml" in z.namelist():
        pp = ET.fromstring(z.read("content/PartUsePriorities.xml"))
        for p in pp.iter("PartTypeUsePriority"):
            nd = p.find("ND")
            if nd is not None:
                out["families"][p.findtext("PartType")][_nps(nd.get("Value"), nd.get("Units"))] = [f.get("PartFamilyName") for f in p.iter("PartFamilyName")]
    return out


def read_pspc(data: bytes) -> dict:
    """Parts of a compiled spec as plain dicts (units converted to mm / kg)."""
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "spec.sqlite")
        open(path, "wb").write(data)
        c = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        c.row_factory = sqlite3.Row
        try:
            q = lambda t, extra: [dict(r) for r in c.execute(f'select e.*, {extra} from "{t}" x join EngineeringItems e on e.PnPID = x.PnPID')]
            tables = {r[0] for r in c.execute("select name from sqlite_master where type='table'")}
            need = {"EngineeringItems", "Pipe"}
            if not need <= tables:
                raise ValueError("not a Plant 3D compiled spec (.pspc): missing " + ", ".join(sorted(need - tables)))
            out = {"pipe": q("Pipe", "x.Length as _x"), "elbow": q("Elbow", "x.PathAngle as _angle, x.CurveRadius as _radius") if "Elbow" in tables else [],
                   "valve": q("Valve", "x.Length as _len, x.ValveBodyType as _body") if "Valve" in tables else [],
                   "reducer": q("Reducer", "x.Length as _len") if "Reducer" in tables else [], "flange": q("Flange", "x.PnPID as _id") if "Flange" in tables else [],
                   "tee": q("Tee", "x.PnPID as _id") if "Tee" in tables else [], "olet": q("Olet", "x.PartSubType as _sub") if "Olet" in tables else [],
                   "gasket": q("Gasket", "x.PnPID as _id") if "Gasket" in tables else []}
        finally:
            c.close()
    return out


def build_spec(code: str, pspx: bytes | None, pspc: bytes | None) -> tuple[PipeSpec | None, list[Issue]]:
    issues: list[Issue] = []
    warn = lambda t, m: issues.append(Issue(severity="warning", table=t, message=m))
    x = read_pspx(pspx) if pspx else None
    p = read_pspc(pspc) if pspc else None
    if x is None and p is None:
        return None, [Issue(severity="error", table="file", message=f"{code}: neither a .pspx nor a .pspc was given")]
    pipe_rows: dict[float, PipeRow] = {}
    fittings: list[FittingRow] = []
    valves: dict[tuple, ValveRow] = {}
    flanges: dict[float, FlangeRow] = {}
    rating_votes: collections.Counter = collections.Counter()
    material = ""
    unknown_wall: list = []
    if p is not None:
        for r in p["pipe"]:
            nps = _nps(r["NominalDiameter"], r["NominalUnit"])
            if nps is None:
                continue
            od = _mm(r["MatchingPipeOd"], r["LengthUnit"]) if r["MatchingPipeOd"] else catalog.od(nps)
            wall = _mm(r["WallThickness"], r["LengthUnit"]) if r.get("WallThickness") else _wall_for(nps, r.get("Schedule"))
            if wall is None:
                wall = catalog.wall(nps)
                unknown_wall.append(nps)
            pipe_rows.setdefault(nps, PipeRow(nps=nps, od=round(od, 2), wall=round(wall, 2), schedule=str(r.get("Schedule") or ""), code=r.get("ItemCode") or "", description=r.get("PartFamilyLongDesc") or ""))
            material = material or (r["PartFamilyLongDesc"] or "")
        for r in p["elbow"]:
            nps = _nps(r["NominalDiameter"], r["NominalUnit"])
            if nps is None or r["_angle"] is None or not r["_radius"]:
                continue
            kind = "elbow90" if abs(r["_angle"] - 90) < 1 else ("elbow45" if abs(r["_angle"] - 45) < 1 else None)
            if kind:
                fittings.append(FittingRow(kind=kind, nps=nps, takeoff=round(_mm(r["_radius"], r["LengthUnit"]), 2), code=r.get("ItemCode") or "", description=r.get("PartFamilyLongDesc") or ""))
        for r in p["reducer"]:
            nps = _nps(r["NominalDiameter"], r["NominalUnit"])
            if nps is not None and r["_len"]:
                fittings.append(FittingRow(kind="reducer", nps=nps, takeoff=round(_mm(r["_len"], r["LengthUnit"]), 2), code=r.get("ItemCode") or "", description=r.get("PartFamilyLongDesc") or ""))
        seen_t = set()
        for r in p["tee"]:
            nps = _nps(r["NominalDiameter"], r["NominalUnit"])
            if nps is not None and nps not in seen_t:
                seen_t.add(nps)
                fittings.append(FittingRow(kind="tee", nps=nps, code=r.get("ItemCode") or "", description=r.get("PartFamilyLongDesc") or ""))
        for r in p["valve"]:
            nps = _nps(r["NominalDiameter"], r["NominalUnit"])
            vt = _vtype(r["_body"] or r["PartFamilyLongDesc"])
            if nps is None or vt is None or not r["_len"]:
                continue
            key = (vt, nps)
            flg = (r.get("EndType") or "").upper() in ("FL", "FLG")
            if key not in valves or (flg and valves[key].end != "FLG"):
                valves[key] = ValveRow(type=vt, nps=nps, ftf=round(_mm(r["_len"], r["LengthUnit"]), 2), rating=(f"{r['PressureClass']}#" if r.get("PressureClass") else ""), end="FLG" if flg else (r.get("EndType") or "BW"),
                                       weight_kg=None, code=r.get("ItemCode") or "", description=r.get("PartFamilyLongDesc") or "")
            if r.get("PressureClass"):
                rating_votes[str(r["PressureClass"])] += 1
        for r in p["flange"]:
            nps = _nps(r["NominalDiameter"], r["NominalUnit"])
            if nps is None:
                continue
            d = (r["PartFamilyLongDesc"] or "").upper()
            typ = "WN" if " WN" in d or d.startswith("FLANGE WN") else ("SO" if " SO" in d else ("SW" if " SW" in d else "WN"))
            flanges.setdefault(nps, FlangeRow(nps=nps, type=typ, rating=(f"{r['PressureClass']}#" if r.get("PressureClass") else ""), code=r.get("ItemCode") or "", description=r.get("PartFamilyLongDesc") or ""))
            if r.get("PressureClass"):
                rating_votes[str(r["PressureClass"])] += 1
    if unknown_wall:
        warn("pipe", f"{code}: the wall thickness / schedule of {len(set(unknown_wall))} size(s) is not stored in the spec (metric DIN / plastic / grooved classes give only the outside diameter) - Sch 40 wall assumed, do not rely on it")
    if p is not None and not p["valve"]:
        warn("valves", f"{code}: the spec has no valves")
    if x is not None and p is None:
        warn("spec", f"{code}: only the .pspx was given - pipe schedules and valves come from the part-family names, every dimension is generic (add {code}.pspc for the real ones)")
        for typ, sizes in x["families"].items():
            for nps, fams in sizes.items():
                if nps is None:
                    continue
                if typ == "Valve":
                    for f in fams:
                        vt = _vtype(f)
                        m = re.search(r"(\d{3,4})\s*LB", f)
                        if vt and (vt, nps) not in valves:
                            valves[(vt, nps)] = ValveRow(type=vt, nps=nps, ftf=catalog.valve_ftf(nps), rating=f"{m.group(1)}#" if m else "", end="FLG", description=f + " (dimension: generic catalogue)")
                            if m:
                                rating_votes[m.group(1)] += 1
                for f in fams:
                    m = re.search(r"Sch\s*(\w+)", f, re.I)
                    if nps not in pipe_rows and m and typ in ("Elbow", "Tee", "Reducer"):
                        wall = _wall_for(nps, m.group(1))
                        if wall:
                            pipe_rows[nps] = PipeRow(nps=nps, od=catalog.od(nps), wall=wall, schedule=m.group(1), description=f"schedule from the {typ.lower()} family name")
                    mm = re.search(r"ASTM\s+A(?:106|53|312|333|335|358|376|671|672)\s*(?:Gr\.?\s*\w+)?", f)
                    if mm and not material:
                        material = mm.group(0)
                    if not material and "A234 Gr WPB" in f:
                        material = "ASTM A106 Gr.B"                    # carbon-steel fittings (A234 WPB) are matched with A106 Gr B pipe
                        warn("spec", f"{code}: pipe material taken as A106 Gr B from the carbon-steel fitting family (A234 WPB) - the pipe family is not in the .pspx")
                    r3 = re.search(r"(\d{3,4})\s*LB", f)
                    if r3 and typ in ("Gasket", "Flange"):
                        rating_votes[r3.group(1)] += 1
        for nps in sorted({n for sizes in x["families"].values() for n in sizes if n}):
            if nps not in pipe_rows:
                sw = any(re.search(r"\bSW\b|3000 LB|6000 LB", f) for sizes in x["families"].values() for f in sizes.get(nps, []))
                sch = "80" if sw else "40"
                warn("pipe", f"{code} NPS {nps:g}: no schedule in the family names - Sch {sch} assumed" + (" (socket-weld small bore)" if sw else ""))
                pipe_rows[nps] = PipeRow(nps=nps, od=catalog.od(nps), wall=_wall_for(nps, sch) or catalog.wall(nps), schedule=sch)
    if not pipe_rows:
        return None, issues + [Issue(severity="error", table="pipe", message=f"{code}: no pipe sizes found")]
    cls = rating_votes.most_common(1)[0][0] if rating_votes else (re.search(r"(\d{3,4})$", code) or [None, ""])[1]
    mat = ""
    if material:
        m = re.search(r"ASTM\s+A\d+\s*(?:Gr\.?\s*\w+)?", material)
        mat = m.group(0).replace("Gr ", "Gr.") if m else material[:40]
    elif p is not None and p["tee"]:
        m = re.search(r"ASTM\s+A\d+\s*(?:Gr\.?\s*\w+)?", p["tee"][0]["PartFamilyLongDesc"] or "")
        mat = m.group(0) if m else ""
    branches: list[BranchRow] = []
    if x is not None:
        for h, b, sym in x["branches"]:
            if h is None or b is None:
                continue
            desc, parts = x["symbols"].get(sym, ("", []))
            dl = desc.lower()
            typ = ("stub_in" if "stub" in dl else "weldolet" if "weld" in dl else "sockolet" if "sock" in dl else "reducing_tee" if ("reduc" in dl or "red" in dl) and b < h else "tee")
            branches.append(BranchRow(header_nps=h, branch_nps=b, type=typ, code=sym, description=desc))
    else:
        warn("branches", f"{code}: no .pspx - the branch table is not available (tee type chosen by size ratio)")
    warn("spec", f"{code}: the corrosion allowance and pressure-temperature table are not stored in these files - corrosion allowance set to 0, use `corrosion_mm` per line or the design-rule default")
    spec = PipeSpec(code=code, description=f"Plant 3D class {code}", rating=f"{cls}#" if cls else "", material=mat, corrosion_allowance=0.0,
                    elbow_type="LR" if any("LR" in (f.description or "") for f in fittings if f.kind == "elbow90") or not fittings else "SR",
                    pipe=sorted(pipe_rows.values(), key=lambda r: r.nps), fittings=fittings, valves=list(valves.values()), flanges=list(flanges.values()), branches=branches)
    return spec, issues


def load_plant3d_specs(files: dict[str, bytes], source: str = "plant3d") -> tuple[dict[str, PipeSpec], ImportReport]:
    """files: {file name: bytes} with .pspx and/or .pspc entries (the Spec_Sheets folder). Classes are matched by file stem."""
    stems: dict[str, dict] = {}
    for name, data in files.items():
        stem, ext = os.path.splitext(os.path.basename(name))
        if ext.lower() in (".pspx", ".pspc"):
            stems.setdefault(stem, {})[ext.lower()] = data
    specs: dict[str, PipeSpec] = {}
    issues: list[Issue] = []
    classes: dict[str, dict] = {}
    skip = ("instrumentation", "pipesupports", "placeholder")
    for stem in sorted(stems):
        if any(stem.lower().startswith(s) for s in skip):
            issues.append(Issue(severity="warning", table="file", message=f"{stem}: not a piping class (instrumentation / supports / placeholder) - skipped"))
            continue
        try:
            spec, iss = build_spec(stem, stems[stem].get(".pspx"), stems[stem].get(".pspc"))
        except (ValueError, TypeError, KeyError, zipfile.BadZipFile, sqlite3.Error, ET.ParseError) as e:
            issues.append(Issue(severity="error", table="file", message=f"{stem}: {e}"))
            continue
        issues += iss
        if spec is not None:
            specs[stem] = spec
            classes[stem] = {"rating": spec.rating, "material": spec.material, "sizes": len(spec.pipe), "valves": len(spec.valves), "branches": len(spec.branches), "complete": ".pspc" in stems[stem]}
    if not specs:
        issues.append(Issue(severity="error", table="file", message="no piping classes found (expected .pspx / .pspc files)"))
    return specs, ImportReport(ok=not any(i.severity == "error" for i in issues) and bool(specs), source=source, classes=classes, issues=issues)
