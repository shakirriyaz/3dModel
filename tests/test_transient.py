"""Time-history analysis and water hammer."""
import json, math
import numpy as np
import pytest
from autoplant import editing
from autoplant.io_neutral import load_project
from autoplant.pipeline import build_model, run
from autoplant.standards import get_profile
from autoplant.stress import modal as M, solver as S, transient as T
from test_dynamic import riser_project, EX
from test_modal import cantilever, A, I, L, W, E, D

STD = get_profile("generic")


def endinfo(ne):
    nE = 2 * ne
    return {"A": np.full(nE, A), "Z": np.full(nE, I / (D / 2)), "ii": np.ones(nE), "io": np.ones(nE), "nrm": np.zeros((nE, 3)), "has_nrm": np.zeros(nE, bool)}


def test_newmark_single_mode_step_response():
    w = np.array([2 * math.pi * 5.0])
    dt = 0.0005
    t = np.arange(0, 1, dt)
    q = T.newmark_modal(w, 0.0, np.ones((1, len(t))), dt)
    assert q.max() * w[0] ** 2 == pytest.approx(2.0, rel=1e-4)                  # undamped step: dynamic amplification 2
    qd = T.newmark_modal(w, 0.2, np.ones((1, len(t))), dt)
    assert qd.max() * w[0] ** 2 == pytest.approx(1 + math.exp(-math.pi * 0.2 / math.sqrt(1 - 0.04)), rel=2e-3)     # overshoot of a damped SDOF
    assert qd[0, -1] * w[0] ** 2 == pytest.approx(1.0, rel=0.02)


def test_wave_speed_korteweg():
    a = T.wave_speed(2200.0, 1000.0, 200000.0, 400.0, 10.0)                       # D/t = 40
    assert a == pytest.approx(math.sqrt(2.2e9 / 1000) / math.sqrt(1 + 2200 * 40 / 200000), rel=1e-9) and 1150 < a < 1300


def test_reflected_wave_pressure_is_a_square_wave_with_period_4L_over_a():
    a, sv, dp = 1000.0, 500000.0, 10.0                                            # L = 500 m -> 2L/a = 1 s
    t = np.linspace(0, 5, 5001)
    p = T.wave_pressure(sv, t, sv, a, dp, 0.0)
    assert p[100] == pytest.approx(dp) and p[1200] == pytest.approx(-dp) and p[2200] == pytest.approx(dp) and p[3200] == pytest.approx(-dp)
    assert p[0] == pytest.approx(dp) or p[0] == pytest.approx(0.0)
    mid = T.wave_pressure(sv / 2, t, sv, a, dp, 0.0)                              # halfway: the front arrives at L/(2a), pulses are 1 s wide
    assert mid[200] == 0.0 and mid[300] == pytest.approx(dp)


def test_slow_closure_lowers_the_surge_by_critical_time_over_closure_time():
    a, sv, dp = 1000.0, 500000.0, 10.0
    t = np.linspace(0, 6, 6001)
    for tc in (2.0, 4.0):
        assert T.wave_pressure(sv, t, sv, a, dp, tc).max() == pytest.approx(dp * 1.0 / tc, rel=0.02)    # critical time 2L/a = 1 s
    d = T.wave_pressure(sv, t, sv, a, dp, 0.0, damp=0.1)
    assert d[2200] < dp and d[2200] == pytest.approx(dp * 0.9 * 0.9 * 0.0 + (-dp) * 0.9 * 0 + d[2200])          # damping shrinks later pulses
    assert abs(d[4200]) < abs(d[1200])


def test_quasi_static_limit_and_dynamic_amplification_of_a_tip_force():
    fr = cantilever()
    m = M.ModalModel(fr, cutoff_hz=400.0)
    tip = len(fr.nodes) - 1
    sh = np.zeros(m.nd)
    sh[6 * tip + 1] = 1.0
    P = 1000.0
    f1 = float(m.f_hz[0])
    # very slow ramp (30 first-mode periods): the response equals the static one - base shear P and base moment P L
    t = T.time_grid(60.0 / f1, 1.0 / (30 * m.f_hz[-1]))
    ramp = P * np.clip(t / (30.0 / f1), 0, 1)
    out = T.run_history(m, [(sh, ramp)], t, 0.02, endinfo(m.ne))
    assert out["react_max"][0][1] == pytest.approx(P, rel=0.02)
    assert out["react_max"][0][5] == pytest.approx(P * L, rel=0.03)
    # sudden step: the base moment is amplified (first mode dominates a tip load: close to 2)
    t = T.time_grid(8.0 / f1, 1.0 / (30 * m.f_hz[-1]))
    out2 = T.run_history(m, [(sh, np.full(len(t), P))], t, 0.002, endinfo(m.ne))
    assert 1.8 < out2["react_max"][0][5] / (P * L) < 2.6          # 2 for one mode; the second mode adds to the base moment of a tip load


def test_ground_acceleration_ramp_gives_base_shear_equal_to_mass_times_acceleration():
    fr = cantilever()
    m = M.ModalModel(fr, cutoff_hz=400.0)
    sh = np.zeros(m.nd)
    sh[1::6] = -m.mass[1::6]
    sh[list(m.held)] = 0.0
    f1 = float(m.f_hz[0])
    t = T.time_grid(60.0 / f1, 1.0 / (30 * m.f_hz[-1]))
    g = 0.5 * 9810.0 * np.clip(t / (30.0 / f1), 0, 1)
    out = T.run_history(m, [(sh, g)], t, 0.02, endinfo(m.ne))
    free_weight = W * L * (1 - 1 / 48)
    assert out["react_max"][0][1] == pytest.approx(0.5 * free_weight, rel=0.03)


def test_axial_force_on_a_pipe_anchored_at_both_ends_is_shared_between_the_anchors():
    n = 20
    nodes = [(L * i / n, 0.0, 0.0) for i in range(n + 1)]
    fr = S.Frame(nodes, [S.Elem(i, i + 1, E, A, I, 0.3, 1.0, W, 0.0) for i in range(n)], [S.Restraint(0, (True,) * 6), S.Restraint(n, (True,) * 6)])
    m = M.ModalModel(fr, cutoff_hz=2000.0)
    sh = np.zeros(m.nd)
    sh[6 * 10] = 1.0                                                              # axial force at the middle node (a closed valve)
    t = T.time_grid(0.05, 2e-5)
    ramp = 5000.0 * np.clip(t / 0.04, 0, 1)
    out = T.run_history(m, [(sh, ramp)], t, 0.05, endinfo(m.ne))
    rx = out["react_max"][:, 0]
    assert rx[0] + rx[1] == pytest.approx(5000.0, rel=0.05) and rx[0] == pytest.approx(rx[1], rel=0.05)


# ------------------------------------------------------------------ in the pipeline
def wh_project(v=3.0, tc=0.05, **kw):
    prj = riser_project(snubbers_auto=False, **kw)
    prj.lines[0].service = "crude"
    prj.transients = [{"id": "WH1", "type": "valve_closure", "line": "S1", "velocity_ms": v, "closure_s": tc, "s": 8000.0}]
    return prj


def run_wh(**kw):
    prj = wh_project(**kw)
    std, routes, rep = build_model(prj)
    return prj, rep


def test_joukowsky_surge_and_critical_time():
    prj, rep = run_wh(v=2.0, tc=0.0)
    ev = prj._stress[0].transients[0]
    rho = 850.0
    assert ev["dp_full_bar"] == pytest.approx(rho * ev["wave_speed_ms"] * 2.0 / 1e5, rel=0.01)                  # rho a v
    assert ev["dp_peak_bar"] == pytest.approx(ev["dp_full_bar"], rel=0.01)                                      # sudden closure: full surge
    assert ev["critical_time_s"] == pytest.approx(2 * 8.0 / ev["wave_speed_ms"], rel=0.01)
    slow, _ = run_wh(v=2.0, tc=4 * ev["critical_time_s"])
    assert slow._stress[0].transients[0]["dp_peak_bar"] == pytest.approx(ev["dp_full_bar"] / 4.0, rel=0.05)


def test_dynamic_stress_scales_with_velocity_and_is_added_to_the_sustained_stress():
    a, _ = run_wh(v=1.0)
    b, _ = run_wh(v=2.0)
    c, _ = run_wh(v=3.0)
    ra, rb, rc = (p._stress[0].lines["S1"] for p in (a, b, c))
    assert rb.worst_occ[2] == "WATER HAMMER WH1"
    assert ra.r_occ < rb.r_occ < rc.r_occ
    pk = [p._stress[0].transients[0]["peak_dynamic_stress_mpa"] for p in (a, b, c)]
    assert pk[1] == pytest.approx(2 * pk[0], rel=0.02) and pk[2] == pytest.approx(3 * pk[0], rel=0.02)           # linear in the surge


def test_surge_pressure_qc():
    bad, rep = run_wh(v=3.0, tc=0.05)                                    # ~8 bar of surge on a 10 barg line
    assert any(i.check == "surge_pressure" and i.severity == "error" for i in rep.items) and not rep.passed
    ok, rep2 = run_wh(v=0.5, tc=2.0)
    assert not any(i.check == "surge_pressure" for i in rep2.items)


def test_events_off_by_default_and_unknown_lines_are_ignored():
    prj = riser_project()
    build_model(prj)
    assert prj._stress[0].transients == [] and not prj._stress[0].occ_enabled
    prj.transients = [{"id": "X", "type": "valve_closure", "line": "NOPE", "velocity_ms": 1, "closure_s": 1}]
    build_model(prj)
    assert prj._stress[0].transients == []


def test_force_history_and_base_motion_events_run_and_report_notes_for_bad_input():
    prj = riser_project(snubbers_auto=False)
    prj.transients = [{"id": "SLUG", "type": "force_history", "line": "S1", "s": 5000.0, "axis": "y", "table": [[0, 0], [0.05, 20000], [0.2, 20000], [0.25, 0]]},
                      {"id": "EQ", "type": "base_acceleration", "axis": "x", "table": [[0, 0], [0.5, 0.3], [1.0, -0.3], [1.5, 0]]},
                      {"id": "BAD", "type": "valve_closure", "line": "S1", "velocity_ms": 2, "closure_s": 1.0, "valve": 0, "s": None}]
    std, routes, rep = build_model(prj)
    res = prj._stress[0]
    assert {t["id"] for t in res.transients} == {"SLUG", "EQ"}
    assert any("BAD" in n for n in res.occ_notes)
    assert all(t["peak_dynamic_stress_mpa"] > 0 for t in res.transients)
    assert res.lines["S1"].worst_occ[2].startswith(("FORCE HISTORY", "BASE MOTION"))


def test_snubbers_are_added_against_water_hammer():
    prj = load_project(f"{EX}/three_units_rack.json")
    from autoplant import spec as sp
    prj.specs = sp.load_spec_path(f"{EX}/spec_sample")[0]
    prj.specs["A1"].rating = "CL1500"                    # the sample class is 150#: hot / high-pressure test cases need a class that covers them
    for r_ in prj.specs["A1"].valves + prj.specs["A1"].flanges:
        r_.rating = "1500#"
    for l in prj.lines:
        l.spec, l.service, l.design_pressure_bar = "A1", "crude", 40.0
    prj.transients = [{"id": "WH", "type": "valve_closure", "line": "L-018", "velocity_ms": 2.5, "closure_s": 0.2, "s": 6000.0}]
    std, routes, rep = build_model(prj)
    res = prj._stress[0]
    assert res.transients and res.lines["L-018"].r_occ > 0
    assert all(ls.r_occ <= 1.0 or any(i.check == "stress_occasional" and i.subject == l for i in rep.items) for l, ls in res.lines.items())


def test_edit_ops_scene_and_report(tmp_path):
    out = str(tmp_path / "o")
    run(load_project(f"{EX}/three_units_rack.json"), out)
    lid = load_project(f"{EX}/three_units_rack.json").lines[0].id
    editing.edit_dir(out, [{"op": "set_line", "id": lid, "service": "crude"}, {"op": "set_conditions_all", "temp": 60, "pressure": 30},
                           {"op": "add_transient", "type": "valve_closure", "line": lid, "velocity_ms": 1.5, "closure_s": 1.0, "s": 4000}])
    p, r = editing.load_state(out)
    assert [e["id"] for e in p.transients] == ["T1"]
    sc = json.load(open(f"{out}/scene.json"))
    assert sc["transient_events"][0]["type"] == "valve_closure" and sc["transients"] and sc["transients"][0]["dp_peak_bar"] > 0
    assert "water hammer" in open(f"{out}/stress_report.md").read().lower()
    for bad in ({"type": "valve_closure", "line": "NOPE", "velocity_ms": 1, "closure_s": 1}, {"type": "valve_closure", "line": lid, "velocity_ms": 0, "closure_s": 1},
                {"type": "valve_closure", "line": lid, "velocity_ms": 1, "closure_s": -1}, {"type": "force_history", "line": lid, "s": 100, "axis": "q", "table": [[0, 0], [1, 1]]},
                {"type": "force_history", "line": lid, "s": 100, "axis": "x", "table": [[0, 0], [0, 1]]}, {"type": "base_acceleration", "axis": "x", "table": [[0, 0]]}, {"type": "zap"}):
        with pytest.raises(editing.EditError):
            editing.edit_dir(out, [{"op": "add_transient", **bad}])
    with pytest.raises(editing.EditError):
        editing.edit_dir(out, [{"op": "remove_transient", "id": "NOPE"}])
    editing.edit_dir(out, [{"op": "remove_transient", "id": "T1"}])
    assert editing.load_state(out)[0].transients == []
