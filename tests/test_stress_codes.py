"""Stress codes (B31.1, EN 13480, B31.4, B31.8), nozzle allowables, flange leakage, expansion joints."""
import math, os
import pytest
from autoplant import editing, spec as sp
from autoplant.io_neutral import load_project
from autoplant.model import Equipment, Line, Nozzle, Project
from autoplant.pipeline import build_model, run
from autoplant.standards import get_profile
from autoplant.stress import analysis, code, nozzle as nzl, check as scheck, materials

EX = os.path.join(os.path.dirname(__file__), "..", "examples")
STD = get_profile("generic")


# ------------------------------------------------------------------ code rules
def test_b31_1_sustained_formula_and_minimum_factor():
    r = code.Rule("B31.1")
    P, d, t, Z = 3.0, 168.3, 7.11, 50000.0
    # straight pipe: 0.75 i = 0.75 < 1  ->  the product is raised to 1.0
    assert r.sustained(500.0, 3000.0, 4e6, 3e6, 1.0, 1.0, Z, P, d, t) == pytest.approx(P * d / (4 * t) + math.hypot(4e6, 3e6) / Z)
    # elbow with i = 2.0: factor 0.75 x 2 = 1.5
    assert r.sustained(0.0, 3000.0, 4e6, 3e6, 2.0, 2.0, Z, P, d, t) == pytest.approx(P * d / (4 * t) + 1.5 * math.hypot(4e6, 3e6) / Z)
    b3 = code.Rule("B31.3")                                              # B31.3 adds the axial force and uses the full i
    assert b3.sustained(500.0, 3000.0, 4e6, 3e6, 2.0, 2.0, Z, P, d, t) == pytest.approx(500.0 / 3000.0 + 2.0 * 5e6 / Z + P * d / (4 * t))
    assert code.Rule("EN13480").sustained(0.0, 3000.0, 4e6, 3e6, 2.0, 2.0, Z, P, d, t) == r.sustained(0.0, 3000.0, 4e6, 3e6, 2.0, 2.0, Z, P, d, t)


def test_limits_and_occasional_factors_per_code():
    assert code.Rule("B31.3").sus_limit(138.0) == 138.0 and code.Rule("B31.1").sus_limit(138.0) == 138.0
    p4 = code.Rule("B31.4", smys=245.0)
    assert p4.sus_limit(0.0) == pytest.approx(0.75 * 0.72 * 245.0) and p4.allowable_expansion(0, 0, 500.0) == pytest.approx(0.72 * 245.0)
    p8 = code.Rule("B31.8", smys=360.0, design_factor=0.6)
    assert p8.sus_limit(0.0) == pytest.approx(0.75 * 0.6 * 360.0) and p8.allowable_expansion(0, 0, 0.0) == pytest.approx(0.72 * 360.0)
    assert p8.occ_k(STD) == pytest.approx(0.8 * 360.0 / (0.75 * 0.6 * 360.0))
    assert code.Rule("B31.1").occ_k(STD) == 1.15 and code.Rule("B31.3").occ_k(STD) == STD.occasional_factor
    assert code.Rule("B31.3").allowable_expansion(138.0, 121.0, 40.0, 1.0) == pytest.approx(1.25 * (138 + 121) - 40.0)
    with pytest.raises(ValueError):
        code.Rule("B31.9")


def straight(code_name="B31.3", **kw):
    prj = Project(name="s", equipment=[
        Equipment(id="A", kind="generic", size=(2000, 2000, 3000), elevation=0, position=(0, 0), nozzles=[Nozzle(id="N1", direction="+x", offset=(1000, 0, 2500))]),
        Equipment(id="B", kind="generic", size=(2000, 2000, 3000), elevation=0, position=(21000, 0), nozzles=[Nozzle(id="N2", direction="-x", offset=(-1000, 0, 2500))])],
        lines=[Line(id="S1", **{"from": "A.N1"}, to="B.N2", nps=6.0, spec="A1", design_temp_c=200.0, design_pressure_bar=20.0)])
    prj.specs = sp.load_spec_path(f"{EX}/spec_sample")[0]
    prj.specs["A1"].rating = "CL1500"
    prj.rack.enabled = False
    prj.stress_autoloops = False
    prj.stress_autofix = False
    prj.stress_code = code_name
    for k, v in kw.items():
        setattr(prj, k, v)
    return prj


def test_each_code_changes_limits_and_ratios_consistently():
    res = {}
    for c in code.Rule.NAMES:
        prj = straight(c)
        build_model(prj)
        res[c] = prj._stress[0].lines["S1"]
    assert res["B31.3"].sh == pytest.approx(res["B31.1"].sh)                          # same allowable stress table
    assert res["B31.4"].sh == pytest.approx(0.54 * 245.0) and res["B31.8"].sh == pytest.approx(0.75 * 0.72 * 245.0)
    # the sustained stress of a straight pipe differs only by the axial term: B31.1 <= B31.3 in absolute stress
    assert res["B31.1"].r_sus * res["B31.1"].sh <= res["B31.3"].r_sus * res["B31.3"].sh + 1e-9
    # the pipeline codes allow SE up to 0.72 SMYS irrespective of the sustained stress
    n4 = [n for n in res["B31.4"].nodes if n.se > 0][0]
    assert n4.sa == pytest.approx(0.72 * 245.0)
    n3 = [n for n in res["B31.3"].nodes if n.se > 0][0]
    assert n3.sa != pytest.approx(0.72 * 245.0)


def test_stress_code_edit_ops(tmp_path):
    out = str(tmp_path / "o")
    run(straight(), out)
    editing.edit_dir(out, [{"op": "set_stress", "code": "B31.4", "smys": 290, "design_factor": 0.6}])
    p, r = editing.load_state(out)
    assert (p.stress_code, p.smys_mpa, p.design_factor) == ("B31.4", 290.0, 0.6)
    for bad in ({"code": "B31.9"}, {"smys": 20}, {"design_factor": 2}):
        with pytest.raises(editing.EditError):
            editing.edit_dir(out, [{"op": "set_stress", **bad}])


# ------------------------------------------------------------------ nozzle allowables
def test_nozzle_limit_priority_and_ratio():
    prj = straight()
    n = {"ref": "A.N1", "line": "S1", "F_ope_n": 3000.0, "M_ope_nm": 900.0}
    assert nzl.limits(prj, STD, n) == (None, None) and nzl.ratio(prj, STD, n) == 0.0 and not nzl.any_limits(prj, STD)
    prj.nozzle_allow_per_nps = {"generic": [400.0, 100.0]}                              # per NPS inch, NPS 6 line
    assert nzl.limits(prj, STD, n) == (2400.0, 600.0) and nzl.ratio(prj, STD, n) == pytest.approx(1.5) and nzl.any_limits(prj, STD)
    prj.eq("A").nozzles[0].allow_force_n = 6000.0                                       # the nozzle's own value wins for that quantity
    assert nzl.limits(prj, STD, n) == (6000.0, 600.0)
    assert nzl.ratio(prj, STD, n) == pytest.approx(1.5)                                 # moment still governs
    assert nzl.limits(prj, STD.model_copy(update={"nozzle_force_limit_n": 1000.0}), {**n, "ref": "B.N2"}) == (2400.0, 600.0)


def test_nozzle_overload_is_an_error_and_the_message_names_the_allowable():
    prj = straight()
    build_model(prj)
    F = max(n["F_ope_n"] for n in prj._stress[0].nozzles)
    prj2 = straight()
    prj2.eq("A").nozzles[0].allow_force_n = F * 0.5
    std, routes, rep = build_model(prj2)
    e = [i for i in rep.items if i.check == "stress_nozzle" and i.severity == "error"]
    assert e and "allowable" in e[0].message and "A.N1" in e[0].message


def test_nozzle_allowable_ops(tmp_path):
    out = str(tmp_path / "o")
    run(straight(), out)
    editing.edit_dir(out, [{"op": "set_nozzle_allowables", "equipment": "A", "nozzle": "N1", "force": 5000, "moment": 2000},
                           {"op": "set_nozzle_allowables", "kind": "pump", "force_per_nps": 300, "moment_per_nps": 120}])
    p, _ = editing.load_state(out)
    assert p.eq("A").nozzles[0].allow_force_n == 5000 and p.nozzle_allow_per_nps == {"pump": [300.0, 120.0]}
    editing.edit_dir(out, [{"op": "set_nozzle_allowables", "kind": "pump"}])
    assert editing.load_state(out)[0].nozzle_allow_per_nps == {}
    for bad in ({"equipment": "A", "nozzle": "X"}, {"equipment": "A", "nozzle": "N1", "force": -1}, {"kind": "pump", "force_per_nps": -1, "moment_per_nps": 1}, {}):
        with pytest.raises(editing.EditError):
            editing.edit_dir(out, [{"op": "set_nozzle_allowables", **bad}])


# ------------------------------------------------------------------ flange leakage
def test_flange_leakage_equivalent_pressure_formula_and_check():
    prj = straight()
    prj.specs["A1"].rating = "CL300"
    prj.lines[0].design_pressure_bar = 10.0
    prj.lines[0].design_temp_c = 100.0
    n = {"ref": "A.N1", "line": "S1", "F_axial_n": 5000.0, "M_bend_nm": 1500.0}
    fl = nzl.flange_leakage(prj, STD, n)
    G = STD.flange_g_factor * 168.3
    assert fl["G"] == pytest.approx(G)
    assert fl["p_eq_bar"] == pytest.approx(10.0 + 10.0 * (16 * 1500e3 / (math.pi * G ** 3) + 4 * 5000.0 / (math.pi * G ** 2)))
    assert fl["cls"] == 300 and fl["rating_bar"] == pytest.approx(675 * 0.0689476, rel=1e-6)
    assert nzl.flange_leakage(prj, STD, {**n, "line": "NOPE"}) is None
    prj.lines[0].design_pressure_bar = None
    assert nzl.flange_leakage(prj, STD, n) is None
    prj.specs["A1"].rating = "PN40"
    prj.lines[0].design_pressure_bar = 10.0
    assert nzl.flange_leakage(prj, STD, n) is None                                    # unknown class: not guessed


def test_flange_leakage_error_in_qc():
    prj = straight()
    prj.specs["A1"].rating = "CL300"
    prj.pt_ratings = {"300": [[20, 21.0], [400, 20.0]]}                                # tiny rating: any pipe load makes it leak
    std, routes, rep = build_model(prj)
    e = [i for i in rep.items if i.check == "flange_leakage"]
    assert e and "Class 300" in e[0].message and "equivalent pressure" in e[0].message


# ------------------------------------------------------------------ expansion joints
def alpha_dT(prj):
    ln = prj.lines[0]
    tbl, _ = materials.table_for(prj.spec_view("A1").spec.material, None)
    return materials.properties(tbl, ln.design_temp_c)["alpha"] * (ln.design_temp_c - prj.install_temp_c)


def test_bellows_takes_the_growth_and_the_anchors_carry_thrust_plus_spring_force():
    prj = straight()
    prj.lines[0].expansion_joints = [{"s": 9000.0, "length_mm": 400.0, "rate_n_mm": 300.0, "capacity_mm": 80.0}]
    std, routes, rep = build_model(prj)
    res = prj._stress[0]
    assert len(res.joints) == 1
    L = sum(math.dist(a, b) for a, b in zip(routes["S1"].points, routes["S1"].points[1:]))
    growth = alpha_dT(prj) * L
    j = res.joints[0]
    assert abs(j["axial_mm"]) == pytest.approx(growth, rel=0.08) and j["lateral_mm"] < 1.0
    dm = prj.dims(prj.lines[0])
    thrust = 20.0 * 0.1 * math.pi / 4 * dm.od ** 2
    assert j["thrust_n"] == pytest.approx(thrust)
    fx = [abs(n["F_ope_xyz"][0]) for n in res.nozzles]
    assert all(f == pytest.approx(thrust + 300.0 * abs(j["axial_mm"]), rel=0.04) for f in fx)         # pressure thrust + rate x compression, at both anchors
    assert not [i for i in rep.items if i.check == "expansion_joint" and i.severity == "error"]
    assert any(i.check == "expansion_joint" and i.severity == "warning" and "main anchor" in i.message for i in rep.items)
    # without the joint the same pipe is overstressed or loads the nozzles much more
    plain = straight()
    build_model(plain)
    assert max(abs(n["F_ope_xyz"][0]) for n in plain._stress[0].nozzles) > 5 * max(fx)


def test_joint_capacity_and_validation_ops(tmp_path):
    prj = straight()
    prj.lines[0].expansion_joints = [{"s": 9000.0, "rate_n_mm": 300.0, "capacity_mm": 5.0}]
    std, routes, rep = build_model(prj)
    assert any(i.check == "expansion_joint" and i.severity == "error" and "capacity" in i.message for i in rep.items)
    out = str(tmp_path / "o")
    run(straight(), out)
    editing.edit_dir(out, [{"op": "add_expansion_joint", "line": "S1", "s": 9000, "rate_n_mm": 250, "capacity_mm": 80}])
    p, r = editing.load_state(out)
    assert p.lines[0].expansion_joints[0]["rate_n_mm"] == 250 and r["S1"].status == "routed"
    for bad in ({"line": "NOPE", "s": 9000}, {"line": "S1", "s": "x"}, {"line": "S1", "s": 9000, "length_mm": 50}, {"line": "S1", "s": 9000, "capacity_mm": -5}):
        with pytest.raises(editing.EditError):
            editing.edit_dir(out, [{"op": "add_expansion_joint", **bad}])
    editing.edit_dir(out, [{"op": "remove_expansion_joint", "line": "S1"}])
    assert editing.load_state(out)[0].lines[0].expansion_joints == []
    with pytest.raises(editing.EditError):
        editing.edit_dir(out, [{"op": "remove_expansion_joint", "line": "S1"}])


def test_expansion_failure_message_offers_a_joint():
    prj = straight()
    prj.lines[0].design_temp_c = 400.0
    std, routes, rep = build_model(prj)
    e = [i for i in rep.items if i.check == "stress_expansion"]
    assert e and "expansion joint" in e[0].message and "movement capacity" in e[0].message
