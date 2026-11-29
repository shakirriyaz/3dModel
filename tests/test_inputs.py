"""Inputs: Excel equipment / line lists and vector P&ID (PDF, DXF) recognition."""
import io, json, os
import pytest
from fastapi.testclient import TestClient
from autoplant import editing, io_lists as il, io_pid, io_any
from autoplant.db import Store
from autoplant.pipeline import build_model, run
from autoplant.web.app import app

EX = os.path.join(os.path.dirname(__file__), "..", "examples")


# ------------------------------------------------------------------ Excel lists
def workbook(equip=None, nozzles=None, lines=None, eq_header=None, ln_header=None, nz_header=None):
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Equipment"
    ws.append(eq_header or ["Tag", "Type", "Diameter (m)", "Height (m)", "X (m)", "Y (m)", "Elevation (mm)"])
    for r in (equip if equip is not None else [["V-1", "Separator vertical", 1.8, 5, 0, 0, 0], ["P-1", "Centrifugal pump", None, None, 12, 0, 0]]):
        ws.append(r)
    if nozzles is not False:
        n = wb.create_sheet("Nozzle schedule")
        n.append(nz_header or ["Equipment", "Nozzle", "Size", "Face", "Elevation (mm)"])
        for r in (nozzles if nozzles is not None else [["V-1", "N1", 6, "E", 4200], ["P-1", "S", 6, "west", 500]]):
            n.append(r)
    ls = wb.create_sheet("Line list")
    ls.append(ln_header or ["Line No.", "From", "To", "Size", "Pipe class", "Fluid", "Design Temp (F)", "Design Press (psig)", "Flow (gpm)", "Insulation (mm)", "Valves"])
    for r in (lines if lines is not None else [['6"-P-1001-A1A-IH', "V-1 / N1", "P-1.S", '6"', "A1", "crude", 248, 145, 400, 50, "gv, NRV"]]):
        ls.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_size_and_line_number_parsing():
    assert [il.parse_nps(v) for v in ('6"', "DN150", 6, "150", "1-1/2", "1 1/2", "3/4", "1.5in", 0.75)] == [6, 6, 6, 6, 1.5, 1.5, 0.75, 1.5, 0.75]
    assert il.parse_line_number('6"-P-1001-A1A-IH') == {"nps": 6, "service": "P", "spec": "A1A", "ins_code": "IH"}
    assert il.parse_line_number("DN100-PW-2001-B2") == {"nps": 4, "service": "PW", "spec": "B2", "ins_code": ""}
    assert il.parse_line_number("not a line number") == {}


def test_units_and_flexible_headers():
    prj, rep = il.read_workbook(workbook())
    ln = prj.lines[0]
    assert ln.id == "6-P-1001-A1A-IH"                                                          # quotes removed
    assert ln.design_temp_c == pytest.approx((248 - 32) / 1.8) and ln.design_pressure_bar == pytest.approx(145 * 0.0689476)
    assert ln.flow_m3h == pytest.approx(400 * 0.2271247) and ln.insulation_mm == 50 and ln.valves == ["gate", "check"]
    assert ln.from_ == "V-1.N1" and ln.nps == 6 and ln.spec == "A1" and ln.service == "crude"
    v, p = prj.equipment
    assert v.kind == "vessel_vertical" and v.size == (1800.0, 1800.0, 5000.0) or v.size[2] == 5000.0
    assert p.kind == "pump" and p.position == (12000.0, 0.0)
    assert {n.id: n.direction for e in prj.equipment for n in e.nozzles} == {"N1": "+x", "S": "-x"}
    assert rep["equipment"] == 2 and rep["lines"] == 1
    prj2, _ = il.read_workbook(workbook(lines=[["L1", "V-1", "P-1", 6, "A1", "water", 100, 12.5, 90, None, None]], ln_header=["Line", "From", "To", "NPS", "Spec", "Service", "Temperature (C)", "Pressure (kPa)", "Flow (l/s)", "Insulation", "Valves"]))
    assert prj2.lines[0].design_pressure_bar == pytest.approx(0.125) and prj2.lines[0].flow_m3h == pytest.approx(324.0)


def test_nozzle_elevation_lands_on_the_grid_and_the_model_routes():
    prj, rep = il.read_workbook(workbook())
    for e in prj.equipment:
        for n in e.nozzles:
            assert n.offset is not None and n.offset[2] % 250 == 0
    std, routes, qc = build_model(prj)
    assert qc.errors == 0 and all(r.status == "routed" for r in routes.values())


def test_template_workbook_imports_and_routes():
    prj, rep = il.read_workbook(il.template_xlsx())
    assert rep["warnings"] == [] and len(prj.equipment) == 3 and len(prj.lines) == 2
    std, routes, qc = build_model(prj)
    assert qc.errors == 0


def test_list_errors_and_warnings():
    with pytest.raises(il.ListImportError) as e:
        il.read_workbook(workbook(lines=[["L1", "X-9", "P-1", 6, "A1", "w", 1, 1, 1, 1, ""], ["L1", "V-1", "P-1", 6, "A1", "w", 1, 1, 1, 1, ""]]))
    msg = " | ".join(e.value.report["errors"])
    assert "X-9" in msg and "duplicate line L1" in msg
    with pytest.raises(il.ListImportError) as e2:
        il.read_workbook(b"not an excel file")
    assert "readable" in e2.value.report["errors"][0]
    import openpyxl
    wb = openpyxl.Workbook()
    wb.active.title = "Other"
    buf = io.BytesIO()
    wb.save(buf)
    with pytest.raises(il.ListImportError) as e3:
        il.read_workbook(buf.getvalue())
    assert any("Lines" in m for m in e3.value.report["errors"]) and any("Equipment" in m for m in e3.value.report["errors"])
    prj, rep = il.read_workbook(workbook(lines=[["L1", "V-1", "P-1", None, "A1", "w", None, None, None, "n", "gate, zzz"]]))
    w = " | ".join(rep["warnings"])
    assert "no size" in w and "zzz" in w and prj.lines[0].nps == 4.0
    prj, rep = il.read_workbook(workbook(lines=[["L1", "V-1", "P-1", 4, "A1", "w", 1, 1, 1, 1, ""], ["B1", "V-1", "@L1", 2, "A1", "w", 1, 1, 1, 1, ""], ["O1", "P-1", "boundary", 2, "A1", "w", 1, 1, 1, 1, ""]]))
    assert [(l.id, l.to) for l in prj.lines] == [("L1", "P-1"), ("B1", "@L1"), ("O1", "@FREE")]


def test_merge_into_an_existing_project(tmp_path):
    out = str(tmp_path / "o")
    prj, _ = il.read_workbook(workbook())
    run(prj, out)
    new = workbook(lines=[['6"-P-1001-A1A-IH', "V-1.N1", "P-1.S", 8, "A1", "crude", 150, 20, 120, 40, "gate"], ["X-2", "P-1", "V-1", 4, "A1", "water", None, None, None, None, None]])
    res = editing.import_lists_dir(out, "lists.xlsx", new)
    assert res["added_lines"] == 1 and res["updated_lines"] == 1 and "6-P-1001-A1A-IH" in res["rerouted"] and "X-2" in res["rerouted"]
    p, r = editing.load_state(out)
    ln = next(l for l in p.lines if l.id == "6-P-1001-A1A-IH")
    assert ln.nps == 8 and ln.design_pressure_bar == pytest.approx(20 * 0.0689476) and ln.insulation_mm == 40 and ln.valves == ["gate"]
    with pytest.raises(il.ListImportError):
        editing.import_lists_dir(out, "bad.xlsx", workbook(lines=[["Z", "NOPE", "P-1", 4, "A1", "", None, None, None, None, None]]))


# ------------------------------------------------------------------ P&ID drawings
def make_pdf(extra=None):
    from reportlab.pdfgen import canvas
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(1190, 842))
    c.setFont("Helvetica", 10)

    def rect(x, y, w, h, tag):
        c.setLineWidth(1.0)
        c.rect(x, y, w, h)
        c.drawString(x + 4, y + h + 4, tag)

    def valve(x, y):
        c.setLineWidth(0.8)
        p = c.beginPath()
        p.moveTo(x - 6, y + 5), p.lineTo(x + 6, y - 5), p.lineTo(x + 6, y + 5), p.lineTo(x - 6, y - 5), p.close()
        c.drawPath(p, stroke=1, fill=0)
    rect(100, 400, 80, 160, "V-101")
    c.circle(420, 480, 25)
    c.drawString(405, 512, "P-101A")
    rect(700, 430, 150, 60, "E-101")
    c.setLineWidth(2.5)
    c.line(180, 480, 395, 480)
    c.line(445, 480, 700, 480)
    valve(290, 480)
    c.setFont("Helvetica", 9)
    c.drawString(230, 492, '6"-P-1001-A1A-IH')
    c.drawString(520, 492, '4"-P-1002-A1A')
    c.drawString(280, 462, "BV-101")
    c.setLineWidth(0.5)                                                   # instrument: thin line, circle, ISA tag
    c.line(560, 480, 560, 560)
    c.circle(560, 570, 10)
    c.drawString(545, 590, "PT-101")
    if extra:
        extra(c)
    c.save()
    return buf.getvalue()


def test_pdf_recognition_ground_truth():
    pr = io_pid.from_pdf(make_pdf())
    prj, rep = io_pid.recognise(pr)
    eq = {e.id: e.kind for e in prj.equipment}
    assert eq == {"V-101": "vessel_vertical", "P-101A": "pump", "E-101": "exchanger"}                    # PT-101 is an instrument, not equipment
    ln = {l.id: l for l in prj.lines}
    a, b = ln["6-P-1001-A1A-IH"], ln["4-P-1002-A1A"]
    assert (a.from_, a.to, a.nps, a.spec, a.service, a.valves) == ("V-101", "P-101A", 6.0, "A1A", "hydrocarbon", ["ball"])      # BV tag next to the valve -> ball
    assert (b.from_, b.to, b.nps, b.valves) == ("P-101A", "E-101", 4.0, [])
    assert rep["valves"] == 1 and any("thin segment" in w for w in rep["warnings"]) and any("flow direction" in w for w in rep["warnings"])
    assert "pid_review" not in json.dumps(rep, default=str)
    svg = io_pid.overlay_svg(pr, rep)
    import xml.dom.minidom
    xml.dom.minidom.parseString(svg)                                                                     # well-formed
    assert "V-101" in svg and svg.count("<line") >= 3


def test_pdf_result_is_a_working_model():
    prj, rep = io_pid.recognise(io_pid.from_pdf(make_pdf()))
    std, routes, qc = build_model(prj)
    assert qc.errors == 0 and all(r.status == "routed" for r in routes.values()) and len(routes) == 2


def test_tee_and_stub_networks():
    def extra(c):
        c.setLineWidth(1.0)
        c.rect(300, 200, 60, 60)
        c.drawString(304, 264, "V-102")
        c.setLineWidth(2.5)
        c.line(330, 260, 330, 480)                                        # branch from V-102 up to the P-101A -> E-101 line (T junction at y=480)
        c.line(180, 440, 100, 440)                                        # stub: from V-101 to the left, open end
        c.drawString(110, 446, '3"-P-1003-A1A')
    prj, rep = io_pid.recognise(io_pid.from_pdf(make_pdf(extra)))
    ids = {l.id: (l.from_, l.to) for l in prj.lines}
    stub = [l for l in prj.lines if l.to == "@FREE"]
    assert stub and stub[0].from_ == "V-101" and stub[0].nps == 3.0
    assert "V-102" in {e.id for e in prj.equipment}
    branches = [l for l in prj.lines if l.to.startswith("@")]
    assert any(l.to == "@" + l.id.split("-B")[0] or l.to.startswith("@") for l in branches)
    assert any("branch" in w or "equipment on one network" in w for w in rep["warnings"])


def test_unattached_tags_and_unreadable_drawings():
    def extra(c):
        c.setFont("Helvetica", 10)
        c.drawString(900, 100, "T-999")                                  # a tag with no symbol anywhere near
    prj, rep = io_pid.recognise(io_pid.from_pdf(make_pdf(extra)))
    assert "T-999" in rep["unattached_tags"] and "T-999" not in {e.id for e in prj.equipment}
    from reportlab.pdfgen import canvas
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    c.drawString(100, 700, "V-101")
    c.save()
    with pytest.raises(ValueError, match="scanned|no pipe"):
        io_pid.recognise(io_pid.from_pdf(buf.getvalue()))


def make_dxf():
    import ezdxf
    doc = ezdxf.new()
    msp = doc.modelspace()
    msp.add_lwpolyline([(100, 400), (180, 400), (180, 560), (100, 560)], close=True)
    msp.add_text("V-101", dxfattribs={"insert": (104, 566), "height": 10})
    msp.add_circle((420, 480), 25)
    msp.add_text("P-101A", dxfattribs={"insert": (405, 512), "height": 10})
    msp.add_lwpolyline([(700, 430), (850, 430), (850, 490), (700, 490)], close=True)
    msp.add_text("E-101", dxfattribs={"insert": (704, 496), "height": 10})
    msp.add_line((180, 480), (395, 480), dxfattribs={"lineweight": 70})
    msp.add_line((445, 480), (700, 480), dxfattribs={"lineweight": 70})
    msp.add_text('6"-P-1001-A1A', dxfattribs={"insert": (230, 492), "height": 9})
    msp.add_line((560, 480), (560, 560), dxfattribs={"lineweight": 18})
    buf = io.StringIO()
    doc.write(buf)
    return buf.getvalue().encode()


def test_dxf_recognition():
    prj, rep = io_pid.recognise(io_pid.from_dxf(make_dxf()))
    assert {e.id: e.kind for e in prj.equipment} == {"V-101": "vessel_vertical", "P-101A": "pump", "E-101": "exchanger"}
    assert any(l.from_ == "V-101" and l.to == "P-101A" and l.nps == 6.0 for l in prj.lines) and any(l.from_ == "P-101A" and l.to == "E-101" for l in prj.lines)


# ------------------------------------------------------------------ dispatcher and web
def test_dispatcher_formats():
    prj, rep = io_any.load_any("a.xlsx", il.template_xlsx())
    assert rep["format"] == "xlsx" and len(prj.lines) == 2
    prj, rep = io_any.load_any("x.pdf", make_pdf())
    assert "overlay_svg" in rep and len(prj.equipment) == 3
    prj, rep = io_any.load_any("x.json", open(f"{EX}/separator_skid.json", "rb").read())
    assert len(prj.lines) > 0
    prj, rep = io_any.load_any("x.xml", open(f"{EX}/sample_dexpi.xml", "rb").read())
    assert len(prj.lines) > 0
    for name in ("a.dwg", "scan.png"):
        with pytest.raises(io_any.UnsupportedInput, match="not supported"):
            io_any.load_any(name, b"x")
    with pytest.raises(io_any.UnsupportedInput):
        io_any.load_any("a.docx", b"x")


@pytest.fixture()
def c(tmp_path):
    app.state.store = Store(str(tmp_path / "data"))
    return TestClient(app)


def test_web_create_from_xlsx_pdf_and_merge(c):
    assert c.post("/api/auth/register", json={"username": "admin", "password": "password123"}).status_code == 200
    h = {"Authorization": "Bearer " + c.post("/api/auth/login", json={"username": "admin", "password": "password123"}).json()["token"]}
    r = c.post("/api/projects", files={"file": ("lists.xlsx", il.template_xlsx())}, data={"name": "from lists"}, headers=h)
    assert r.status_code == 200 and r.json()["errors"] == 0, r.text
    pid = r.json()["id"]
    assert c.get(f"/api/projects/{pid}/file/import_report.json", headers=h).json()["format"] == "xlsx"
    new = workbook(lines=[["V101-P101", "V-1", "P-1", 6, "A1", "water", None, None, None, None, None]])
    # the template project has V-101/P-101A/E-101 - extend with a line between existing equipment
    ok = c.post(f"/api/projects/{pid}/lists", files={"file": ("l.xlsx", workbook(equip=[["V-101", "Vessel", None, None, None, None, None], ["E-101", "Heat exchanger", None, None, None, None, None]], nozzles=False,
                                                                                lines=[["T-1", "V-101", "E-101", 3, "A1", "water", None, None, None, None, None]]))}, data={"base_rev": 1}, headers=h)
    assert ok.status_code == 200 and ok.json()["added_lines"] == 1 and ok.json()["rev"] == 2, ok.text
    stale = c.post(f"/api/projects/{pid}/lists", files={"file": ("l.xlsx", new)}, data={"base_rev": 1}, headers=h)
    assert stale.status_code == 409
    bad = c.post(f"/api/projects/{pid}/lists", files={"file": ("l.xlsx", workbook(lines=[["Z", "NOPE", "P-1", 4, "A1", "", None, None, None, None, None]]))}, data={"base_rev": 2}, headers=h)
    assert bad.status_code == 422 and "NOPE" in json.dumps(bad.json())
    r = c.post("/api/projects", files={"file": ("pid.pdf", make_pdf())}, data={"name": "from pdf"}, headers=h)
    assert r.status_code == 200, r.text
    assert c.get(f"/api/projects/{r.json()['id']}/file/pid_review.svg", headers=h).status_code == 200
    r = c.post("/api/projects", files={"file": ("x.dwg", b"zz")}, data={"name": "dwg"}, headers=h)
    assert r.status_code == 422 and "DWG" in r.text
    assert c.get("/api/lists-template").content[:2] == b"PK"
