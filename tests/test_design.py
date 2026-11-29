"""Pressure design (wall thickness, flange rating) and line sizing."""
import math, os
import pytest
from autoplant import editing, spec as sp
from autoplant.design import thickness as th, ratings as rt, hydraulics as hy, check as dc
from autoplant.io_neutral import load_project
from autoplant.model import Equipment, Line, Nozzle, Project
from autoplant.pipeline import build_model, run
from autoplant.standards import get_profile

EX = os.path.join(os.path.dirname(__file__), "..", "examples")
STD = get_profile("generic")


def test_thickness_formula_and_mawp_are_inverse():
    t = th.required_thickness(40.0, 168.3, 138.0, 200.0)
    assert t == pytest.approx(4.0 * 168.3 / (2 * (138.0 + 4.0 * 0.4)), rel=1e-9)                 # P D / 2 (S E W + P Y), P = 4 MPa
    nominal = th.nominal_required(t, 1.5)
    assert nominal == pytest.approx((t + 1.5) / 0.875)
    p = th.max_pressure(nominal, 168.3, 138.0, 200.0, 1.5)
    assert p == pytest.approx(40.0, rel=1e-6)                                                    # MAWP of the required wall is the design pressure


def test_y_coefficient_steps_and_quality_factor():
    assert th.y_coefficient(300) == 0.4 and th.y_coefficient(500) == 0.5 and th.y_coefficient(600) == 0.7
    assert th.required_thickness(40, 168.3, 138, 200, 0.85) > th.required_thickness(40, 168.3, 138, 200, 1.0)
    assert th.required_thickness(0, 168.3, 138, 200) == 0.0


def test_schedule_selection():
    assert th.schedule_for(6, 5.0) == ("Sch 40", 7.11)
    assert th.schedule_for(6, 8.0) == ("Sch 80", 10.97)
    assert th.schedule_for(6, 15.0) == ("Sch 160", 18.26)
    assert th.schedule_for(6, 25.0) is None


def test_rating_table_values_and_interpolation():
    assert rt.rating_bar(150, 38) == pytest.approx(285 * rt.PSI_TO_BAR) and rt.rating_bar(300, 38) == pytest.approx(740 * rt.PSI_TO_BAR)
    mid = rt.rating_bar(300, 125)
    assert rt.rating_bar(300, 150) < mid < rt.rating_bar(300, 100)
    assert rt.rating_bar(300, 520) == 0.0
    assert rt.class_of("CL300") == 300 and rt.class_of("600#") == 600 and rt.class_of("Class 150") == 150 and rt.class_of("PN40") is None
    assert rt.lowest_class_for(30.0, 200) == 300 and rt.lowest_class_for(60.0, 200) == 600
    for c in rt.CLASSES:                                                                          # ratings never rise with temperature
        v = [rt.rating_bar(c, t) for t in rt.TEMPS_C]
        assert v == sorted(v, reverse=True)
    assert rt.rating_bar(300, 200, {"300": [[20, 10.0], [300, 5.0]]}) == pytest.approx(10.0 - 5.0 * 180 / 280)


def test_hydraulics_against_hand_calculation():
    d = 154.1                                                       # NPS 6 sch 40 inside diameter
    e = hy.evaluate(100.0, d, 1000.0, "water", 100.0)
    v = 100.0 / 3600 / (math.pi / 4 * 0.1541 ** 2)
    assert e["velocity_ms"] == pytest.approx(v, rel=1e-9)
    re = 1000 * v * 0.1541 / 1e-3
    f = 0.25 / math.log10(0.045 / (3.7 * 154.1) + 5.74 / re ** 0.9) ** 2
    assert e["reynolds"] == pytest.approx(re, rel=1e-9) and e["f"] == pytest.approx(f, rel=1e-9)
    assert e["dp_bar"] == pytest.approx(f * (100.0 / 0.1541) * 1000 * v * v / 2 / 1e5, rel=1e-9)
    assert 0.0 < e["dp_bar_per_100m"] < 1.5 and e["velocity_ms"] == pytest.approx(1.49, abs=0.02)
    lam = hy.evaluate(1.0, d, 1000.0, "crude", 10.0)                 # laminar: f = 64/Re
    assert lam["f"] == pytest.approx(64.0 / lam["reynolds"], rel=1e-9) and lam["reynolds"] < 2300
    assert hy.erosional_velocity_ms(15.0) == pytest.approx(0.3048 * 100 / math.sqrt(15.0 * 0.062428), rel=1e-9)


def project(p=60.0, t=200.0, nps=6.0, flow=None, service="crude", spec=True, rating="CL300"):
    prj = Project(name="d", equipment=[
        Equipment(id="A", kind="generic", size=(2000, 2000, 3000), elevation=0, position=(0, 0), nozzles=[Nozzle(id="N1", direction="+x", offset=(1000, 0, 1500))]),
        Equipment(id="B", kind="generic", size=(2000, 2000, 3000), elevation=0, position=(14000, 0), nozzles=[Nozzle(id="N2", direction="-x", offset=(-1000, 0, 1500))])],
        lines=[Line(id="P1", **{"from": "A.N1"}, to="B.N2", nps=nps, spec="A1", service=service, design_pressure_bar=p, design_temp_c=t, flow_m3h=flow)])
    if spec:
        prj.specs = sp.load_spec_path(f"{EX}/spec_sample")[0]
        prj.specs["A1"].rating = rating
    prj.rack.enabled = False
    prj.stress_autoloops = False
    return prj


def errors(rep, check):
    return [i for i in rep.items if i.check == check and i.severity == "error"]


def test_thin_wall_is_an_error_with_a_schedule_recommendation():
    prj = project(p=400.0, t=200.0, nps=6.0, rating="CL2500")
    std, routes, rep = build_model(prj)
    d = dc.line_data(prj, routes, std, prj.lines[0])
    assert d["t_required_nominal"] > d["wall"] and d["margin_pct"] < 0
    e = errors(rep, "wall_thickness")
    assert e and ("Sch 80" in e[0].message or "Sch 160" in e[0].message or "even Sch 160" in e[0].message)
    ok = project(p=40.0)
    std, routes, rep = build_model(ok)
    assert not errors(rep, "wall_thickness")
    d = dc.line_data(ok, routes, std, ok.lines[0])
    assert d["margin_pct"] > 0 and d["mawp_bar"] > 40.0


def test_flange_class_too_low_for_the_pressure_and_temperature():
    prj = project(p=40.0, t=250.0, rating="CL150")
    std, routes, rep = build_model(prj)
    e = errors(rep, "pressure_rating")
    assert e and "Class 300" in e[0].message
    ok = project(p=40.0, t=250.0, rating="CL600")
    assert not errors(build_model(ok)[2], "pressure_rating")
    ok2 = project(p=40.0, t=250.0, rating="CL150")
    ok2.pt_ratings = {"150": [[20, 50.0], [500, 45.0]]}                       # your own table overrides the built-in one
    assert not errors(build_model(ok2)[2], "pressure_rating")


def test_missing_design_pressure_is_reported_not_guessed():
    prj = project(p=None)
    std, routes, rep = build_model(prj)
    assert any(i.check == "design_conditions" for i in rep.items) and not errors(rep, "wall_thickness")


def test_line_sizing_warns_and_recommends_a_size_that_passes():
    prj = project(p=10.0, nps=3.0, flow=80.0, rating="CL300")
    std, routes, rep = build_model(prj)
    w = [i for i in rep.items if i.check == "line_sizing"]
    assert w and any("exceeds" in i.message for i in w)
    rec = dc.recommended_nps(prj, prj.lines[0], std)
    assert rec > 3.0
    prj.lines[0].nps = rec
    std, routes, rep = build_model(prj)
    assert not [i for i in rep.items if i.check == "line_sizing" and "exceeds" in i.message]
    assert dc.recommended_nps(project(flow=None), project().lines[0], std) is None


def test_autosize_op_and_design_report(tmp_path):
    out = str(tmp_path / "o")
    prj = project(p=10.0, nps=3.0, flow=80.0)
    run(prj, out)
    assert "design_report.csv" in os.listdir(out) and "recommended_nps" in open(f"{out}/design_report.csv").read()
    editing.edit_dir(out, [{"op": "autosize", "line": "P1"}])
    p, r = editing.load_state(out)
    assert p.lines[0].nps > 3.0 and r["P1"].status == "routed"
    with pytest.raises(editing.EditError):
        editing.edit_dir(out, [{"op": "autosize", "line": "P1"}])               # already adequate
    with pytest.raises(editing.EditError):
        editing.edit_dir(out, [{"op": "set_line", "id": "P1", "flow": -3}])
    editing.edit_dir(out, [{"op": "set_line", "id": "P1", "flow": 40, "corrosion": 3.0}])
    p, _ = editing.load_state(out)
    assert p.lines[0].flow_m3h == 40 and p.lines[0].corrosion_mm == 3.0
    import json
    sc = json.load(open(f"{out}/scene.json"))
    assert sc["lines"][0]["design"]["velocity_ms"] > 0 and sc["lines"][0]["flow"] == 40


def test_gas_line_limit_uses_erosional_velocity():
    prj = project(p=10.0, nps=4.0, flow=3000.0, service="gas", rating="CL300")
    std, routes, rep = build_model(prj)
    d = dc.line_data(prj, routes, std, prj.lines[0])
    assert d["phase"] == "gas" and 30.0 < d["erosional_ms"] < 35.0 and dc._limits(d, std)[0] == 30.0      # rho 15 kg/m3: API RP 14E 31.5 m/s, the 30 m/s limit governs
    assert any(i.check == "line_sizing" for i in rep.items) == (d["velocity_ms"] > 30.0 or d["dp_bar"] > 0.1 * 11.013)
