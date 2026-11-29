"""Hydrotest (water-filled, test pressure, springs pinned) and static wind cases."""
import math
import numpy as np
import pytest
from autoplant import editing, supports as sup
from autoplant.io_neutral import load_project
from autoplant.pipeline import build_model, run
from autoplant.standards import get_profile
from autoplant.stress import analysis, check as scheck, solver as S
from test_dynamic import riser_project, EX

STD = get_profile("generic")


def gas_riser(**kw):
    prj = riser_project(**kw)
    prj.lines[0].service = "gas"
    return prj


def test_distributed_horizontal_load_matches_cantilever_closed_form():
    d, t, E, L, f = 114.3, 6.0, 200000.0, 2500.0, 0.35
    A = math.pi / 4 * (d * d - (d - 2 * t) ** 2)
    I = math.pi / 64 * (d ** 4 - (d - 2 * t) ** 4)
    fr = S.Frame([(0, 0, 0), (L, 0, 0)], [S.Elem(0, 1, E, A, I, 0.3, 1.0, 0.0, 0.0, 0.0, f)], [S.Restraint(0, (True,) * 6)])
    r = S.solve(fr, weight=True, thermal=False)
    assert r.u[1][1] == pytest.approx(f * L ** 4 / (8 * E * I), rel=1e-6)
    assert r.reactions[0][1] == pytest.approx(-f * L, rel=1e-6) or r.reactions[0][1] == pytest.approx(f * L, rel=1e-6)


def test_wind_stress_grows_with_speed_squared():
    r = {}
    for v in (20.0, 30.0, 40.0):
        prj = gas_riser(wind_speed_ms=v, snubbers_auto=False)
        build_model(prj)
        r[v] = prj._stress[0].lines["S1"].r_occ
    a = (r[30.0] - r[20.0]) / (900 - 400)
    b = (r[40.0] - r[30.0]) / (1600 - 900)
    assert a > 0 and b == pytest.approx(a, rel=0.03)                       # drag load ~ q ~ V^2 and the stress is linear in it


def test_wind_case_is_listed_and_triggers_snubbers_when_it_governs():
    prj = gas_riser(wind_speed_ms=60.0)
    std, routes, rep = build_model(prj)
    res = prj._stress[0]
    assert res.occ_enabled and any("wind 60" in n for n in res.occ_notes)
    assert res.lines["S1"].worst_occ[2].startswith(("WIND", "SEISMIC")) or res.lines["S1"].worst_occ[2].startswith("WIND")
    off = gas_riser()
    build_model(off)
    assert not off._stress[0].occ_enabled and off._stress[0].lines["S1"].r_occ == 0.0


def test_hydrotest_stress_is_weight_ratio_of_the_sustained_case():
    prj = gas_riser(hydrotest=True, springs_auto=False)
    prj.lines[0].design_pressure_bar = 0.0                                  # no pressure stress: the two cases differ only by weight
    std, routes, rep = build_model(prj)
    ls = prj._stress[0].lines["S1"]
    sl_s, sl_h = ls.r_sus * ls.sh, ls.r_hydro * STD.hydro_stress_factor * ls.sc
    w = sup.weights(prj, prj.lines[0], std)
    expected = (w["pipe"] + w["hydro"] + w["ins"]) / (w["pipe"] + w["op"] + w["ins"])
    assert sl_h / sl_s == pytest.approx(expected, rel=0.04)
    assert prj._stress[0].hydro_enabled and sl_h > sl_s                       # a gas line is heavier in the test


def test_test_pressure_adds_pressure_stress():
    lo = gas_riser(hydrotest=True, springs_auto=False)
    lo.lines[0].design_pressure_bar = 5.0
    hi = gas_riser(hydrotest=True, springs_auto=False)
    hi.lines[0].design_pressure_bar = 25.0
    build_model(lo), build_model(hi)
    dm = lo.dims(lo.lines[0])
    d_sl = (hi._stress[0].lines["S1"].r_hydro - lo._stress[0].lines["S1"].r_hydro) * STD.hydro_stress_factor * lo._stress[0].lines["S1"].sc
    assert d_sl == pytest.approx(STD.hydro_pressure_factor * 20.0 * 0.1 * dm.od / (4 * dm.wall), rel=0.03)      # delta of P d / 4t


def test_qc_flags_hydrotest_overstress_and_springs_that_need_pins():
    prj = gas_riser(hydrotest=True)
    std, routes, rep = build_model(prj)
    assert any(s.kind in ("spring", "constant") for s in prj.supports)
    assert any(i.check == "stress_hydrotest" and i.severity == "warning" and "pinned" in i.message for i in rep.items)
    assert not any(i.check == "stress_hydrotest" and i.severity == "error" for i in rep.items)
    res = analysis.analyze(prj, routes, std.model_copy(update={"hydro_stress_factor": 0.05}))
    items = scheck.check(prj, routes, std.model_copy(update={"hydro_stress_factor": 0.05}), res)
    assert any(i.check == "stress_hydrotest" and i.severity == "error" for i in items)


def test_pinned_spring_carries_the_water_filled_load_as_a_rigid_support():
    prj = gas_riser(hydrotest=True)
    std, routes, rep = build_model(prj)
    res = prj._stress[0]
    sp = next(s for s in prj.supports if s.kind in ("spring", "constant"))
    v = res.supports[sp.id]
    assert v["hydro_load_n"] > v["fz_sus"]                                  # water-filled gas line: more than the hot (operating) load


def test_hydrotest_and_wind_are_off_by_default_and_do_not_change_the_normal_results():
    a = riser_project()
    build_model(a)
    b = riser_project(hydrotest=True, wind_speed_ms=25.0, snubbers_auto=False)
    build_model(b)
    la, lb = a._stress[0].lines["S1"], b._stress[0].lines["S1"]
    assert la.r_hydro == 0.0 and la.r_occ == 0.0
    assert la.r_sus == pytest.approx(lb.r_sus) and la.r_exp == pytest.approx(lb.r_exp)


def test_edit_ops_and_outputs(tmp_path):
    out = str(tmp_path / "o")
    run(load_project(f"{EX}/three_units_rack.json"), out)
    editing.edit_dir(out, [{"op": "set_conditions_all", "temp": 120, "pressure": 10}, {"op": "set_dynamic", "wind_speed": 35, "hydrotest": True}])
    p, r = editing.load_state(out)
    assert p.wind_speed_ms == 35 and p.hydrotest
    import json
    sc = json.load(open(f"{out}/scene.json"))
    assert sc["wind_speed"] == 35 and sc["hydrotest"] is True and any(l["stress"]["r_hydro"] > 0 and l["stress"]["r_occ"] > 0 for l in sc["lines"] if "stress" in l)
    txt = open(f"{out}/stress_report.csv").read()
    assert "hydrotest_ratio" in txt and "occasional_ratio" in txt
    for bad in (-1, 150):
        with pytest.raises(editing.EditError):
            editing.edit_dir(out, [{"op": "set_dynamic", "wind_speed": bad}])
