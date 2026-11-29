"""Spring / constant-effort supports, occasional loads (seismic, relief-valve thrust) and snubbers."""
import json, math, os
import numpy as np
import pytest
from autoplant import editing, spec as sp
from autoplant.io_neutral import load_project
from autoplant.model import Equipment, Line, Nozzle, Project, Support
from autoplant.pipeline import build_model, run
from autoplant.standards import get_profile
from autoplant.stress import analysis, check as scheck, dynamic, solver as S, springs

EX = os.path.join(os.path.dirname(__file__), "..", "examples")
STD = get_profile("generic")


# ------------------------------------------------------------------ catalogue selection
def test_variable_spring_is_chosen_when_variability_is_small_and_covers_hot_and_cold_loads():
    c = springs.select(10000.0, 12.0, STD)
    assert c["kind"] == "spring" and c["variability"] <= STD.spring_variability_limit
    assert c["travel_cap"] >= 12.0 * STD.spring_travel_margin
    lo, hi = sorted((c["hot"], c["cold"]))
    assert c["cold"] == pytest.approx(10000.0 + c["rate"] * 12.0)
    o = next(o for o in springs.variable_options() if o["code"] == c["code"])
    assert o["fmin"] <= lo and hi <= o["fmax"]                       # both the hot and the installed load are inside the spring's load range


def test_downward_travel_lowers_the_cold_load():
    c = springs.select(10000.0, -12.0, STD)
    assert c["kind"] == "spring" and c["cold"] < 10000.0


def test_large_travel_or_variability_gives_a_constant_support_and_tiny_cases_stay_rigid():
    c = springs.select(10000.0, 120.0, STD)
    assert c["kind"] == "constant" and c["rate"] == 0.0 and c["cold"] == c["hot"] and c["travel_cap"] >= 120.0 * STD.spring_travel_margin
    assert springs.select(300.0, 40.0, STD) is None                   # too light for a spring
    assert springs.select(10000.0, 2.0, STD) is None                  # moves less than the minimum: rigid rest
    assert springs.select(1.0e6, 20.0, STD) is None                   # beyond the catalogue


# ------------------------------------------------------------------ solver: spring + inertial loads against closed form
def _cantilever(k=0.0, preload=0.0, P=0.0, L=2000.0, accel=(0, 0, 0), wdown=0.0):
    d, t, E = 114.3, 6.0, 200000.0
    A = math.pi / 4 * (d * d - (d - 2 * t) ** 2)
    I = math.pi / 64 * (d ** 4 - (d - 2 * t) ** 4)
    nodes = [(0, 0, 0), (L, 0, 0)]
    r = [S.Restraint(0, (True,) * 6)]
    if k or preload:
        r.append(S.Restraint(1, (False,) * 6, False, "spr", spring=True, k=k, preload=preload))
    fr = S.Frame(nodes, [S.Elem(0, 1, E, A, I, 0.3, 1.0, wdown, 0.0)], r, {1: np.array([0, 0, -P, 0, 0, 0.0])})
    return fr, E * I, S.solve(fr, weight=wdown > 0, thermal=False, accel=accel)


def test_cantilever_with_tip_spring_matches_closed_form():
    L, k, F0, P = 2000.0, 80.0, 1500.0, 900.0
    _, EI, res = _cantilever(k=k, preload=F0, P=P, L=L)
    K_tip = 3 * EI / L ** 3
    u = (F0 - P) / (K_tip + k)
    assert res.u[1][2] == pytest.approx(u, rel=1e-6)
    assert res.reactions[1][2] == pytest.approx(F0 - k * u, rel=1e-6)                      # the spring pushes with preload - k u
    assert res.reactions[0][2] + res.reactions[1][2] == pytest.approx(P, rel=1e-6)        # vertical equilibrium with the fixed end


def test_constant_support_carries_exactly_its_setting():
    _, _, res = _cantilever(k=0.0, preload=700.0, P=2000.0)
    assert res.reactions[1][2] == pytest.approx(700.0)


def test_inertial_load_scales_with_weight_and_acceleration():
    L, w = 2000.0, 0.8
    fr, EI, res = _cantilever(wdown=w, L=L, accel=(0.0, 0.5, 0.0))
    assert res.u[1][1] == pytest.approx(0.5 * w * L ** 4 / (8 * EI), rel=1e-6)            # uniform lateral load w*a on a cantilever
    fr, EI, res2 = _cantilever(wdown=w, L=L, accel=(0.0, 0.0, 0.3))
    assert res2.u[1][2] == pytest.approx(-(1.3 * w) * L ** 4 / (8 * EI), rel=1e-6)        # vertical factor on the weight


# ------------------------------------------------------------------ spring design in a model
def riser_project(**kw):
    prj = Project(name="riser", equipment=[
        Equipment(id="A", kind="generic", size=(2000, 2000, 9000), elevation=0, position=(0, 0), nozzles=[Nozzle(id="N1", direction="+x", offset=(1000, 0, 8000))]),
        Equipment(id="B", kind="generic", size=(2000, 2000, 3000), elevation=0, position=(12000, 0), nozzles=[Nozzle(id="N2", direction="-x", offset=(-1000, 0, 1500))])],
        lines=[Line(id="S1", **{"from": "A.N1"}, to="B.N2", nps=8.0, spec="A1", design_temp_c=300.0, design_pressure_bar=10.0)])
    prj.specs = sp.load_spec_path(f"{EX}/spec_sample")[0]
    prj.specs["A1"].rating = "CL1500"                    # the sample class is 150#: hot / high-pressure test cases need a class that covers them
    for r_ in prj.specs["A1"].valves + prj.specs["A1"].flanges:
        r_.rating = "1500#"
    prj.rack.enabled = False
    prj.stress_autoloops = False
    for k, v in kw.items():
        setattr(prj, k, v)
    return prj


def test_lift_off_rest_becomes_a_spring_designed_from_hot_load_and_travel():
    off = riser_project(springs_auto=False)
    build_model(off)
    lifted = [t for t, v in off._stress[0].supports.items() if v["lift_off"] and v["kind"] == "rest"]
    assert lifted and any(v["fz_sus"] > 1000 for t, v in off._stress[0].supports.items() if t in lifted)
    prj = riser_project()
    std, routes, rep = build_model(prj)
    res = prj._stress[0]
    sps = [s for s in prj.supports if s.kind in ("spring", "constant")]
    assert sps and any(e.get("kind") == "spring" for e in prj._stress[1])
    for s in sps:
        v = res.supports[s.id]
        assert s.hot_load_n == pytest.approx(off._stress[0].supports[s.id]["fz_sus"] if s.id in off._stress[0].supports else s.hot_load_n, rel=0.05)   # hot load = rigid-support weight reaction
        assert v["fz_sus"] == pytest.approx(s.hot_load_n, abs=1.0)
        assert v["fz_ope"] == pytest.approx(s.hot_load_n, rel=0.06)                              # in the hot position it carries the hot load
        assert not v["lift_off"] and s.code and "GENERIC PLACEHOLDER" in s.description
        assert s.cold_load_n == pytest.approx(s.hot_load_n + s.spring_rate_n_mm * s.travel_mm, abs=2.0)
        assert abs(s.travel_mm) >= STD.spring_min_travel_mm and s.variability <= STD.spring_variability_limit + 1e-9
    assert rep.passed and not [i for i in rep.items if i.check == "spring_design"]
    assert prj._stress[0].lines["S1"].r_sus <= off._stress[0].lines["S1"].r_sus * 1.01


def test_travel_equals_free_thermal_movement_of_the_support_point():
    prj = riser_project()
    build_model(prj)
    s = next(s for s in prj.supports if s.kind in ("spring", "constant"))
    z0 = s.pos[2]
    # independent hand check: the support sits on the horizontal run below the nozzle -> it moves with the thermal growth of the vertical leg
    from autoplant.stress import materials
    tbl, _ = materials.table_for(prj.spec_view("A1").spec.material, None)
    alpha = materials.properties(tbl, 300.0)["alpha"]
    growth_vertical = alpha * (300.0 - prj.install_temp_c) * 6500.0
    assert 0.3 * growth_vertical < abs(s.travel_mm) < 1.2 * growth_vertical


def test_spring_that_cannot_be_justified_reverts_to_a_rest_with_a_note():
    prj = riser_project(springs_auto=False)
    std, routes, rep = build_model(prj)
    near = next(s for s in prj.supports if s.kind == "rest" and s.s < 3000)         # first support: the pipe barely rises there
    near.kind = "spring"
    res = analysis.analyze(prj, routes, std)
    assert near.kind == "rest" and "SPRING NOT USED" in near.note and any(near.id in n for n in res.occ_notes)


def test_iso_and_ga_show_spring_symbols(tmp_path):
    from autoplant.export import iso as xiso
    prj = riser_project()
    std, routes, rep = build_model(prj)
    assert any(s.kind in ("spring", "constant") for s in prj.supports)
    xiso.write_svgs(prj, routes, str(tmp_path), "QC")
    svg = (tmp_path / "S1.svg").read_text()
    assert ">spring<" in svg or ">constant<" in svg                          # listed in the isometric's support table
    plain = riser_project(springs_auto=False)
    _, r2, _ = build_model(plain)
    xiso.write_svgs(plain, r2, str(tmp_path / "plain"), "QC") if os.makedirs(tmp_path / "plain", exist_ok=True) is None else None
    assert svg.count("<polyline") > (tmp_path / "plain" / "S1.svg").read_text().count("<polyline")      # the zig-zag symbol adds drawing primitives


# ------------------------------------------------------------------ occasional loads and snubbers
@pytest.fixture(scope="module")
def seismic():
    prj = load_project(f"{EX}/three_units_rack.json")
    prj.specs = sp.load_spec_path(f"{EX}/spec_sample")[0]
    prj.specs["A1"].rating = "CL1500"                    # the sample class is 150#: hot / high-pressure test cases need a class that covers them
    for r_ in prj.specs["A1"].valves + prj.specs["A1"].flanges:
        r_.rating = "1500#"
    for l in prj.lines:
        l.spec = "A1"
    prj.seismic_g = 1.2
    std, routes, rep = build_model(prj)
    return prj, routes, rep


def test_seismic_cases_are_evaluated_and_snubbers_are_added_where_needed(seismic):
    prj, routes, rep = seismic
    res = prj._stress[0]
    assert res.occ_enabled and max(ls.r_occ for ls in res.lines.values()) > 0.3
    sn = [s for s in prj.supports if s.kind == "snubber"]
    assert sn and all(s.axis in ("x", "y") and s.code.startswith("SN-") and s.capacity_n > 0 and s.stroke_mm > 0 for s in sn)
    assert all(ls.r_occ <= 1.0 for ls in res.lines.values())
    assert not [i for i in rep.items if i.severity == "error"]
    assert any(e.get("kind") == "snubber" and e["worst_after"] < e["worst_before"] for e in prj._stress[1])
    for s in sn:
        v = res.supports[s.id]
        assert v["occ_load_n"] > 0 and v["occ_load_n"] <= s.capacity_n and v["travel_axis_mm"] <= 0.8 * s.stroke_mm


def test_without_snubbers_the_same_model_fails_the_occasional_check():
    prj = load_project(f"{EX}/three_units_rack.json")
    prj.specs = sp.load_spec_path(f"{EX}/spec_sample")[0]
    prj.specs["A1"].rating = "CL1500"                    # the sample class is 150#: hot / high-pressure test cases need a class that covers them
    for r_ in prj.specs["A1"].valves + prj.specs["A1"].flanges:
        r_.rating = "1500#"
    for l in prj.lines:
        l.spec = "A1"
    prj.seismic_g = 1.2
    prj.snubbers_auto = False
    std, routes, rep = build_model(prj)
    assert any(i.check == "stress_occasional" and i.severity == "error" for i in rep.items)


def test_snubbers_do_not_change_static_results(seismic):
    prj, routes, rep = seismic
    std = get_profile(prj.standard)
    with_s = analysis.analyze(prj, routes, std)
    keep = list(prj.supports)
    prj.supports = [s for s in prj.supports if s.kind != "snubber"]
    try:
        without = analysis.analyze(prj, routes, std)
    finally:
        prj.supports = keep
    for lid, a in with_s.lines.items():
        b = without.lines[lid]
        assert a.r_sus == pytest.approx(b.r_sus, abs=1e-9) and a.r_exp == pytest.approx(b.r_exp, abs=1e-9) and a.sag_mm == pytest.approx(b.sag_mm, abs=1e-9)
    assert [round(n["F_ope_n"], 3) for n in with_s.nozzles] == [round(n["F_ope_n"], 3) for n in without.nozzles]


def test_a_snubber_cuts_the_occasional_stress(seismic):
    prj, routes, rep = seismic
    std = get_profile(prj.standard)
    sn = next(s for s in prj.supports if s.kind == "snubber")
    with_s = analysis.analyze(prj, routes, std).lines[sn.line].r_occ
    keep = list(prj.supports)
    prj.supports = [s for s in prj.supports if s is not sn]
    try:
        without = analysis.analyze(prj, routes, std).lines[sn.line].r_occ
    finally:
        prj.supports = keep
    assert with_s < without


def test_qc_flags_a_snubber_that_would_bind_thermally(seismic):
    prj, routes, rep = seismic
    std = get_profile(prj.standard)
    res = analysis.analyze(prj, routes, std)
    tight = std.model_copy(update={"snubber_stroke_mm": 0.05})
    items = scheck.check(prj, routes, tight, res)
    assert any(i.check == "snubber_travel" for i in items) or all(v["travel_axis_mm"] <= 0.04 for v in res.supports.values() if v["kind"] == "snubber")


def test_relief_valve_thrust_load_on_an_open_discharge_line():
    prj = Project(name="psv", equipment=[Equipment(id="V", kind="vessel_vertical")],
                  lines=[Line(id="R1", **{"from": "V.N1"}, to="@FREE", nps=4.0, valves=["relief"], design_pressure_bar=15.0, design_temp_c=150.0)])
    prj.psv_thrust = True
    std, routes, rep = build_model(prj)
    res = prj._stress[0]
    assert res.occ_enabled and any("relief-valve thrust" in n for n in res.occ_notes)
    dm = prj.dims(prj.lines[0])
    di = dm.od - 2 * dm.wall
    expected = STD.psv_dynamic_factor * 1.26 * (15.0 * 0.1 + 0.101) * math.pi / 4 * di * di
    text = next(n for n in res.occ_notes if "relief-valve thrust" in n)
    assert float(text.split("estimated at ")[1].split(" kN")[0]) == pytest.approx(expected / 1000.0, abs=0.06)
    assert res.lines["R1"].r_occ > 0
    assert any(i.check == "stress_occasional" and i.severity == "warning" for i in rep.items)       # the estimate is flagged as screening


# ------------------------------------------------------------------ editing, persistence, outputs
def test_edit_ops_and_outputs(tmp_path):
    out = str(tmp_path / "o")
    run(load_project(f"{EX}/three_units_rack.json"), out)
    editing.edit_dir(out, [{"op": "set_conditions_all", "temp": 120, "pressure": 10}, {"op": "set_dynamic", "seismic_g": 1.2, "psv_thrust": False}])
    p, r = editing.load_state(out)
    assert p.seismic_g == 1.2
    sc = json.load(open(f"{out}/scene.json"))
    assert sc["seismic_g"] == 1.2 and any(s["kind"] == "snubber" and s["axis"] in ("x", "y") for s in sc["supports"])
    rows = open(f"{out}/supports.csv").read()
    assert "snubber_axis" in rows and "SN-" in rows
    assert "occasional" in open(f"{out}/stress_report.md").read().lower() and any(l["stress"]["r_occ"] > 0 for l in sc["lines"] if "stress" in l)
    from autoplant.export import pcf as xpcf
    sn_line = next(s.line for s in p.supports if s.kind == "snubber")
    txt = xpcf.line_pcf(p, next(l for l in p.lines if l.id == sn_line), r[sn_line])
    assert "AXIS" in txt and "CAPACITY" in txt
    editing.edit_dir(out, [{"op": "set_dynamic", "snubbers": False}])
    assert not editing.load_state(out)[0].snubbers_auto
    with pytest.raises(editing.EditError):
        editing.edit_dir(out, [{"op": "set_dynamic", "seismic_g": 9}])
    ln = editing.load_state(out)[0].lines[0].id
    with pytest.raises(editing.EditError):
        editing.edit_dir(out, [{"op": "add_support", "line": ln, "s": 3000, "kind": "snubber"}])      # needs an axis
    editing.edit_dir(out, [{"op": "add_support", "line": ln, "s": 3000, "kind": "snubber", "axis": "y"}])
    p2 = editing.load_state(out)[0]
    s = next(s for s in p2.supports if s.kind == "snubber" and s.line == ln and not s.auto)
    assert s.axis == "y"
    editing.edit_dir(out, [{"op": "delete_support", "id": s.id}])
    assert not any(x.id == s.id for x in editing.load_state(out)[0].supports)
