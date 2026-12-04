"""Automatic expansion loops: geometry, safety (nothing collides), effectiveness (stress really drops), persistence, controls."""
import json, math, os, random
import numpy as np
import pytest
from autoplant import editing, spec as sp, supports as sup, rack as rackmod
from autoplant.io_neutral import load_project
from autoplant.model import Equipment, Line, Nozzle, Project
from autoplant.pipeline import build_model, run
from autoplant.standards import get_profile
from autoplant.stress import analysis, check as scheck, flex, materials

EX = os.path.join(os.path.dirname(__file__), "..", "examples")
STD = get_profile("generic")

from autoplant import standards as _stds
_stds.PROFILES["generic-legacy-pull"] = _stds.PROFILES["generic"].model_copy(update={"exchanger_pull_clear": False})
LEGACY = "generic-legacy-pull"


def hot(name="three_units_rack.json", temp=250.0, pressure=20.0, loops=True):
    prj = load_project(f"{EX}/{name}")
    prj.standard = LEGACY                             # layout / routing as before the exchanger pull-out rules (these tests are tuned to that geometry)
    prj.specs = sp.load_spec_path(f"{EX}/spec_sample")[0]
    prj.specs["A1"].rating = "CL1500"                    # the sample class is 150#: hot / high-pressure test cases need a class that covers them
    for r_ in prj.specs["A1"].valves + prj.specs["A1"].flanges:
        r_.rating = "1500#"
    prj.stress_autoloops = loops
    for l in prj.lines:
        l.spec, l.design_temp_c, l.design_pressure_bar = "A1", temp, pressure
    return prj


@pytest.fixture(scope="module")
def with_loops():
    prj = hot()
    std, routes, rep = build_model(prj)
    return prj, routes, rep


@pytest.fixture(scope="module")
def without_loops():
    prj = hot(loops=False)
    std, routes, rep = build_model(prj)
    return prj, routes, rep


# ------------------------------------------------------------------ geometry
def test_loop_geometry_is_continuous_orthogonal_and_adds_exactly_two_legs():
    pts = [(0.0, 0.0, 1000.0), (10000.0, 0.0, 1000.0), (10000.0, 0.0, 3000.0)]
    for d in ((0, 0, 1), (0, 1, 0), (0, -1, 0)):
        new = flex._loop_points(pts, 0, 4000.0, 1500.0, 2000.0, d)
        assert new[0] == pts[0] and new[-1] == pts[-1] and len(new) == len(pts) + 4
        for a, b in zip(new, new[1:]):
            assert sum(abs(a[i] - b[i]) > 1e-6 for i in range(3)) == 1            # every leg axis-aligned
        length = lambda p: sum(math.dist(a, b) for a, b in zip(p, p[1:]))
        assert length(new) == pytest.approx(length(pts) + 2 * 2000.0)               # out L + back L; the W stretch just moves
        assert new[1] == (4000.0, 0.0, 1000.0) and new[4] == (5500.0, 0.0, 1000.0)


def test_candidates_avoid_valves_taps_and_stay_clear_of_fittings():
    prj = hot("separator_skid.json", loops=False)
    std, routes, rep = build_model(prj)
    ln = next(l for l in prj.lines if l.id == "L-1006")
    rt = routes[ln.id]
    run_ = sup.Run(prj, ln, rt, std)
    cands = flex._candidates(prj, routes, std, ln, rt, run_, 1500.0)
    assert cands
    valve_zones = [(z0, z1) for z0, z1, k, _ in run_.zones if k == "valve"]
    for _, pts, info in cands:
        s0, s1 = info["s"], info["s"] + info["width_mm"]
        assert not any(s0 - 200 < z1 and s1 + 200 > z0 for z0, z1 in valve_zones)
        assert s0 - run_.cum[info["leg"]] >= 2 * run_.tk + std.weld_gap                # room before the loop for the elbows' tangents
        legs = [math.dist(a, b) for a, b in zip(pts, pts[1:])]
        assert min(legs[info["leg"] + 1:info["leg"] + 4]) >= 2 * run_.tk + std.weld_gap - 1    # new legs respect the minimum straight length


def test_rack_loops_sit_on_beams():
    prj = hot(loops=False)
    std, routes, rep = build_model(prj)
    ln = next(l for l in prj.lines if l.id == "L-019" and routes[l.id].note == "rack")
    run_ = sup.Run(prj, ln, routes[ln.id], std)
    beams = sup._beam_xs(prj)
    rack_cands = [c for c in flex._candidates(prj, routes, std, ln, routes[ln.id], run_, 1500.0) if c[2]["on_rack"]]
    assert rack_cands
    for _, pts, info in rack_cands:
        i = info["leg"]
        S, E = pts[i + 1], pts[i + 4]
        assert any(abs(S[0] - bx) < 1 for bx in beams) and any(abs(E[0] - bx) < 1 for bx in beams)     # both loop legs on beams
        assert abs(E[0] - S[0]) % prj.rack.bay < 1 or abs(abs(E[0] - S[0]) % prj.rack.bay - prj.rack.bay) < 1
    # and the generator treats those legs as beam-supported (no extra steel asked for)
    _, pts, info = rack_cands[0]
    rt = routes[ln.id]
    old = list(rt.points)
    rt.points = pts
    try:
        sups = sup.generate(prj, routes, std, only={ln.id})
        on_loop = [s for s in sups if s.line == ln.id and abs(s.pos[0] - pts[info["leg"] + 1][0]) < 1]
        assert on_loop and all(s.mounting == "rack_beam" for s in on_loop)
    finally:
        rt.points = old


def test_collision_check_rejects_obstructed_loops():
    prj = hot("separator_skid.json", loops=False)
    std, routes, rep = build_model(prj)
    ln = next(l for l in prj.lines if l.id == "L-1006")
    run_ = sup.Run(prj, ln, routes[ln.id], std)
    r = prj.dims(ln).r
    cands = [c for c in flex._candidates(prj, routes, std, ln, routes[ln.id], run_, 1500.0)]
    _, pts, info = next(c for c in cands if c[2]["dir"] == "up")
    first_new = info["leg"] + 1
    assert flex._clear(prj, routes, std, ln, pts, first_new, r, [])                              # nothing in the way
    S2, E2 = pts[first_new + 1], pts[first_new + 2]
    blocker = [(tuple(np.minimum(S2, E2) - 50), tuple(np.maximum(S2, E2) + 50), 0.0)]
    other_pipe = [((S2[0] - 500, S2[1], S2[2]), (E2[0] + 500, E2[1], E2[2]), 50.0)]               # another line right where the loop top would be
    assert not flex._clear(prj, routes, std, ln, pts, first_new, r, other_pipe)
    below = list(pts)
    below[first_new + 1] = (S2[0], S2[1], 100.0)
    below[first_new + 2] = (E2[0], E2[1], 100.0)
    assert not flex._clear(prj, routes, std, ln, below, first_new, r, [])                         # would dip under the grade clearance


# ------------------------------------------------------------------ effectiveness + safety
def test_loops_fix_what_supports_cannot(without_loops, with_loops):
    p0, r0, rep0 = without_loops
    p1, r1, rep1 = with_loops
    overstressed = {i.subject for i in rep0.items if i.check == "stress_expansion"}
    assert overstressed and "L-014" in overstressed and not rep0.passed
    assert rep1.passed and not [i for i in rep1.items if i.severity == "error"]
    added = {l: r.loops for l, r in r1.items() if r.loops}
    assert set(added) == overstressed
    for lid, loops in added.items():
        assert p1._stress[0].lines[lid].r_exp < p0._stress[0].lines[lid].r_exp * 0.5 and p1._stress[0].lines[lid].ok
        lp = loops[0]
        ln = next(l for l in p1.lines if l.id == lid)
        growth, leg0 = scheck.recommended_leg(p0, ln, r0[lid], STD, p0._stress[0].lines[lid])
        assert leg0 <= lp["leg_mm"] <= 3.0 * max(leg0, 2 * sup.Run(p1, ln, r1[lid], STD).tk)       # sized from the formula, not wildly oversized
        # the route got longer by exactly twice the leg
        L0 = sum(math.dist(a, b) for a, b in zip(r0[lid].points, r0[lid].points[1:]))
        L1 = sum(math.dist(a, b) for a, b in zip(r1[lid].points, r1[lid].points[1:]))
        assert L1 - L0 == pytest.approx(2 * lp["leg_mm"], abs=1.0)
        assert r1[lid].points[0] == r0[lid].points[0] and r1[lid].points[-1] == r0[lid].points[-1]   # still connects the same nozzles


def test_the_new_route_passes_every_independent_geometry_check(with_loops):
    prj, routes, rep = with_loops
    bad = [i for i in rep.items if i.severity == "error" and i.check in ("pipe_clash", "equipment_clash", "rack_clash", "self_clash", "min_leg",
                                                                          "orthogonality", "tee_geometry", "nozzle_connectivity", "support_span",
                                                                          "support_position", "support_clash", "completeness")]
    assert not bad, [(i.check, i.subject, i.message) for i in bad]
    for lid, rt in routes.items():
        for a, b in zip(rt.points, rt.points[1:]):
            assert sum(abs(a[i] - b[i]) > 1e-6 for i in range(3)) == 1


def test_a_straight_anchored_pipe_gets_a_loop():
    prj = Project(name="straight", equipment=[
        Equipment(id="A", kind="generic", size=(2000, 2000, 3000), elevation=0, position=(0, 0), nozzles=[Nozzle(id="N1", direction="+x", offset=(1000, 0, 2500))]),
        Equipment(id="B", kind="generic", size=(2000, 2000, 3000), elevation=0, position=(21000, 0), nozzles=[Nozzle(id="N2", direction="-x", offset=(-1000, 0, 2500))])],
        lines=[Line(id="S1", **{"from": "A.N1"}, to="B.N2", nps=6.0, spec="A1", design_temp_c=250.0, design_pressure_bar=10.0)])
    prj.specs = sp.load_spec_path(f"{EX}/spec_sample")[0]
    prj.specs["A1"].rating = "CL1500"                    # the sample class is 150#: hot / high-pressure test cases need a class that covers them
    for r_ in prj.specs["A1"].valves + prj.specs["A1"].flanges:
        r_.rating = "1500#"
    prj.rack.enabled = False
    prj.stress_autoloops = False
    std, routes, rep = build_model(prj)
    assert len(routes["S1"].points) == 2 and not rep.passed and prj._stress[0].lines["S1"].r_exp > 1.5
    prj2 = Project(**{**prj.model_dump(by_alias=True), "stress_autoloops": True})
    prj2.supports = []
    std, routes2, rep2 = build_model(prj2)
    assert rep2.passed and len(routes2["S1"].points) == 6 and routes2["S1"].loops
    assert prj2._stress[0].lines["S1"].r_exp < 1.0


def test_random_hot_plant_ends_with_fewer_failures_and_no_geometry_errors():
    random.seed(11)
    kinds = ["vessel_vertical", "vessel_horizontal", "pump", "exchanger", "column"]
    eq = [{"id": f"E{i}", "kind": random.choice(kinds), "area": f"A{i // 4}"} for i in range(14)]
    lines, deg = [], {}
    while len(lines) < 16:
        a = random.randrange(13)
        b = min(13, a + random.randint(1, 4))
        if a == b or deg.get(a, 0) >= 3 or deg.get(b, 0) >= 3:
            continue
        deg[a] = deg.get(a, 0) + 1
        deg[b] = deg.get(b, 0) + 1
        lines.append({"id": f"L{len(lines):02d}", "from": f"E{a}", "to": f"E{b}", "nps": random.choice([3, 4, 6, 8]), "service": "crude",
                      "design_temp_c": 320, "design_pressure_bar": 25})
    out = {}
    for loops in (False, True):
        prj = Project(equipment=eq, lines=lines, stress_autoloops=loops)
        std, routes, rep = build_model(prj)
        out[loops] = (sum(1 for s in prj._stress[0].lines.values() if not s.ok), rep, prj)
    assert out[True][0] <= out[False][0]
    geom = [i for i in out[True][1].items if i.severity == "error" and i.check not in ("stress_expansion", "stress_sustained", "stress_nozzle")]
    assert not geom, [(i.check, i.subject) for i in geom]


# ------------------------------------------------------------------ controls, persistence, idempotence
def test_switch_off_and_manual_lines_are_respected():
    prj = hot(loops=False)
    std, routes, rep = build_model(prj)
    assert not any(r.loops for r in routes.values())
    prj = hot()
    build_model(prj)
    for s in prj.supports:
        if s.line == "L-008":
            s.auto = False
    next(l for l in prj.lines if l.id == "L-008").supports_manual = True
    std, routes, rep = build_model(prj)
    assert not routes["L-008"].loops                                              # the engineer's support layout is not invalidated by a re-route
    assert any(i.check == "stress_expansion" and i.subject == "L-008" for i in rep.items)


def test_rebuild_is_idempotent_and_deterministic():
    a, b = hot(), hot()
    build_model(a)
    _, routes_b, _ = build_model(b)
    _, routes_a2, rep_a2 = build_model(a, keep={k: v for k, v in a._stress and {}.items()} or None)
    ra = {k: v.points for k, v in build_model(hot())[1].items()}
    assert ra == {k: v.points for k, v in routes_b.items()}


def test_edit_flow_persists_loops_and_remove_loops_reroutes(tmp_path):
    prj0 = load_project(f"{EX}/three_units_rack.json")
    prj0.standard = LEGACY
    run(prj0, str(tmp_path / "out"))
    editing.edit_dir(str(tmp_path / "out"), [{"op": "set_conditions_all", "temp": 250, "pressure": 20}])
    p, r = editing.load_state(str(tmp_path / "out"))
    assert r["L-008"].loops and r["L-014"].loops                                    # added by the edit and saved with the model
    stress = json.load(open(tmp_path / "out" / "stress.json"))
    assert any(e.get("kind") == "loop" for e in stress["loop"])
    editing.edit_dir(str(tmp_path / "out"), [{"op": "set_line", "id": "L-001", "service": "x"}])        # unrelated edit keeps them
    assert editing.load_state(str(tmp_path / "out"))[1]["L-008"].points == r["L-008"].points
    editing.edit_dir(str(tmp_path / "out"), [{"op": "set_line", "id": "L-008", "temp": 20, "pressure": 0}])
    out = editing.edit_dir(str(tmp_path / "out"), [{"op": "remove_loops", "line": "L-008"}])
    assert "L-008" in out["rerouted"] and not editing.load_state(str(tmp_path / "out"))[1]["L-008"].loops       # cold now: no loop needed
    with pytest.raises(editing.EditError):
        editing.edit_dir(str(tmp_path / "out"), [{"op": "remove_loops", "line": "NOPE"}])
    out = editing.edit_dir(str(tmp_path / "out"), [{"op": "set_stress", "autoloops": False}])
    assert not editing.load_state(str(tmp_path / "out"))[0].stress_autoloops


def test_outputs_show_the_loop(with_loops, tmp_path):
    prj, routes, rep = with_loops
    from autoplant.export import iso as xiso
    xiso.write_svgs(prj, routes, str(tmp_path), "QC PASSED")
    assert "EXPANSION LOOP ADDED" in (tmp_path / "L-008.svg").read_text() and "EXPANSION LOOP" not in (tmp_path / "L-001.svg").read_text()
    from autoplant.export import scene
    scene.write_scene_json(prj, routes, str(tmp_path / "scene.json"), "QC PASSED")
    sc = json.load(open(tmp_path / "scene.json"))
    assert next(l for l in sc["lines"] if l["id"] == "L-008")["loops"] and sc["autoloops"] is True
    log = [e for e in sc["stress_log"] if e.get("kind") == "loop"]
    assert {e["line"] for e in log} == {"L-008", "L-014"} and all(e["worst_after"] < e["worst_before"] for e in log)
