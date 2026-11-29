"""Pipework design rules: vents/drains, valve stems and access, pump suction, maintenance zones, slope, insulation."""
import math, os
import pytest
from autoplant import editing, pipework as pw, bom
from autoplant.io_neutral import load_project
from autoplant.model import Equipment, Line, Nozzle, Project, Route, Support
from autoplant.pipeline import build_model, run
from autoplant.standards import get_profile

EX = os.path.join(os.path.dirname(__file__), "..", "examples")
STD = get_profile("generic")


def route(lid, pts, valves=()):
    return Route(line_id=lid, status="routed", points=[tuple(map(float, p)) for p in pts], valve_positions=[(v, tuple(map(float, p))) for v, p in valves])


def proj(equipment=(), lines=()):
    prj = Project(name="pw", equipment=list(equipment), lines=list(lines))
    prj.rack.enabled = False
    return prj


def test_high_and_low_points_are_found_between_vertical_legs():
    up_over = [(0, 0, 1000), (0, 0, 5000), (4000, 0, 5000), (8000, 0, 5000), (8000, 0, 1000)]
    assert [(h["kind"], h["i0"], h["i1"]) for h in pw.high_low_points(up_over)] == [("high", 1, 2)]       # two collinear legs = one run
    down_up = [(0, 0, 5000), (0, 0, 1000), (4000, 0, 1000), (4000, 0, 5000)]
    assert [h["kind"] for h in pw.high_low_points(down_up)] == ["low"]
    staircase = [(0, 0, 1000), (0, 0, 3000), (3000, 0, 3000), (3000, 0, 5000), (6000, 0, 5000)]
    assert pw.high_low_points(staircase) == []                                                             # rises all along: no extreme
    plain = [(0, 0, 1000), (5000, 0, 1000), (5000, 3000, 1000)]
    assert pw.high_low_points(plain) == []


def test_vents_for_liquid_high_points_and_drains_for_every_low_point():
    ln = Line(id="L1", **{"from": "A"}, to="B", nps=6, service="water")
    gas = Line(id="L2", **{"from": "A"}, to="B", nps=6, service="gas")
    prj = proj(lines=[ln, gas])
    pts = [(0, 0, 1000), (0, 0, 5000), (4000, 0, 5000), (4000, 0, 1000), (9000, 0, 1000), (9000, 0, 5000), (12000, 0, 5000), (12000, 0, 1000)]
    out = pw._vents_drains(prj, route("L1", pts), ln, STD)
    assert [(v["kind"], v["nps"]) for v in out] == [("vent", 0.75), ("drain", 0.75), ("vent", 0.75)]
    assert out[0]["pos"][2] == 5000 and out[0]["s"] == pytest.approx(4000 + 2000) and out[0]["tap_z"] > 5000        # tapped from the top, at the leg centre
    assert out[1]["tap_z"] < 1000 and out[1]["fits"]
    g = pw._vents_drains(prj, route("L2", pts), gas, STD)
    assert [v["kind"] for v in g] == ["drain"]                                                                   # gas: no vent
    short = [(0, 0, 1000), (0, 0, 5000), (200, 0, 5000), (200, 0, 1000)]
    assert not pw._vents_drains(prj, route("L1", short), ln, STD)[0]["fits"]
    assert pw._vd_nps(STD, 10) == 1.0 and pw._vd_nps(STD, 18) == 1.5


def test_vent_drain_assemblies_appear_in_the_mto_and_in_the_model():
    prj = load_project(f"{EX}/three_units_rack.json")
    std, routes, rep = build_model(prj)
    n = sum(len(r.vents_drains) for r in routes.values())
    assert n > 0
    mto = bom.build_mto(prj, routes)
    assert sum(r["qty"] for r in mto if r["code"].startswith("VENT-DRAIN")) == n


def test_stem_orientation_prefers_up_and_falls_back_sideways():
    eq = Equipment(id="E", kind="generic", size=(1000, 1000, 1000), elevation=0, position=(50000, 50000))
    a = Line(id="L1", **{"from": "E"}, to="E", nps=4)
    prj = proj([eq], [a])
    rt = route("L1", [(0, 0, 1500), (6000, 0, 1500)], [("gate", (3000, 0, 1500))])
    res = pw.valve_stems(prj, {"L1": rt}, STD)["L1"][0]
    assert res == ("up", True, "")
    # a pipe crossing right above the valve blocks "up"
    b = Line(id="L2", **{"from": "E"}, to="E", nps=4)
    prj2 = proj([eq], [a, b])
    above = route("L2", [(3000, -3000, 1900), (3000, 3000, 1900)])
    stem, ok, hit = pw.valve_stems(prj2, {"L1": rt, "L2": above}, STD)["L1"][0]
    assert stem in ("+y", "-y") and ok                                                          # horizontal pipe along x: stem to the side
    # no direction free -> reported
    around = [route("L2", [(3000, -3000, 1900), (3000, 3000, 1900)]), route("L3", [(2000, -300, 1500), (4000, -300, 1500)]), route("L4", [(2000, 300, 1500), (4000, 300, 1500)])]
    prj3 = proj([eq], [a, b, Line(id="L3", **{"from": "E"}, to="E", nps=4), Line(id="L4", **{"from": "E"}, to="E", nps=4)])
    stem, ok, hit = pw.valve_stems(prj3, {"L1": rt, "L2": around[0], "L3": around[1], "L4": around[2]}, STD)["L1"][0]
    assert not ok and hit.startswith("line")
    items = pw.check(prj3, {"L1": rt, "L2": around[0], "L3": around[1], "L4": around[2]}, STD)
    assert any(i.check == "valve_access" and "blocked" in i.message for i in items)


def test_vertical_pipe_valve_stem_is_horizontal_and_check_valves_are_skipped():
    assert pw._stem_candidates([0, 0, 1]) == ["+x", "-x", "+y", "-y"]
    assert pw._stem_candidates([1, 0, 0])[0] == "up" and "+x" not in pw._stem_candidates([1, 0, 0])
    env = pw._envelope((0, 0, 1000), "up", 6.0, STD)
    assert env[0][2] == 1000 and env[1][2] == pytest.approx(1000 + 250 + 35 * 6) and env[1][0] == pytest.approx(150 + 12 * 6)
    prj = proj(lines=[Line(id="L1", **{"from": "E"}, to="E", nps=4)])
    rt = route("L1", [(0, 0, 1500), (6000, 0, 1500)], [("check", (3000, 0, 1500))])
    assert pw.valve_stems(prj, {"L1": rt}, STD)["L1"] == [("up", True, "")]


def test_operability_warning_for_high_handwheels():
    low = proj(lines=[Line(id="L1", **{"from": "E"}, to="E", nps=4)])
    hi = proj(lines=[Line(id="L1", **{"from": "E"}, to="E", nps=4)])
    assert not [i for i in pw.check(low, {"L1": route("L1", [(0, 0, 900), (6000, 0, 900)], [("gate", (3000, 0, 900))])}, STD) if i.check == "valve_operability"]
    items = pw.check(hi, {"L1": route("L1", [(0, 0, 4500), (6000, 0, 4500)], [("gate", (3000, 0, 4500))])}, STD)
    assert any(i.check == "valve_operability" for i in items)


def test_pump_suction_straight_length():
    pump = Equipment(id="P", kind="pump", size=(1800, 800, 900), elevation=0, position=(10000, 0), nozzles=[Nozzle(id="S", direction="-x", offset=(-900, 0, 450))])
    ln = Line(id="L1", **{"from": "V.N"}, to="P.S", nps=6)
    prj = proj([pump], [ln])
    dm = prj.dims(ln)
    good = route("L1", [(0, 0, 4000), (0, 0, 450), (9100, 0, 450)])
    bad = route("L1", [(0, 0, 4000), (8400, 0, 4000), (8400, 0, 450), (9100, 0, 450)])
    assert not [i for i in pw.check(prj, {"L1": good}, STD) if i.check == "pump_suction"]
    msgs = [i for i in pw.check(prj, {"L1": bad}, STD) if i.check == "pump_suction"]
    assert msgs and f"{STD.pump_suction_straight_d * dm.od:.0f}" in msgs[0].message
    disch = Line(id="L2", **{"from": "P.S"}, to="V.N", nps=6)                                    # leaving the pump: no suction rule
    assert not [i for i in pw.check(proj([pump], [disch]), {"L2": bad.model_copy(update={"line_id": "L2"})}, STD) if i.check == "pump_suction"]


def test_maintenance_zones():
    pump = Equipment(id="P", kind="pump", size=(1800, 800, 900), elevation=0, position=(0, 0))
    hx = Equipment(id="H", kind="exchanger", size=(5000, 900, 900), elevation=600, position=(20000, 0))
    zones = {n: (lo, hi) for n, lo, hi, _ in pw.maintenance_boxes(pump, STD)}
    assert zones["front clearance"][1][1] == pytest.approx(-400) and zones["front clearance"][0][1] == pytest.approx(-400 - STD.pump_clearance_mm)
    assert zones["lifting space"][0][2] == pytest.approx(900) and zones["lifting space"][1][2] == pytest.approx(900 + STD.pump_lift_clearance_mm)
    pull = pw.maintenance_boxes(hx, STD)[0]
    assert pull[1][0] == pytest.approx(22500) and pull[2][0] == pytest.approx(22500 + 5000)
    blocker = Equipment(id="X", kind="generic", size=(1000, 1000, 1000), elevation=0, position=(25000, 0))
    other = Line(id="L9", **{"from": "A"}, to="B", nps=4)
    prj = proj([pump, hx, blocker], [other])
    pipe_over_pump = route("L9", [(-3000, 0, 1900), (3000, 0, 1900)])
    items = pw.check(prj, {"L9": pipe_over_pump}, STD)
    msgs = [i.message for i in items if i.check == "maintenance_clearance"]
    assert any("lifting space of P" in m and "line L9" in m for m in msgs) and any("tube bundle pull-out of H" in m and "equipment X" in m for m in msgs)
    clean = [i for i in pw.check(proj([pump, hx], []), {}, STD) if i.check == "maintenance_clearance"]
    assert clean == []


def test_slope_is_realised_by_support_heights():
    ln = Line(id="L1", **{"from": "A"}, to="B", nps=4, slope_pct=0.5)
    prj = proj(lines=[ln])
    rt = route("L1", [(0, 0, 2000), (10000, 0, 2000), (10000, 0, 4000), (15000, 0, 4000)])
    prj.supports = [Support(id=f"S{k}", line="L1", s=s, pos=(0, 0, 0), mounting="stanchion", height=1500.0) for k, s in enumerate((7000, 11000, 15000))]
    pw.apply_slopes(prj, {"L1": rt})
    assert [s.shim_mm for s in prj.supports] == [pytest.approx(-35.0), pytest.approx(-50.0), pytest.approx(-65.0)]        # 0.5 % of the horizontal length only
    assert [s.height for s in prj.supports] == [pytest.approx(1465.0), pytest.approx(1450.0), pytest.approx(1435.0)]
    assert all("SLOPE 0.5 %" in s.note for s in prj.supports)
    pw.apply_slopes(prj, {"L1": rt})                                                                                   # idempotent shim values
    assert prj.supports[0].shim_mm == pytest.approx(-35.0)
    ln.slope_pct = None
    pw.apply_slopes(prj, {"L1": rt})
    assert all(s.shim_mm == 0 for s in prj.supports)


def test_exact_segment_distance():
    assert pw._seg_dist((0, 0, 0), (10, 0, 0), (0, 5, 0), (10, 5, 0)) == pytest.approx(5.0)                  # parallel
    assert pw._seg_dist((0, 0, 0), (10, 0, 0), (5, -5, 3), (5, 5, 3)) == pytest.approx(3.0)                  # skew perpendicular, interior points
    assert pw._seg_dist((0, 0, 0), (10, 0, 0), (12, 0, 0), (15, 0, 0)) == pytest.approx(2.0)                 # collinear gap
    assert pw._seg_dist((0, 0, 0), (0, 0, 0), (3, 4, 0), (3, 4, 0)) == pytest.approx(5.0)


def test_insulation_enlarges_the_clash_radius_and_keeps_the_gap():
    a = Line(id="A1", **{"from": "E"}, to="E", nps=4, insulation_mm=50)
    b = Line(id="B1", **{"from": "E"}, to="E", nps=4)
    prj = proj(lines=[a, b])
    assert prj.dims(a).rc == pytest.approx(prj.dims(a).r + 50) and prj.dims(b).rc == prj.dims(b).r
    need = prj.dims(a).rc + prj.dims(b).rc + STD.pipe_gap_insulated
    close = {"A1": route("A1", [(0, 0, 1000), (6000, 0, 1000)]), "B1": route("B1", [(0, need - 20, 1000), (6000, need - 20, 1000)])}
    far = {"A1": close["A1"], "B1": route("B1", [(0, need + 20, 1000), (6000, need + 20, 1000)])}
    assert any(i.check == "insulation_clearance" for i in pw.check(prj, close, STD))
    assert not any(i.check == "insulation_clearance" for i in pw.check(prj, far, STD))


def test_routed_insulated_lines_keep_apart():
    prj = load_project(f"{EX}/separator_skid.json")
    for l in prj.lines:
        l.insulation_mm = 50.0
    std, routes, rep = build_model(prj)
    assert not [i for i in rep.items if i.check == "pipe_clash" and i.severity == "error"]
    bare = load_project(f"{EX}/separator_skid.json")
    std, routes0, rep0 = build_model(bare)
    assert sum(len(r.points) for r in routes.values()) >= 0 and rep.errors <= rep0.errors + 2


def test_edit_ops_for_insulation_and_slope(tmp_path):
    out = str(tmp_path / "o")
    run(load_project(f"{EX}/separator_skid.json"), out)
    lid = load_project(f"{EX}/separator_skid.json").lines[0].id
    editing.edit_dir(out, [{"op": "set_line", "id": lid, "insulation": 40, "slope": 0.5}])
    p, r = editing.load_state(out)
    ln = next(l for l in p.lines if l.id == lid)
    assert ln.insulation_mm == 40 and ln.slope_pct == 0.5 and r[lid].status == "routed"
    for bad in ({"insulation": 500}, {"insulation": -1}, {"slope": 20}):
        with pytest.raises(editing.EditError):
            editing.edit_dir(out, [{"op": "set_line", "id": lid, **bad}])
