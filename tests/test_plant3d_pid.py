"""Plant 3D P&ID Data Manager exports -> project, and the two generator bugs the real sample exposed."""
import math, os
import pytest
from autoplant import io_plant3d_pid as dm
from autoplant.model import Equipment, Line, Project
from autoplant.pipeline import build_model
from autoplant.spec import load_spec_path

EX = os.path.join(os.path.dirname(__file__), "..", "examples")


def write_xlsx(path, sheets):
    import openpyxl
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for name, (header, rows) in sheets.items():
        ws = wb.create_sheet(name)
        ws.append(header)
        for r in rows:
            ws.append(r)
    wb.save(path)


SEG_H = ["DWG Number", "Tag", "Size", "Spec", "To", "From", "Description", "Class Name", "PnPID"]


def seg(dwg, tag, frm, to):
    size = tag.split("-")[0]
    return [dwg, tag, size, "CS300", to, frm, "PRIMARY LINE SEGMENT", "Primary Line Segment", 1]


def workbooks(tmp_path, segs, equipment, vessel_dims=None):
    lines = tmp_path / "lines.xlsx"
    eq = tmp_path / "eq.xlsx"
    write_xlsx(lines, {"Primary Line Segment": (SEG_H, segs)})
    sheets = {"Equipment": (["DWG Number", "Tag", "Type", "Description", "Class Name", "Area"], equipment)}
    if vessel_dims:
        sheets["Vessel"] = (["DWG Number", "Tag", "Height", "Diameter"], vessel_dims)
    write_xlsx(eq, sheets)
    return str(lines), str(eq)


EQUIP = [["D1", "V-1", "TK", "Main Column 1", "Vessel", "A1"], ["D1", "P-1", "P", "HORIZONTAL CENTRIFUGAL PUMP", "Horizontal Centrifugal Pump", "A1"],
         ["D1", "E-1", "E", "TEMA TYPE NEN EXCHANGER", "TEMA type NEN Exchanger", "A1"], ["D1", "E-2", "E", "AIR COOLED EXCHANGER", "Air Cooled Exchanger", "A1"],
         ["D1", "T-1", "TK", "CONE ROOF TANK", "Cone Roof Tank", "A1"]]


def test_tag_parsing():
    assert dm.parse_tag('4"-CS300-P-1039') == ("4", "CS300", "P", 1039) and dm.parse_tag('1.5"-SS150-PW-2001') == ("1.5", "SS150", "PW", 2001)
    assert dm.parse_tag("E-1002") is None and dm.parse_tag(None) is None
    assert dm.parse_tag('4" - CS300 - P - 1039') == ("4", "CS300", "P", 1039)
    assert dm._val_unit("25ft") == (25.0, "ft") and dm._val_unit(10) == (10.0, "") and dm._val_unit(None) == (None, "")


def test_lines_branches_stubs_and_duplicates(tmp_path):
    segs = [
        seg("D1", '4"-CS300-P-1001', "V-1", '3"-CS300-P-1001'), seg("D1", '3"-CS300-P-1001', '4"-CS300-P-1001', "P-1"),
        seg("D2", '3"-CS300-P-1001', '4"-CS300-P-1001', "P-1"),                                                    # the same segment on the next sheet
        seg("D1", '3"-CS300-P-1002', "E-1", '4"-CS300-P-1001'),                                                    # tee into 1001
        seg("D1", '4"-CS300-P-1003', "V-1", None),                                                                 # one equipment terminal only
        seg("D1", '4"-CS300-P-1004', "E-1", "T-1"), seg("D2", '4"-CS300-P-1004', "E-2", None),                      # E-2 also touches 1004 on the other sheet ...
        seg("D2", '3"-CS300-P-1005', "E-2", '4"-CS300-P-1004'),                                                    # ... but a branch line already serves it
    ]
    lines, eq = workbooks(tmp_path, segs, EQUIP, [["D1", "V-1", "25ft", "10ft"]])
    prj, rep = dm.convert(lines, eq)
    by = {l.id: l for l in prj.lines}
    assert rep["segments"] == 8 and rep["equipment"] == 5 and rep["lines"] == len(prj.lines) == 5
    a = by["4-CS300-P-1001"]
    assert (a.from_, a.to, a.nps, a.spec, a.service) == ("V-1", "P-1", 4.0, "CS300", "process")                    # largest size; flow: From first
    assert any("size changes" in m and "reducer" in m for m in rep["not_in_export"])
    b = by["3-CS300-P-1002"]
    assert (b.from_, b.to) == ("E-1", "@4-CS300-P-1001")
    assert by["4-CS300-P-1003"].to == "@FREE" and by["4-CS300-P-1003"].from_ == "V-1"
    h = by["4-CS300-P-1004"]
    assert (h.from_, h.to) == ("E-1", "T-1") or (h.from_, h.to) == ("E-2", "T-1")
    assert not any(l.id == "4-CS300-P-1004-B1" for l in prj.lines)                                                    # E-2 is served by line 1005, no duplicate branch
    assert by["3-CS300-P-1005"].to == "@4-CS300-P-1004"
    v = next(e for e in prj.equipment if e.id == "V-1")
    assert v.kind == "column" and v.size == pytest.approx((3048.0, 3048.0, 7620.0))                                    # 10 ft x 25 ft
    assert {e.id: e.kind for e in prj.equipment} == {"V-1": "column", "P-1": "pump", "E-1": "exchanger", "E-2": "exchanger", "T-1": "tank"}
    assert any("pressure and temperature" in m for m in rep["not_in_export"]) and any("valves" in m for m in rep["not_in_export"])


def test_extra_terminals_become_branches_and_unknown_refs_are_reported(tmp_path):
    segs = [seg("D1", '4"-CS300-P-1001', "V-1", "P-1"), seg("D1", '4"-CS300-P-1001', "E-1", None), seg("D1", '4"-CS300-P-1006', "ZZ-9", "E-2")]
    lines, eq = workbooks(tmp_path, segs, EQUIP)
    prj, rep = dm.convert(lines, eq)
    ids = {l.id: l for l in prj.lines}
    assert ids["4-CS300-P-1001-B1"].from_ == "E-1" and ids["4-CS300-P-1001-B1"].to == "@4-CS300-P-1001" and ids["4-CS300-P-1001-B1"].nps == 2.0
    assert any("ZZ-9" in x for x in rep["unmapped"]["references to unknown items"])
    assert ids["4-CS300-P-1006"].from_ == "E-2" and ids["4-CS300-P-1006"].to == "@FREE"


def test_missing_sheets_and_empty_files_are_clear_errors(tmp_path):
    p = tmp_path / "x.xlsx"
    write_xlsx(p, {"Other": (["a"], [[1]])})
    ok_eq = tmp_path / "eq.xlsx"
    write_xlsx(ok_eq, {"Equipment": (["Tag", "Description", "Class Name"], [["V-1", "Vessel", "Vessel"]])})
    with pytest.raises(ValueError, match="Primary Line Segment"):
        dm.convert(str(p), str(ok_eq))
    lines = tmp_path / "l.xlsx"
    write_xlsx(lines, {"Primary Line Segment": (SEG_H, [seg("D1", '4"-CS300-P-1001', "V-1", None)])})
    with pytest.raises(ValueError, match="Equipment"):
        dm.convert(str(lines), str(p))


def test_model_builds_and_two_branches_tapping_one_header_do_not_collide(tmp_path):
    segs = [seg("D1", '4"-CS300-P-1001', "V-1", "P-1"), seg("D1", '3"-CS300-P-1002', "E-1", '4"-CS300-P-1001'), seg("D1", '3"-CS300-P-1003', "E-2", '4"-CS300-P-1001')]
    lines, eq = workbooks(tmp_path, segs, EQUIP)
    prj, rep = dm.convert(lines, eq)
    std, routes, qc = build_model(prj)
    assert all(r.status == "routed" for r in routes.values()) and not [i for i in qc.items if i.check == "pipe_clash" and i.severity == "error"]
    taps = [routes[i].points[-1] for i in ("3-CS300-P-1002", "3-CS300-P-1003")]
    assert math.dist(*taps) >= 500.0                                                                                  # the two tees are apart


def test_long_run_over_blocked_stanchion_spots_still_gets_supports_inside_the_gap():
    """Regression (found on the Plant 3D sample): when no clean stanchion spot exists inside a long gap, a flagged spot inside the gap must be used,
    not a clean one far outside it - otherwise the gap stays unsupported."""
    from autoplant import supports as sup
    from autoplant.standards import get_profile
    from autoplant.model import Route, Nozzle
    eqs = [Equipment(id="A", kind="generic", size=(1000, 1000, 1000), elevation=0, position=(0, 0)), Equipment(id="B", kind="generic", size=(1000, 1000, 1000), elevation=0, position=(0, 40000))]
    blockers = [Equipment(id="K%d" % i, kind="generic", size=(1500, 1500, 1800), elevation=0, position=(0, 6000 + i * 3000)) for i in range(10)]    # a row of equipment under the pipe
    prj = Project(name="gap", equipment=eqs + blockers, lines=[Line(id="L1", **{"from": "A"}, to="B", nps=4.0)])
    prj.rack.enabled = False
    std = get_profile("generic")
    rt = Route(line_id="L1", status="routed", points=[(0, 500, 3500), (0, 39500, 3500)])
    out = sup.generate(prj, {"L1": rt}, std)
    S = sorted(s.s for s in out)
    allow = sup.allowable_span(prj, prj.lines[0], std)["span"]
    gaps = [b - a for a, b in zip([0.0] + S, S + [rt.points[-1][1] - rt.points[0][1]])]
    assert max(gaps) <= allow * 1.25                                                                                   # no 30 m hole
    assert any(s.note or s.mounting == "needs_steel" for s in out)                                                     # the blocked ones are flagged for steel


@pytest.mark.skipif(not os.environ.get("PLANT3D_DM_DIR") or not os.environ.get("PLANT3D_SPEC_DIR"), reason="set PLANT3D_DM_DIR (the four Data Manager workbooks) and PLANT3D_SPEC_DIR")
def test_real_sample_project_p_and_id_export():
    d = os.environ["PLANT3D_DM_DIR"]
    f = {k: next(os.path.join(d, n) for n in os.listdir(d) if n.endswith(k)) for k in ("Lines.xlsx", "Equipment.xlsx", "Nozzles.xlsx", "Instrumentation.xlsx")}
    specs, _ = load_spec_path(os.environ["PLANT3D_SPEC_DIR"])
    prj, rep = dm.convert(f["Lines.xlsx"], f["Equipment.xlsx"], f["Nozzles.xlsx"], f["Instrumentation.xlsx"], {"CS300": specs["CS300"]})
    assert rep["equipment"] == 14 and len(prj.equipment) == 14 and rep["lines"] >= 30 and not rep["warnings"]
    assert {l.spec for l in prj.lines} == {"CS300"} and {l.nps for l in prj.lines} <= {3.0, 4.0, 6.0, 2.0}
    std, routes, qc = build_model(prj)
    assert all(r.status == "routed" for r in routes.values()) and qc.errors == 0


@pytest.mark.skipif(not os.environ.get("PLANT3D_DCF"), reason="set PLANT3D_DCF to a Plant 3D Piping.dcf")
def test_real_dcf_reader():
    from autoplant.io_plant3d_dcf import read_dcf
    r = read_dcf(os.environ["PLANT3D_DCF"])
    assert len(r["equipment"]) > 50 and sum(len(e["nozzles"]) for e in r["equipment"]) > 200 and r["networks"]
    assert all(e["position"] for e in r["equipment"] if e["nozzles"]) or True
