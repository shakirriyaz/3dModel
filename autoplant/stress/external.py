"""Import results from an EXTERNAL stress tool (CAESAR II, AutoPIPE, ...) so the support layout can follow the real analysis.

CSV format (one file, `type` column selects the row kind):
  type,id,load_op_n,load_hydro_n,lateral_n,sustained_ratio,expansion_ratio,note
  support,PS-L-1001-01,1820,1940,0,,,
  line,L-1001,,,,0.62,1.18,CAESAR II run 12
`support` rows override the preliminary loads of the support with that tag (and re-select the catalogue item);
`line` rows are code stress ratios (stress / allowable): a ratio above 1 is a QC error until the layout is changed."""
from __future__ import annotations
import csv, io
from ..model import Project
from .. import supports as sup


class ExternalError(ValueError):
    pass


def parse(name: str, data: bytes) -> dict:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as e:
        raise ExternalError("file is not UTF-8 text") from e
    rows = [r for r in csv.DictReader(io.StringIO("\n".join(l for l in text.splitlines() if l.strip() and not l.lstrip().startswith("#"))))]
    if not rows or "type" not in {k.strip().lower() for k in rows[0]}:
        raise ExternalError("expected a CSV with a 'type' column (support / line) - see autoplant/stress/external.py")
    out = {"source": name, "supports": {}, "lines": {}}
    for i, r in enumerate(rows, 2):
        r = {k.strip().lower(): (v or "").strip() for k, v in r.items()}
        kind, ident = r.get("type", "").lower(), r.get("id", "")
        if not ident:
            raise ExternalError(f"row {i}: 'id' is empty")

        def num(key, row=r, i=i):
            v = row.get(key, "")
            if v == "":
                return None
            try:
                return float(v)
            except ValueError:
                raise ExternalError(f"row {i}: '{key}' is not a number: {v!r}")
        if kind == "support":
            out["supports"][ident] = {k: num(k) for k in ("load_op_n", "load_hydro_n", "lateral_n")}
        elif kind == "line":
            ratios = {k: num(k) for k in ("sustained_ratio", "expansion_ratio")}
            if all(v is None for v in ratios.values()):
                raise ExternalError(f"row {i}: a 'line' row needs sustained_ratio and/or expansion_ratio")
            out["lines"][ident] = {**ratios, "note": r.get("note", "")}
        else:
            raise ExternalError(f"row {i}: type must be 'support' or 'line' (got {kind!r})")
    return out


def apply_loads(prj: Project) -> list[str]:
    """Override preliminary loads with the imported ones. Returns the tags that matched nothing."""
    ext = prj.stress_external
    if not ext:
        return []
    unmatched = []
    tags = {s.id: s for s in prj.supports}
    for tag, v in ext.get("supports", {}).items():
        s = tags.get(tag)
        if s is None:
            unmatched.append(tag)
            continue
        if v.get("load_op_n") is not None:
            s.load_op_n = v["load_op_n"]
        if v.get("load_hydro_n") is not None:
            s.load_hydro_n = v["load_hydro_n"]
        elif v.get("load_op_n") is not None:
            s.load_hydro_n = max(s.load_hydro_n, v["load_op_n"])
        if v.get("lateral_n") is not None:
            s.lateral_n = v["lateral_n"]
    if tags:
        sup._select_catalogue(prj, prj.supports)
        for tag in ext.get("supports", {}):
            if tag in tags:
                tags[tag].note = (tags[tag].note + " | " if tags[tag].note else "") + f"LOADS FROM EXTERNAL ANALYSIS ({ext.get('source', '')})"
    return unmatched
