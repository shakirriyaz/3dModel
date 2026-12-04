"""Web app: upload project -> automatic run -> QC verdict, downloads, 3D viewer."""
from __future__ import annotations
import io, json, os, shutil, tempfile, uuid, zipfile
from pathlib import Path
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from pydantic import BaseModel
from .. import editing
from . import specapi
from ..io_neutral import load_project
from ..pipeline import run, ALL_OUTPUTS
from ..standards import PROFILES

ROOT = Path(os.environ.get("AUTOPLANT_RUNS", tempfile.gettempdir())) / "autoplant_runs"
ROOT.mkdir(parents=True, exist_ok=True)
EXAMPLES = Path(__file__).resolve().parents[2] / "examples"
STATIC = Path(__file__).parent / "static"
app = FastAPI(title="AutoPlant")
from .projects import router as projects_router
app.include_router(projects_router)


@app.get("/", response_class=HTMLResponse)
def index():
    return (STATIC / "index.html").read_text()


@app.get("/workspace/p/{pid}", response_class=HTMLResponse)
def workspace_project(pid: int):
    return (STATIC / "workspace.html").read_text().replace("__MODE__", "project").replace("__ID__", str(pid))


@app.get("/workspace/{job}", response_class=HTMLResponse)
def workspace(job: str):
    _out(job)
    return (STATIC / "workspace.html").read_text().replace("__MODE__", "job").replace("__ID__", job)


@app.get("/api/health")
def health():
    return {"ok": True}


@app.get("/api/lists-template")
def lists_template():
    from ..io_lists import template_xlsx
    return Response(template_xlsx(), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", headers={"Content-Disposition": "attachment; filename=autoplant_lists_template.xlsx"})


@app.get("/api/options")
def options():
    return {"standards": {k: {"description": v.description, "validated": v.validated} for k, v in PROFILES.items()},
            "steel_codes": {"EN1993": "EN 1993 / EN 1992 (default)", "AISC360": "AISC 360 LRFD / ACI 318"},
            "outputs": ALL_OUTPUTS,
            "examples": sorted(p.name for p in EXAMPLES.glob("*") if p.suffix in (".json", ".xml"))}


@app.post("/api/run")
def run_job(file: UploadFile | None = File(None), example: str = Form(""), standard: str = Form("generic"), steel_code: str = Form(""),
            outputs: str = Form(",".join(ALL_OUTPUTS))):
    try:
        if file is not None and file.filename:
            data = file.file.read()
            name = file.filename
        elif example:
            p = EXAMPLES / Path(example).name
            if not p.is_file():
                raise HTTPException(404, "unknown example")
            data, name = p.read_bytes(), p.name
        else:
            raise HTTPException(400, "provide a file or an example")
        jid = uuid.uuid4().hex[:12]
        jdir = ROOT / jid
        jdir.mkdir()
        from ..io_any import load_any, UnsupportedInput
        from ..io_lists import ListImportError
        try:
            prj, imp = load_any(name, data)
        except (UnsupportedInput, ListImportError) as e:
            raise ValueError(str(e) + (" | " + " | ".join(e.report["errors"][:5]) if isinstance(e, ListImportError) else ""))
        if steel_code in ("EN1993", "AISC360"):
            prj.steel_code = steel_code
        outs = [o for o in outputs.split(",") if o in ALL_OUTPUTS]
        res = run(prj, str(jdir / "out"), outs, standard)
        from ..io_any import save_report
        save_report(str(jdir / "out"), imp)
    except HTTPException:
        raise
    except Exception as e:   # surface input problems to the user
        raise HTTPException(422, f"{type(e).__name__}: {e}")
    return {"job": jid, "status": res.status, "seconds": round(res.seconds, 2), "files": res.files,
            "qc": json.loads(res.qc.model_dump_json())}


def _out(job: str) -> Path:
    if not job.isalnum():
        raise HTTPException(400, "bad job id")
    d = ROOT / job / "out"
    if not d.is_dir():
        raise HTTPException(404, "unknown job")
    return d


@app.get("/api/jobs/{job}/file/{path:path}")
def get_file(job: str, path: str):
    d = _out(job).resolve()
    f = (d / path).resolve()
    if d not in f.parents or not f.is_file():
        raise HTTPException(404)
    return FileResponse(f)


@app.get("/api/jobs/{job}/zip")
def get_zip(job: str):
    d = _out(job)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for f in d.rglob("*"):
            if f.is_file():
                z.write(f, f.relative_to(d))
    buf.seek(0)
    from fastapi.responses import StreamingResponse
    return StreamingResponse(buf, media_type="application/zip",
                             headers={"Content-Disposition": f"attachment; filename=autoplant_{job}.zip"})


class EditBody(BaseModel):
    ops: list[dict]


@app.post("/api/jobs/{job}/edit")
def edit_job(job: str, body: EditBody):
    d = _out(job)
    try:
        return editing.edit_dir(str(d), body.ops)
    except (editing.EditError, KeyError, ValueError) as e:
        raise HTTPException(422, f"{type(e).__name__}: {e}")


@app.post("/api/jobs/{job}/undo")
def undo_job(job: str):
    d = _out(job)
    try:
        return editing.undo_dir(str(d))
    except editing.EditError as e:
        raise HTTPException(409, str(e))


@app.get("/api/jobs/{job}/history")
def job_history(job: str):
    return editing.history(str(_out(job)))


@app.get("/api/spec/template")
def spec_template():
    return specapi.template_zip()


@app.post("/api/jobs/{job}/stress/import")
def job_stress_import(job: str, file: UploadFile = File(None), clear: bool = Form(False)):
    try:
        return editing.import_stress_results_dir(str(_out(job)), file.filename if file else "", None if clear else file.file.read())
    except editing.EditError as ex:
        raise HTTPException(422, str(ex))


@app.get("/api/jobs/{job}/stress")
def job_stress(job: str):
    p = _out(job) / "stress.json"
    if not p.exists():
        raise HTTPException(404, "no stress results")
    return JSONResponse(json.loads(p.read_text()))


@app.get("/api/drawing-standard/template")
def drawing_standard_template():
    from ..drawing.standard import BUILTIN
    return JSONResponse(BUILTIN["iso_generic"].model_dump(), headers={"Content-Disposition": "attachment; filename=drawing_standard.json"})


@app.post("/api/jobs/{job}/drawing-standard")
def job_drawing_standard(job: str, file: UploadFile = File(...)):
    try:
        data = json.loads(file.file.read())
        return editing.set_drawing_standard_dir(str(_out(job)), data)
    except json.JSONDecodeError as e:
        raise HTTPException(422, f"not valid JSON: {e}")
    except editing.EditError as e:
        raise HTTPException(422, str(e))


@app.post("/api/jobs/{job}/spec")
def job_spec_import(job: str, file: UploadFile = File(...)):
    return specapi.import_spec(str(_out(job)), file.filename or "spec.zip", file.file.read(), author="")


@app.post("/api/jobs/{job}/spec/clear")
def job_spec_clear(job: str):
    return specapi.import_spec(str(_out(job)), "", None, author="")


@app.get("/api/jobs/{job}/spec")
def job_spec(job: str):
    return specapi.summary(str(_out(job)))


@app.get("/api/jobs/{job}/spec/export")
def job_spec_export(job: str):
    return specapi.export(str(_out(job)))


def main():
    import uvicorn
    uvicorn.run(app, host=os.environ.get("HOST", "0.0.0.0"), port=int(os.environ.get("PORT", "8000")))


if __name__ == "__main__":
    main()
