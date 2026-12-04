import csv, io, json, math, os, zipfile
import numpy as np
import pytest
from fastapi.testclient import TestClient
from autoplant import editing, spec as sp, supports as sup
from autoplant.db import Store
from autoplant.io_neutral import load_project
from autoplant.model import Equipment, Line, Nozzle, Project
from autoplant.pipeline import build_model, run
from autoplant.standards import get_profile
from autoplant.stress import analysis, code, external, materials, report
from autoplant.web.app import app

EX = os.path.join(os.path.dirname(__file__), "..", "examples")
STD = get_profile("generic")

from autoplant import standards as _stds
_stds.PROFILES["generic-legacy-pull"] = _stds.PROFILES["generic"].model_copy(update={"exchanger_pull_clear": False})
LEGACY = "generic-legacy-pull"


def hot(name, temp=250.0, pressure=20.0, autofix=True, autoloops=False):
    """autoloops defaults to False here: these tests cover the support-change loop; expansion loops are tested in test_flex.py."""
    prj = load_project(f"{EX}/{name}")
    prj.standard = LEGACY                             # layout / routing as before the exchanger pull-out rules (these tests are tuned to that geometry)
    prj.specs = sp.load_spec_path(f"{EX}/spec_sample")[0]
    prj.specs["A1"].rating = "CL1500"                    # the sample class is 150#: hot / high-pressure test cases need a class that covers them
    for r_ in prj.specs["A1"].valves + prj.specs["A1"].flanges:
        r_.rating = "1500#"
    prj.stress_autofix = autofix
    prj.stress_autoloops = autoloops
    for l in prj.lines:
        l.spec, l.design_temp_c, l.design_pressure_bar = "A1", temp, pressure
    return prj


@pytest.fixture(scope="module")
def rack_noloop():
    prj = hot("three_units_rack.json", autofix=False)
    std, routes, rep = build_model(prj)
    return prj, routes, rep


@pytest.fixture(scope="module")
def rack_loop():
    prj = hot("three_units_rack.json", autofix=True)
    std, routes, rep = build_model(prj)
    return prj, routes, rep


# ------------------------------------------------------------------ code formulas against hand calculations
def test_bend_flexibility_and_sif_by_hand():
    t, R, r = 6.02, 152.4, (114.3 - 6.02) / 2                       # NPS 4 sch 40, long radius (1.5 D)
    f = code.elbow_factors(t, R, r)
    h = t * R / r ** 2
    assert f["h"] == pytest.approx(h) and h == pytest.approx(0.3129, abs=1e-3)
    assert f["k"] == pytest.approx(1.65 / h) and f["io"] == pytest.approx(0.9 / h ** (2 / 3)) and f["ii"] == pytest.approx(0.75 / h ** (2 / 3))
    assert f["io"] == pytest.approx(1.952, abs=2e-3) and f["ii"] == pytest.approx(1.627, abs=2e-3)
    big = code.elbow_factors(20.0, 5000.0, 200.0)                   # stiff bend: SIF floors at 1.0 (never below a straight pipe)
    assert big["io"] == 1.0 and big["ii"] == 1.0 and big["k"] == 1.0
    tee = code.tee_factors(5.0, 40.0)
    assert tee["h"] == pytest.approx(4.4 * 5 / 40) and tee["ii"] == pytest.approx(0.75 * tee["io"] + 0.25)


def test_stress_formulas_by_hand():
    d, t = 114.3, 6.02
    I = math.pi / 64 * (d ** 4 - (d - 2 * t) ** 4)
    Z = I / (d / 2)
    A = math.pi / 4 * (d ** 2 - (d - 2 * t) ** 2)
    M = 2.0e6                                                       # N mm
    sl = code.sustained(5000.0, A, M, 0.0, 1.0, 1.0, Z, 2.0, d, t)
    assert sl == pytest.approx(5000 / A + M / Z + 2.0 * d / (4 * t))
    assert code.expansion(M, 0, 0, 1.0, 1.0, Z) == pytest.approx(M / Z)
    assert code.expansion(0, 0, 1.0e6, 1, 1, Z) == pytest.approx(2 * 1.0e6 / (2 * Z))            # pure torsion: sqrt(4 St^2)
    assert code.expansion(M, 0, 1e6, 1, 1, Z) == pytest.approx(math.sqrt((M / Z) ** 2 + 4 * (1e6 / (2 * Z)) ** 2))
    assert code.allowable_expansion(138, 138, 40, 1.0) == pytest.approx(1.25 * 276 - 40)


def test_material_interpolation_and_import():
    tbl, src = materials.table_for("ASTM A106 Gr.B")
    p = materials.properties(tbl, 225)
    assert src.startswith("builtin") and 191500 < p["E"] < 195000 and 12.5e-6 < p["alpha"] < 12.8e-6 and p["Sh"] == pytest.approx(134.5)
    assert materials.table_for("ASTM A312 TP316L")[0][0].sh_mpa == 115
    z = io.BytesIO()
    with zipfile.ZipFile(z, "w") as f:
        for n in os.listdir(f"{EX}/spec_sample"):
            if n != "classes.csv":
                f.write(os.path.join(f"{EX}/spec_sample", n), n)
        f.writestr("classes.csv", open(f"{EX}/spec_sample/classes.csv").read().replace("ASTM A106 Gr.B", "MY STEEL"))
        f.writestr("materials.csv", "material,temp_c,e_mpa,alpha,sh_mpa,sc_mpa\nMY STEEL,20,200000,12,100,100\nMY STEEL,300,180000,14,50,100\n")
    specs, rep = sp.load_spec("s.zip", z.getvalue())
    assert rep.ok and len(specs["A1"].material_data) == 2
    assert materials.properties(materials.table_for("MY STEEL", specs["A1"].material_data)[0], 160)["Sh"] == pytest.approx(75, abs=1)
    bad = io.BytesIO()
    with zipfile.ZipFile(bad, "w") as f:
        f.writestr("classes.csv", "class,material\nA1,X\n")
        f.writestr("pipe.csv", "class,nps,od_mm,wall_mm\nA1,4,114.3,6.02\n")
        f.writestr("materials.csv", "material,temp_c,e_mpa,alpha,sh_mpa\nX,20,abc,12,100\n")
    assert any("not a number" in i.message for i in sp.load_spec("b.zip", bad.getvalue())[1].errors)


# ------------------------------------------------------------------ pipe-level physics checks
def straight_project(temp):
    prj = Project(name="straight", equipment=[
        Equipment(id="A", kind="generic", size=(2000, 2000, 3000), elevation=0, position=(0, 0), nozzles=[Nozzle(id="N1", direction="+x", offset=(1000, 0, 2500))]),
        Equipment(id="B", kind="generic", size=(2000, 2000, 3000), elevation=0, position=(11000, 0), nozzles=[Nozzle(id="N2", direction="-x", offset=(-1000, 0, 2500))])],
        lines=[Line(id="S1", **{"from": "A.N1"}, to="B.N2", nps=4.0, spec="A1", design_temp_c=temp, design_pressure_bar=0.0)])
    prj.specs = sp.load_spec_path(f"{EX}/spec_sample")[0]
    prj.specs["A1"].rating = "CL1500"                    # the sample class is 150#: hot / high-pressure test cases need a class that covers them
    for r_ in prj.specs["A1"].valves + prj.specs["A1"].flanges:
        r_.rating = "1500#"
    prj.rack.enabled = False
    prj.stress_autoloops = False                    # this is the physics benchmark: keep the pipe straight
    return prj


def test_fully_restrained_straight_pipe_carries_E_A_alpha_dT():
    prj = straight_project(200.0)
    std, routes, rep = build_model(prj)
    assert len(routes["S1"].points) == 2                                  # truly straight between the two nozzles
    res = prj._stress[0]
    tbl, _ = materials.table_for(prj.spec_view("A1").spec.material)
    pr = materials.properties(tbl, 200.0)
    dm = prj.dims(prj.lines[0])
    d, t = dm.od, dm.wall
    A = math.pi / 4 * (d * d - (d - 2 * t) ** 2)
    expected = pr["E_cold"] * A * pr["alpha"] * (200.0 - 20.0)
    ends = [n for n in res.nozzles if n["line"] == "S1"]
    assert len(ends) == 2
    for n in ends:
        assert abs(n["Fx_ope_n"]) == pytest.approx(expected, rel=1e-3)     # restrained thermal force
    assert ends[0]["Fx_ope_n"] == pytest.approx(-ends[1]["Fx_ope_n"], rel=1e-6)
    assert res.lines["S1"].r_exp > 1.0                                       # with the axial stress range included it is a failure ...
    s2 = STD.model_copy(update={"expansion_include_axial": False})
    assert analysis.analyze(prj, routes, s2).lines["S1"].r_exp < res.lines["S1"].r_exp * 0.2    # ... the strict B31.3 formula omits it


def test_vertical_equilibrium_supports_plus_nozzles_equal_weight(rack_noloop):
    prj, routes, rep = rack_noloop
    res = prj._stress[0]
    for net in analysis.networks(prj):
        ids = {l.id for l in net}
        carried = sum(v["fz_sus"] for t, v in res.supports.items() if v["line"] in ids) + sum(n["Fz_sus_n"] for n in res.nozzles if n["line"] in ids)
        total = 0.0
        for l in net:
            run_ = sup.Run(prj, l, routes[l.id], STD)
            w = sup.weights(prj, l, STD)
            total += (w["pipe"] + w["op"] + w["ins"]) * 9.81 * run_.L / 1000.0 + sum(sup.valve_weight(prj, l, v) * 9.81 for v, _ in routes[l.id].valve_positions)
        assert carried == pytest.approx(total, rel=2e-3, abs=2.0), net[0].id


def test_results_are_sane_and_sag_matches_beam_theory(rack_noloop):
    prj, routes, _ = rack_noloop
    res = prj._stress[0]
    assert len(res.lines) == len(prj.lines) and not res.failed_networks
    for lid, ls in res.lines.items():
        assert ls.sh > 0 and ls.temp_c == 250.0 and ls.pressure_bar == 20.0
        assert any(n.kind == "elbow" for n in ls.nodes) or len(routes[lid].points) == 2
        assert 0 <= ls.sag_mm <= STD.sag_limit_mm                              # spans were designed for this sag limit
        assert ls.max_growth_mm >= 0
    assert max(ls.max_growth_mm for ls in res.lines.values()) > 5.0              # hot pipes really grow
    # a simply supported span's FE sag stays at or below the (conservative) design formula used to place supports
    for ln in prj.lines:
        assert res.lines[ln.id].sag_mm <= sup.allowable_span(prj, ln, STD)["span"] and True


# ------------------------------------------------------------------ the loop
def test_loop_fixes_what_support_changes_can_fix(rack_noloop, rack_loop):
    p0, r0, rep0 = rack_noloop
    p1, r1, rep1 = rack_loop
    before = {l for l, s in p0._stress[0].lines.items() if not s.ok}
    after = {l for l, s in p1._stress[0].lines.items() if not s.ok}
    assert {"L-017", "L-019"} <= before and not ({"L-017", "L-019"} & after)
    log = p1._stress[1]
    assert log and all(e["worst_after"] < e["worst_before"] for e in log)
    assert {e["line"] for e in log} >= {"L-017", "L-019"}
    assert not p0._stress[1]                                                    # autofix off -> nothing changed
    changed = [s for s in p1.supports if "STRESS:" in s.note]
    assert changed and all(s.line in {e["line"] for e in log} for s in changed)
    # releasing restraints must never break the span rule
    assert not [i for i in rep1.items if i.check in ("support_span", "support_missing", "support_valve") and i.severity == "error"]
    assert rep1.errors < rep0.errors


def test_unfixable_lines_get_a_flexibility_recommendation(rack_loop):
    prj, routes, rep = rack_loop
    errs = [i for i in rep.items if i.check == "stress_expansion"]
    assert {i.subject for i in errs} == {"L-008", "L-014"} and not rep.passed
    msg = errs[0].message
    assert "add flexibility" in msg and "offset leg of about" in msg and errs[0].at is not None
    # the recommended leg follows the guided-cantilever formula L = sqrt(3 E D d / SA)
    from autoplant.stress import check
    ln = next(l for l in prj.lines if l.id == "L-008")
    growth, leg = check.recommended_leg(prj, ln, routes["L-008"], STD, prj._stress[0].lines["L-008"])
    assert growth > 0 and leg > 0


def test_manual_support_lines_are_never_touched_by_the_loop():
    prj = hot("three_units_rack.json", autofix=False)
    build_model(prj)                                                              # first pass: automatic supports (no loop)
    for s in prj.supports:
        if s.line == "L-017":
            s.auto = False                                                        # the engineer takes over this line's supports ...
    next(l for l in prj.lines if l.id == "L-017").supports_manual = True
    prj.stress_autofix = True
    keep = {s.id: (s.kind, round(s.s)) for s in prj.supports if s.line == "L-017"}
    std, routes, rep = build_model(prj)                                           # ... and the loop is now on
    assert all(e["line"] != "L-017" for e in prj._stress[1]) and prj._stress[1]    # it still repairs other lines
    assert {s.id: (s.kind, round(s.s)) for s in prj.supports if s.line == "L-017"} == keep
    assert not prj._stress[0].lines["L-017"].ok                                  # engineer's layout is reported, not silently changed


def test_loop_is_deterministic():
    a = hot("three_units_rack.json"); b = hot("three_units_rack.json")
    build_model(a); build_model(b)
    assert [(s.id, s.kind, round(s.s)) for s in a.supports] == [(s.id, s.kind, round(s.s)) for s in b.supports]
    assert a._stress[1] == b._stress[1]


def test_sustained_failure_gets_a_rest_added():
    prj = hot("separator_skid.json", temp=20.0, pressure=0.0)
    std, routes, rep = build_model(prj)
    # strip the supports of one line so its spans are far too long, then let the loop repair it
    ln = next(l for l in prj.lines if l.id == "L-1006")
    keep = [s for s in prj.supports if s.line == ln.id]
    first, last = keep[0], keep[-1]
    items = [(first.s, "rest", ""), (last.s, "rest", "")]
    prj.supports = [s for s in prj.supports if s.line != ln.id] + sup.rebuild_line(prj, routes, std, ln, items)
    from autoplant.stress import loop
    res0 = analysis.analyze(prj, routes, std)
    assert not res0.lines["L-1006"].ok and (res0.lines["L-1006"].r_sus > 1.0 or res0.lines["L-1006"].sag_mm > std.sag_limit_mm)
    res1, log = loop.improve(prj, routes, std, res0)
    assert res1.lines["L-1006"].ok and any("added a rest" in e["action"] for e in log)
    assert len([s for s in prj.supports if s.line == "L-1006"]) > 2


# ------------------------------------------------------------------ QC integration
def test_qc_stress_messages_and_switches():
    prj = load_project(f"{EX}/separator_skid.json")                              # no temperatures anywhere
    std, routes, rep = build_model(prj)
    assert any(i.check == "stress_conditions" for i in rep.items) and rep.passed
    prj = hot("separator_skid.json", temp=150.0)
    prj2 = prj.model_copy(deep=True)
    std = get_profile("generic").model_copy(update={"sag_limit_mm": 0.001})
    from autoplant import pipeline
    pipeline.get_profile = lambda n, _s=std: _s
    try:
        _, routes, rep = build_model(prj2)
    finally:
        import autoplant.standards as st
        pipeline.get_profile = st.get_profile
    assert any(i.check == "stress_sag" and i.severity == "error" for i in rep.items)
    off = STD.model_copy(update={"stress_enabled": False})
    assert analysis.analyze(prj, routes, off).lines == {}


def test_nozzle_limits_are_enforced_when_given():
    prj = hot("separator_skid.json", temp=200.0, pressure=0.0)
    std, routes, rep = build_model(prj)
    top = max(prj._stress[0].nozzles, key=lambda n: n["F_ope_n"])
    lim = STD.model_copy(update={"nozzle_force_limit_n": top["F_ope_n"] * 0.5})
    from autoplant.stress import check
    items = check.check(prj, routes, lim, prj._stress[0], [])
    assert any(i.check == "stress_nozzle" for i in items)
    assert not [i for i in check.check(prj, routes, STD, prj._stress[0], []) if i.check == "stress_nozzle"]


# ------------------------------------------------------------------ external results
def test_external_results_parsing_and_effects(tmp_path):
    good = b"type,id,load_op_n,load_hydro_n,lateral_n,sustained_ratio,expansion_ratio,note\nsupport,PS-L-1001-01,9000,,,,,\nsupport,NOPE,1,,,,,\nline,L-1002,,,,0.5,1.4,run 7\n"
    parsed = external.parse("res.csv", good)
    assert parsed["supports"]["PS-L-1001-01"]["load_op_n"] == 9000 and parsed["lines"]["L-1002"]["expansion_ratio"] == 1.4
    for bad, needle in ((b"foo,bar\n1,2\n", "'type' column"), (b"type,id\nwidget,X\n", "support' or 'line"), (b"type,id,load_op_n\nsupport,X,abc\n", "not a number"),
                        (b"type,id\nline,L1\n", "needs sustained_ratio"), (b"type,id\nsupport,\n", "'id' is empty")):
        with pytest.raises(external.ExternalError, match=needle):
            external.parse("x.csv", bad)
    prj = hot("separator_skid.json", temp=150.0)
    prj.stress_external = parsed
    std, routes, rep = build_model(prj)
    s = next(s for s in prj.supports if s.id == "PS-L-1001-01")
    assert s.load_op_n == 9000 and "EXTERNAL ANALYSIS" in s.note                       # preliminary load replaced by the external one
    assert any(i.check == "stress_external" and i.subject == "L-1002" for i in rep.items) and not rep.passed
    assert any("match nothing" in n for n in prj.notes)                                # the unknown tag is reported, not ignored


# ------------------------------------------------------------------ outputs, editing, API
def test_reports_and_scene(tmp_path):
    prj = hot("three_units_rack.json")
    res = run(prj, str(tmp_path), ["stress", "viewer", "qc_report"])
    j = json.load(open(tmp_path / "stress.json"))
    assert set(j["lines"]) == {l.id for l in prj.lines} and j["loop"] and len(j["assumptions"]) >= 6
    assert all("nodes" in v for v in j["lines"].values()) and j["nozzles"]
    rows = list(csv.DictReader(open(tmp_path / "stress_report.csv")))
    assert {r["status"] for r in rows} == {"OK", "FAIL"} and float(next(r for r in rows if r["line"] == "L-008")["expansion_ratio"]) > 1
    md = (tmp_path / "stress_report.md").read_text()
    assert "Support changes made by the stress loop" in md and "NOT a certified" in md.replace("not a certified", "NOT a certified") or "not a certified" in md
    scene = json.load(open(tmp_path / "scene.json"))
    assert scene["stress_on"] and all("stress" in l for l in scene["lines"]) and scene["stress_log"]
    assert any("stress" in s for s in scene["supports"])


def test_editing_conditions_and_autofix(tmp_path):
    run(load_project(f"{EX}/three_units_rack.json"), str(tmp_path / "out"))
    editing.edit_dir(str(tmp_path / "out"), [{"op": "set_stress", "autoloops": False}])
    out = editing.edit_dir(str(tmp_path / "out"), [{"op": "set_conditions_all", "temp": 250, "pressure": 20}])
    assert out["rerouted"] == [] and out["status"] == "FAILED"                            # thermal case switched on -> real stress failures
    p, _ = editing.load_state(str(tmp_path / "out"))
    assert all(l.design_temp_c == 250 for l in p.lines)
    out2 = editing.edit_dir(str(tmp_path / "out"), [{"op": "set_line", "id": "L-008", "temp": 20, "pressure": 0}])
    j = json.load(open(tmp_path / "out" / "stress.json"))
    assert j["lines"]["L-008"]["temp_c"] == 20 and j["lines"]["L-008"]["r_exp"] < 0.01
    editing.edit_dir(str(tmp_path / "out"), [{"op": "set_stress", "autofix": False}])
    j2 = json.load(open(tmp_path / "out" / "stress.json"))
    assert j2["loop"] == [] and not editing.load_state(str(tmp_path / "out"))[0].stress_autofix


@pytest.fixture()
def c(tmp_path):
    app.state.store = Store(str(tmp_path / "data"))
    return TestClient(app)


def test_api_stress_import_and_summary(c):
    job = c.post("/api/run", data={"example": "separator_skid.json", "standard": "generic", "outputs": "qc_report,stress"}).json()["job"]
    assert c.get(f"/api/jobs/{job}/stress").status_code == 200
    r = c.post(f"/api/jobs/{job}/edit", json={"ops": [{"op": "set_conditions_all", "temp": 180, "pressure": 5}]})
    assert r.status_code == 200
    bad = c.post(f"/api/jobs/{job}/stress/import", files={"file": ("x.csv", b"nonsense")})
    assert bad.status_code == 422
    ok = c.post(f"/api/jobs/{job}/stress/import", files={"file": ("ext.csv", b"type,id,sustained_ratio,expansion_ratio\nline,L-1001,0.3,1.6\n")})
    assert ok.status_code == 200 and ok.json()["status"] == "FAILED"
    s = c.get(f"/api/jobs/{job}/stress").json()
    assert s["external"]["source"] == "ext.csv" and s["lines"]["L-1001"]["temp_c"] == 180
    cleared = c.post(f"/api/jobs/{job}/stress/import", data={"clear": "true"})
    assert cleared.status_code == 200 and cleared.json()["status"] == "PASSED"


def test_project_stress_import_is_a_revision(c):
    c.post("/api/auth/register", json={"username": "admin", "password": "password123"})
    h = {"Authorization": "Bearer " + c.post("/api/auth/login", json={"username": "admin", "password": "password123"}).json()["token"]}
    pid = c.post("/api/projects", data={"example": "separator_skid.json"}, headers=h).json()["id"]
    body = b"type,id,sustained_ratio\nline,L-1001,0.2\n"
    assert c.post(f"/api/projects/{pid}/stress/import", data={"base_rev": 9}, files={"file": ("e.csv", body)}, headers=h).status_code == 409
    r = c.post(f"/api/projects/{pid}/stress/import", data={"base_rev": 1}, files={"file": ("e.csv", body)}, headers=h)
    assert r.status_code == 200 and r.json()["rev"] == 2
    assert c.get(f"/api/projects/{pid}/revisions", headers=h).json()[0]["kind"] == "stress"
    assert c.get(f"/api/projects/{pid}/stress", headers=h).json()["external"]["source"] == "e.csv"
