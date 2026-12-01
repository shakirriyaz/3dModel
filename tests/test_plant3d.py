"""Plant 3D spec files (.pspx / .pspc) and the PCF reader."""
import io, math, os, sqlite3, tempfile, zipfile
import pytest
from autoplant import io_plant3d as p3, io_pcf, spec as sp
from autoplant.io_neutral import load_project
from autoplant.pipeline import build_model, run
from autoplant.export import pcf as pcf_writer

EX = os.path.join(os.path.dirname(__file__), "..", "examples")


# ------------------------------------------------------------------ builders for small, controlled files
def make_pspc(rows):
    """rows: list of (table, extra-columns dict, EngineeringItems dict). Builds a SQLite file with the tables the reader uses."""
    path = tempfile.mktemp(suffix=".pspc")
    c = sqlite3.connect(path)
    ei_cols = ["PnPID", "PartFamilyLongDesc", "ItemCode", "NominalDiameter", "NominalUnit", "MatchingPipeOd", "PressureClass", "Schedule", "WallThickness", "EndType", "LengthUnit", "Material", "Facing", "Weight"]
    c.execute("create table EngineeringItems (" + ", ".join(ei_cols) + ")")
    tables = {"Pipe": ["PnPID", "Length"], "Elbow": ["PnPID", "PathAngle", "CurveRadius"], "Valve": ["PnPID", "Length", "ValveBodyType"], "Reducer": ["PnPID", "Length"], "Flange": ["PnPID"],
              "Tee": ["PnPID"], "Olet": ["PnPID", "PartSubType"], "Gasket": ["PnPID"]}
    for t, cols in tables.items():
        c.execute(f'create table "{t}" (' + ", ".join(cols) + ")")
    for i, (t, extra, ei) in enumerate(rows, 1):
        c.execute("insert into EngineeringItems (" + ",".join(["PnPID"] + list(ei)) + ") values (" + ",".join("?" * (1 + len(ei))) + ")", [i] + list(ei.values()))
        cols = ["PnPID"] + list(extra)
        c.execute(f'insert into "{t}" (' + ",".join(cols) + ") values (" + ",".join("?" * len(cols)) + ")", [i] + list(extra.values()))
    c.commit()
    c.close()
    data = open(path, "rb").read()
    os.remove(path)
    return data


def item(desc, nd, **kw):
    return {"PartFamilyLongDesc": desc, "ItemCode": kw.pop("code", "X-1"), "NominalDiameter": nd, "NominalUnit": "in", "LengthUnit": "in", **kw}


PSPC = make_pspc([
    ("Pipe", {"Length": 0}, item("PIPE, SEAMLESS, PE, ASME B36.10, ASTM A106 Gr B SMLS, Sch 80", 2, MatchingPipeOd=2.375, Schedule="80", Material="CS")),
    ("Pipe", {"Length": 0}, item("PIPE, SEAMLESS, PE, ASME B36.10, ASTM A106 Gr B SMLS, Sch 40", 6, MatchingPipeOd=6.625, Schedule="40", Material="CS")),
    ("Elbow", {"PathAngle": 90.0, "CurveRadius": 9.0}, item("ELL 90 LR, BW, ASME B16.9, ASTM A234 Gr WPB SMLS, Sch 40", 6, code="E6")),
    ("Elbow", {"PathAngle": 45.0, "CurveRadius": 9.0}, item("ELL 45 LR, BW, ASME B16.9, ASTM A234 Gr WPB SMLS, Sch 40", 6)),
    ("Valve", {"Length": 15.5, "ValveBodyType": "Gate"}, item("Gate Valve, Solid Wedge, 600 LB, RF, ASME B16.10, Hand Wheel", 6, code="GV6", PressureClass="600", EndType="FL", Facing="RF")),
    ("Valve", {"Length": 14.0, "ValveBodyType": "Gate"}, item("Gate Valve, Solid Wedge, 600 LB, BW, ASME B16.10, Hand Wheel", 6, PressureClass="600", EndType="BV")),
    ("Valve", {"Length": 10.0, "ValveBodyType": "Check"}, item("Check Valve, Swing, 600 LB, RF", 2, PressureClass="600", EndType="FL")),
    ("Reducer", {"Length": 5.0}, item("REDUCER (CONC), BW, ASME B16.9, ASTM A234 Gr WPB SMLS, Sch 40", 6)),
    ("Flange", {}, item("FLANGE WN, 600 LB, RF, ASME B16.5, ASTM A105", 6, PressureClass="600")),
    ("Tee", {}, item("TEE, BW, ASME B16.9, ASTM A234 Gr WPB SMLS, Sch 40", 6)),
])

BRANCH = """<SpecificationBranchTable><BranchSymbols>
<BranchSymbol><Name>T001</Name><Description>Tee, BW</Description><BranchPartReferences><BranchPartReference><PartReference PartType="Tee" PartFamilyName="TEE"/></BranchPartReference></BranchPartReferences></BranchSymbol>
<BranchSymbol><Name>T002</Name><Description>Tee, reduced, BW</Description><BranchPartReferences/></BranchSymbol>
<BranchSymbol><Name>S001</Name><Description>Stub-In, PE</Description><BranchPartReferences/></BranchSymbol>
<BranchSymbol><Name>O001</Name><Description>Weldolet, BW</Description><BranchPartReferences/></BranchSymbol></BranchSymbols>
<Branches>
<BranchTableItem><Header Units="in" Value="6"/><Branch Units="in" Value="6"/><BranchOptions><BranchSymbol>T001</BranchSymbol></BranchOptions></BranchTableItem>
<BranchTableItem><Header Units="in" Value="6"/><Branch Units="in" Value="4"/><BranchOptions><BranchSymbol>T002</BranchSymbol></BranchOptions></BranchTableItem>
<BranchTableItem><Header Units="in" Value="6"/><Branch Units="in" Value="2"/><BranchOptions><BranchSymbol>O001</BranchSymbol></BranchOptions></BranchTableItem>
<BranchTableItem><Header Units="in" Value="2"/><Branch Units="in" Value="1"/><BranchOptions><BranchSymbol>S001</BranchSymbol></BranchOptions></BranchTableItem>
</Branches></SpecificationBranchTable>"""
PARTS = """<SpecificationPartUsePriorities><PartUsePriorites>
<PartTypeUsePriority><PartType>Elbow</PartType><ND Units="in" Value="1"/><PartFamilyUseOrder><PartFamilyName PartType="Elbow" PartFamilyName="ELL 90, 3000 LB, SW, ASME B16.11, ASTM A105"/></PartFamilyUseOrder></PartTypeUsePriority>
<PartTypeUsePriority><PartType>Elbow</PartType><ND Units="in" Value="6"/><PartFamilyUseOrder><PartFamilyName PartType="Elbow" PartFamilyName="ELL 90 LR, BW, ASME B16.9, ASTM A234 Gr WPB SMLS, Sch 40"/></PartFamilyUseOrder></PartTypeUsePriority>
<PartTypeUsePriority><PartType>Tee</PartType><ND Units="in" Value="8"/><PartFamilyUseOrder><PartFamilyName PartType="Tee" PartFamilyName="TEE, BW, ASME B16.9, ASTM A234 Gr WPB SMLS, Sch 80"/></PartFamilyUseOrder></PartTypeUsePriority>
<PartTypeUsePriority><PartType>Valve</PartType><ND Units="in" Value="1"/><PartFamilyUseOrder><PartFamilyName PartType="Valve" PartFamilyName="Ball Valve, Long Pattern, 300 LB, RF, ASME B16.10"/></PartFamilyUseOrder></PartTypeUsePriority>
<PartTypeUsePriority><PartType>Gasket</PartType><ND Units="in" Value="6"/><PartFamilyUseOrder><PartFamilyName PartType="Gasket" PartFamilyName="GASKET, SWG, 300 LB"/></PartFamilyUseOrder></PartTypeUsePriority>
</PartUsePriorites></SpecificationPartUsePriorities>"""


def make_pspx():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("content/branchtable.xml", BRANCH)
        z.writestr("content/PartUsePriorities.xml", PARTS)
    return buf.getvalue()


# ------------------------------------------------------------------ specs
def test_pspc_dimensions_units_and_selection():
    spec, issues = p3.build_spec("CS600", None, PSPC)
    assert spec.rating == "600#" and spec.elbow_type == "LR"
    pipe = {r.nps: r for r in spec.pipe}
    assert pipe[2.0].od == pytest.approx(2.375 * 25.4, abs=0.01) and pipe[2.0].schedule == "80" and pipe[2.0].wall == pytest.approx(5.54)         # B36.10M Sch 80
    assert pipe[6.0].wall == pytest.approx(7.11) and spec.material.startswith("ASTM A106")
    el = [f for f in spec.fittings if f.kind == "elbow90"]
    assert len(el) == 1 and el[0].takeoff == pytest.approx(9.0 * 25.4) and [f for f in spec.fittings if f.kind == "elbow45"][0].takeoff == pytest.approx(228.6)
    v = {(x.type, x.nps): x for x in spec.valves}
    assert v[("gate", 6.0)].ftf == pytest.approx(15.5 * 25.4) and v[("gate", 6.0)].end == "FLG" and v[("gate", 6.0)].rating == "600#"      # the flanged body is preferred
    assert v[("check", 2.0)].ftf == pytest.approx(254.0)
    assert [f.takeoff for f in spec.fittings if f.kind == "reducer"] == [pytest.approx(127.0)] and any(f.kind == "tee" for f in spec.fittings)
    assert spec.flanges[0].type == "WN" and spec.flanges[0].rating == "600#"
    assert any("corrosion allowance" in i.message for i in issues)
    assert any("no .pspx" in i.message for i in issues)


def test_pspx_branch_table_and_pspx_only_fallbacks():
    spec, issues = p3.build_spec("CS300", make_pspx(), None)
    br = {(b.header_nps, b.branch_nps): b.type for b in spec.branches}
    assert br == {(6.0, 6.0): "tee", (6.0, 4.0): "reducing_tee", (6.0, 2.0): "weldolet", (2.0, 1.0): "stub_in"}
    pipe = {r.nps: r for r in spec.pipe}
    assert pipe[1.0].schedule == "80" and pipe[1.0].wall == pytest.approx(4.55)                 # socket-weld small bore -> Sch 80
    assert pipe[6.0].schedule == "40" and pipe[6.0].wall == pytest.approx(7.11) and pipe[8.0].schedule == "80"       # taken from the family names
    assert spec.rating == "300#" and spec.material == "ASTM A106 Gr.B"
    assert any(v.type == "ball" and v.nps == 1.0 and v.rating == "300#" for v in spec.valves)
    msgs = " | ".join(i.message for i in issues)
    assert "only the .pspx" in msgs and "A106 Gr B from the carbon-steel fitting" in msgs
    both, _ = p3.build_spec("CS600", make_pspx(), PSPC)
    assert len(both.branches) == 4 and both.valves and both.fittings


def test_loading_through_the_normal_spec_entry_points(tmp_path):
    specs, rep = sp.load_spec("CS600.pspc", PSPC)
    assert rep.ok and list(specs) == ["CS600"]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("Spec_Sheets/CS600.pspc", PSPC)
        z.writestr("Spec_Sheets/CS600.pspx", make_pspx())
        z.writestr("Spec_Sheets/Instrumentation Metric.pspx", make_pspx())
    specs, rep = sp.load_spec("specs.zip", buf.getvalue())
    assert list(specs) == ["CS600"] and rep.classes["CS600"]["complete"] and any("skipped" in i.message for i in rep.issues)
    (tmp_path / "CS600.pspc").write_bytes(PSPC)
    (tmp_path / "SS300.pspx").write_bytes(make_pspx())
    specs, rep = sp.load_spec_path(str(tmp_path))
    assert sorted(specs) == ["CS600", "SS300"] and not rep.classes["SS300"]["complete"]
    bad = sp.load_spec("X.pspc", b"not a database")
    assert not bad[1].ok
    other = tempfile.mktemp(suffix=".pspc")
    c = sqlite3.connect(other)
    c.execute("create table t (a)")
    c.commit(), c.close()
    specs, rep = sp.load_spec("Y.pspc", open(other, "rb").read())
    assert not rep.ok and any("compiled spec" in i.message or "Y" in i.message for i in rep.issues)


def test_imported_plant3d_class_drives_a_model():
    spec, _ = p3.build_spec("CS600", make_pspx(), PSPC)
    prj = load_project(f"{EX}/separator_skid.json")
    prj.specs = {"A1": spec.model_copy(update={"code": "A1"})}
    for l in prj.lines:
        l.nps = 6.0
        l.valves = ["gate"]
    std, routes, rep = build_model(prj)
    assert all(r.status == "routed" for r in routes.values())
    view = prj.spec_view("A1")
    assert view.takeoff(6.0) == pytest.approx(228.6) and view.valve_ftf("gate", 6.0) == pytest.approx(15.5 * 25.4) and view.wall(6.0) == pytest.approx(7.11)
    assert not [i for i in rep.items if i.check in ("valve_not_in_spec", "size_not_in_spec") and i.severity == "error"]


def test_specs_without_valves_wall_data_or_elbow_radius_still_import():
    path = tempfile.mktemp(suffix=".pspc")
    open(path, "wb").write(PSPC)
    c = sqlite3.connect(path)
    c.execute("drop table Valve")                                                       # grooved / plastic classes have no valve table
    c.execute("update Elbow set CurveRadius = NULL")                                    # ... and no elbow radius
    c.execute("update EngineeringItems set Schedule = NULL, WallThickness = 0 where PartFamilyLongDesc like 'PIPE%'")          # DIN / plastic: outside diameter only
    c.commit(), c.close()
    data = open(path, "rb").read()
    os.remove(path)
    spec, issues = p3.build_spec("DIN10", None, data)
    assert spec is not None and spec.valves == [] and not [f for f in spec.fittings if f.kind.startswith("elbow")]
    msgs = [i.message for i in issues]
    assert any("has no valves" in m for m in msgs) and sum("wall thickness / schedule" in m for m in msgs) == 1               # one warning per class, not one per size
    assert {r.wall for r in spec.pipe} <= {5.49, 7.11, 3.91}                                                                  # the Sch 40 fallback is flagged, not silent


@pytest.mark.skipif(not os.environ.get("PLANT3D_SPEC_DIR"), reason="set PLANT3D_SPEC_DIR to the Plant 3D Spec_Sheets folder to run")
def test_real_sample_project_specs():
    specs, rep = sp.load_spec_path(os.environ["PLANT3D_SPEC_DIR"])
    assert rep.ok and {"CS300", "CS600", "SS150"} <= set(specs)
    cs600 = specs["CS600"]
    assert cs600.rating == "600#" and {r.nps for r in cs600.pipe} >= {0.5, 4.0, 24.0}
    e4 = next(f for f in cs600.fittings if f.kind == "elbow90" and f.nps == 4.0)
    assert e4.takeoff == pytest.approx(6.0 * 25.4)                                     # 4 in long-radius elbow, centre to end 6 in
    if specs["CS300"].valves and rep.classes["CS300"]["complete"]:                     # with CS300.pspc present: ASME B16.10 class 300 gate valve NPS 4 = 12 in face to face
        g = next(v for v in specs["CS300"].valves if v.type == "gate" and v.nps == 4.0)
        assert g.ftf == pytest.approx(12.0 * 25.4) and g.rating == "300#"


# ------------------------------------------------------------------ PCF
SAMPLE = """ISOGEN-FILES  ISOCONFIG.FLS
UNITS-BORE  INCH
UNITS-CO-ORDS  INCH
UNITS-WEIGHT  LBS
PIPELINE-REFERENCE    L-1
    PIPING-SPEC  CS300
END-POSITION-NULL
    CO-ORDS          0.0    0.0    100.0
PIPE
    END-POINT        0.0    0.0    100.0    4.0
    END-POINT        0.0    0.0    130.0    4.0
    ITEM-CODE  CS300-1001
ELBOW
    END-POINT        0.0    0.0    130.0    4.0  BW
    END-POINT        6.0    0.0    136.0    4.0  BW
    CENTRE-POINT     0.0    0.0    136.0
    SKEY  ELBW
    ITEM-CODE  CS300-280
PIPE
    END-POINT        6.0    0.0    136.0    4.0
    END-POINT        26.0   0.0    136.0    4.0
VALVE
    END-POINT        26.0   0.0    136.0    4.0
    END-POINT        35.0   0.0    136.0    4.0
    SKEY  VLFL
    ITEM-DESCRIPTION  Gate Valve, Solid Wedge, 300 LB
PIPE
    END-POINT        35.0   0.0    136.0    4.0
    END-POINT        60.0   0.0    136.0    4.0
SUPPORT
    CO-ORDS          15.0   0.0    136.0   0.0
MATERIALS
ITEM-CODE CS300-1001
"""


def test_pcf_units_geometry_and_quantities():
    (ln,) = io_pcf.read_pcf(SAMPLE)
    assert ln.ref == "L-1" and ln.spec == "CS300" and ln.scale == 25.4
    s = ln.summary()
    assert s["pipe_length_mm"] == pytest.approx((30 + 20 + 25) * 25.4) and s["pieces"] == 3 and s["elbows"] == 1 and s["bends"] == 1
    assert s["bores_in"] == [pytest.approx(101.6)]
    pl = s["polyline"]
    assert len(pl) == 3 and pl[0] == pytest.approx((0, 0, 100 * 25.4)) and pl[1] == pytest.approx((0, 0, 136 * 25.4)) and pl[2] == pytest.approx((60 * 25.4, 0, 136 * 25.4))     # the elbow corner is the vertex
    assert s["route_length_mm"] == pytest.approx((36 + 60) * 25.4)
    v = s["valves"][0]
    assert v["type"] == "gate" and v["pos"] == pytest.approx((30.5 * 25.4, 0, 136 * 25.4)) and v["bore"] == pytest.approx(101.6)
    assert s["supports"] == [pytest.approx((15 * 25.4, 0, 136 * 25.4))]
    assert s["terminals"][1] == pytest.approx((60 * 25.4, 0, 136 * 25.4))


def test_pcf_metric_multiple_pipelines_and_tolerance():
    txt = "UNITS-BORE MM\nUNITS-CO-ORDS MM\nPIPELINE-REFERENCE A\n    PIPING-SPEC X\nPIPE\n    END-POINT 0 0 0 100\n    END-POINT 1000 0 0 100\nPIPELINE-REFERENCE B\nPIPE\n    END-POINT 0 0 0 50\n    END-POINT 0 500 0 50\n"
    a, b = io_pcf.read_pcf(txt)
    assert a.summary()["pipe_length_mm"] == pytest.approx(1000) and b.summary()["pipe_length_mm"] == pytest.approx(500) and b.units["UNITS-CO-ORDS"] == "MM"
    assert io_pcf.read_pcf("") == [] and io_pcf.read_pcf("UNITS-BORE MM\n") == []


@pytest.mark.parametrize("example", ["separator_skid.json", "three_units_rack.json"])
def test_roundtrip_with_our_own_pcf_export(example):
    prj = load_project(f"{EX}/{example}")
    std, routes, rep = build_model(prj)
    checked = 0
    for ln in prj.lines:
        rt = routes[ln.id]
        if rt.status != "routed" or ln.is_stub or ln.branch_of:
            continue
        (rd,) = io_pcf.read_pcf(pcf_writer.line_pcf(prj, ln, rt))
        s = rd.summary()
        assert s["ref"] == ln.id and s["bends"] == len(rt.points) - 2 and s["elbows"] == len(rt.points) - 2
        assert s["route_length_mm"] == pytest.approx(sum(math.dist(a, b) for a, b in zip(rt.points, rt.points[1:])), rel=1e-3)
        assert s["terminals"][0] == pytest.approx(rt.points[0], abs=1.0) and s["terminals"][1] == pytest.approx(rt.points[-1], abs=1.0)
        assert len(s["valves"]) == len(ln.valves) and {v["type"] for v in s["valves"]} <= set(ln.valves) | {"gate"}
        mine = [sp_ for sp_ in prj.supports if sp_.line == ln.id]
        assert len(s["supports"]) == len(mine)
        checked += 1
    assert checked > 3
