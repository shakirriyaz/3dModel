"""One entry point for every input format: .json (neutral model), .xml (DEXPI Proteus), .xlsx (equipment + line lists), .pdf / .dxf (vector P&ID, draft)."""
from __future__ import annotations
import json, os, tempfile
from .model import Project


class UnsupportedInput(ValueError):
    pass


def load_any(name: str, data: bytes) -> tuple[Project, dict]:
    """-> (project, import report). The report has `format`, `warnings`, `errors` and for drawings `overlay_svg`."""
    ext = os.path.splitext(name.lower())[1]
    rep: dict = {"format": ext.lstrip("."), "warnings": [], "errors": []}
    if ext == ".json":
        from .io_neutral import load_project
        return load_project(json.loads(data)), rep
    if ext == ".xml":
        from .io_dexpi import load_dexpi
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "input.xml")
            open(p, "wb").write(data)
            return load_dexpi(p), rep
    if ext in (".xlsx", ".xlsm"):
        from . import io_lists
        prj, r = io_lists.read_workbook(data)
        return prj, {**rep, **r}
    if ext in (".pdf", ".dxf"):
        from . import io_pid
        pr = io_pid.from_pdf(data) if ext == ".pdf" else io_pid.from_dxf(data)
        prj, r = io_pid.recognise(pr)
        rep.update({k: v for k, v in r.items() if not k.startswith("_")})
        rep["overlay_svg"] = io_pid.overlay_svg(pr, r)
        return prj, rep
    if ext in (".dwg", ".png", ".jpg", ".jpeg", ".tif", ".tiff"):
        raise UnsupportedInput(f"{ext} is not supported: DWG is a proprietary format (export DXF or vector PDF from your CAD system) and scanned images need OCR / symbol recognition, which is not included")
    raise UnsupportedInput(f"unsupported input type {ext or name!r} (use .json, .xml DEXPI, .xlsx lists, vector .pdf or .dxf)")


def save_report(out_dir: str, rep: dict):
    svg = rep.pop("overlay_svg", None)
    json.dump(rep, open(os.path.join(out_dir, "import_report.json"), "w"), indent=1)
    if svg:
        open(os.path.join(out_dir, "pid_review.svg"), "w").write(svg)
