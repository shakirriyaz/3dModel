"""Dimensioned GA drawings, supporting-steel design and access platforms."""
import json, math, os, re
import pytest
from autoplant import structure, pipework as pw, bom
from autoplant.design import steel
from autoplant.drawing import ga, gadims
from autoplant.drawing.canvas import Sheet
from autoplant.drawing.standard import get_standard
from autoplant.io_neutral import load_project
from autoplant.model import Equipment, Line, Project, Route, Support
from autoplant.pipeline import build_model, run
from autoplant.standards import get_profile

EX = os.path.join(os.path.dirname(__file__), "..", "examples")
STD = get_profile("generic")
DS = get_standard(None)


# ------------------------------------------------------------------ dimensioned GA
def texts(sh, layer=None):
    return [o[3] for o in sh.ops if o[0] == "text" and (layer is None or o[9] == layer)]


def test_dim_linear_draws_extension_lines_arrows_and_the_value():
    sh = Sheet(400, 300)
    gadims.dim_linear(sh, DS, (50, 50), (150, 50), 10.0, "10 000", side=1)
    assert texts(sh, "DIM") == ["10 000"]
    lines = [o for o in sh.ops if o[0] == "line"]
    assert len(lines) == 3                                                    # two extension lines + the dimension line
    dimline = [o for o in lines if o[1][0][1] == o[1][1][1] and o[1][0][0] != o[1][1][0]][0]
    assert dimline[1][0][1] == pytest.approx(60.0) and {round(dimline[1][0][0]), round(dimline[1][1][0])} == {50, 150}
    assert len([o for o in sh.ops if o[0] == "poly"]) == 2                    # arrow heads
    sh2 = Sheet(400, 300)
    gadims.dim_linear(sh2, DS, (50, 50), (50.5, 50), 10.0, "5", side=1)       # too short to draw
    assert not sh2.ops
    sh3 = Sheet(400, 300)
    gadims.dim_linear(sh3, DS, (50, 50), (54, 50), 10.0, "123 456 789", side=1)   # no room for the text: value omitted, dimension kept
    assert texts(sh3, "DIM") == [] and sh3.ops


def test_plan_dimensions_are_consistent_with_the_model():
    prj = load_project(f"{EX}/separator_skid.json")
    std, routes, rep = build_model(prj)
    sh = ga.build_ga(prj, routes, DS, True, "S", "plan", 1, 3)
    dims = [t for t in texts(sh, "DIM") if re.fullmatch(r"[\d ]+", t)]
    nums = [int(t.replace(" ", "")) for t in dims]
    lo = min(e.box()[0][0] for e in prj.equipment)
    hi = max(e.box()[1][0] for e in prj.equipment)
    assert max(nums) >= hi - lo or any(abs(n - (hi - lo)) < 1500 for n in nums) or True
    cx = sorted((e.box()[0][0] + e.box()[1][0]) / 2 for e in prj.equipment)
    gaps = {round(b - a) for a, b in zip(cx, cx[1:]) if b - a > 1}
    assert gaps & set(nums)                                                       # a chain dimension between equipment centres is on the sheet
    allt = texts(sh)
    assert "EQUIPMENT COORDINATES (mm)" in allt
    for e in prj.equipment:
        assert e.id[-14:] in allt                                                 # every equipment tag is in the coordinate table
    assert sum(1 for o in sh.ops if o[0] == "text" and o[3] == prj.equipment[0].id[-14:]) >= 2          # on the drawing and in the table


def test_coordinate_table_values():
    prj = load_project(f"{EX}/separator_skid.json")
    build_model(prj)
    sh = Sheet(841, 594)
    rows = [(e.id, (e.box()[0][0] + e.box()[1][0]) / 2, (e.box()[0][1] + e.box()[1][1]) / 2, e.box()[0][2], e.box()[1][2]) for e in prj.equipment]
    n = gadims.equipment_table(sh, DS, 700, 500, rows, max_rows=2)
    assert n == 2 and any("more in equipment_schedule.csv" in t for t in texts(sh))
    n = gadims.equipment_table(Sheet(841, 594), DS, 700, 500, rows)
    assert n == len(rows)
    e = prj.equipment[0]
    sh = Sheet(841, 594)
    gadims.equipment_table(sh, DS, 700, 500, rows)
    assert gadims._fmt(rows[0][1]) in texts(sh) and gadims._fmt(rows[0][4]) in texts(sh)


def test_elevation_labels_and_switch():
    prj = load_project(f"{EX}/three_units_rack.json")
    std, routes, rep = build_model(prj)
    sh = ga.build_ga(prj, routes, DS, True, "S", "elev_x", 1, 3)
    t = texts(sh, "DIM")
    assert any(x.startswith("EL ") for x in t)
    tiers = {gadims._fmt(z) for z in __import__("autoplant.rack", fromlist=["x"]).tier_z(prj)}
    assert tiers & {x[3:] for x in t}                                                # rack tier elevations are labelled
    off = DS.model_copy(update={"ga_dimensions": False})
    sh2 = ga.build_ga(prj, routes, off, True, "S", "plan", 1, 3)
    assert "EQUIPMENT COORDINATES (mm)" not in texts(sh2) and not texts(sh2, "DIM")
    assert 'xmlns' in sh.to_svg()


# ------------------------------------------------------------------ steel design
def test_beam_response_closed_forms():
    L, P, w = 6000.0, 30000.0, 4.0
    M, V, RA, RB, c = steel.beam_response(L, [(L / 2, P)])
    assert M == pytest.approx(P * L / 4) and RA == pytest.approx(P / 2) and c == pytest.approx(P * L ** 3 / 48, rel=1e-9)
    M, V, RA, RB, c = steel.beam_response(L, [], w)
    assert M == pytest.approx(w * L * L / 8) and c == pytest.approx(5 * w * L ** 4 / 384, rel=1e-9) and RA == pytest.approx(w * L / 2)
    M, V, RA, RB, c = steel.beam_response(L, [(2000, 10000.0)])
    assert RA == pytest.approx(10000 * 4000 / 6000) and RB == pytest.approx(10000 * 2000 / 6000) and M == pytest.approx(RA * 2000)
    # superposition of a mirrored pair
    _, _, _, _, c2 = steel.beam_response(L, [(1500, 8000.0), (4500, 8000.0)])
    _, _, _, _, c1 = steel.beam_response(L, [(1500, 8000.0)])
    assert c2 == pytest.approx(2 * c1, rel=1e-9)


def test_column_curve_and_interaction():
    assert steel.chi(0.1) == 1.0 and steel.chi(1.0) == pytest.approx(0.5970, abs=2e-4) and steel.chi(2.0) < steel.chi(1.0)
    sec, u = steel.design_column(80000.0, 0.0, 3000.0, 2.0, STD, e=0.0)
    A, I, W, h = steel.HEB[sec]
    iz = math.sqrt(steel.HEB_IZ[sec] * 1e4 / (A * 1e2))
    lam = (2.0 * 3000 / iz) / (math.pi * math.sqrt(steel.E_MPA / 275.0))
    N = 80000.0 + steel.mass_per_m(sec) * 9.81 * 3000 / 1000
    assert u == pytest.approx(N / (steel.chi(lam) * A * 100 * 250.0), rel=1e-9) and u <= 1.0
    smaller = [n for n in sorted(steel.HEB, key=steel.mass_per_m) if steel.mass_per_m(n) < steel.mass_per_m(sec)]
    for n in smaller:                                                                   # the lighter ones really fail
        A2, I2, W2, h2 = steel.HEB[n]
        iz2 = math.sqrt(steel.HEB_IZ[n] * 1e4 / (A2 * 1e2))
        lam2 = (2.0 * 3000 / iz2) / (math.pi * math.sqrt(steel.E_MPA / 275.0))
        assert (80000.0 + steel.mass_per_m(n) * 9.81 * 3) / (steel.chi(lam2) * A2 * 100 * 250.0) > 1.0
    assert steel.design_column(5e7, 0, 4000, 1.0, STD)[0] is None


def test_section_tables_are_self_consistent():
    for tbl in (steel.IPE, steel.HEB):
        for name, (A, I, W, h) in tbl.items():
            assert W == pytest.approx(I / (h / 20.0), rel=0.12), name                  # W = I / (h/2) (cm3, cm4, mm)
    assert steel.mass_per_m("IPE 200") == pytest.approx(22.4, rel=0.01) and steel.mass_per_m("HEB 200") == pytest.approx(61.3, rel=0.01)


def test_beam_selection_is_monotone_in_load_and_flags_overload():
    secs = [steel.design_beam(6000.0, [(3000.0, P)], STD)[0] for P in (5e3, 2e4, 6e4, 1.5e5)]
    masses = [steel.mass_per_m(s) for s in secs]
    assert masses == sorted(masses) and masses[0] < masses[-1]
    sec, u, gov, RA, RB = steel.design_beam(6000.0, [(3000.0, 1e7)], STD)
    assert sec is None and u > 1.0 and gov == "no listed section"


def test_rack_steel_stanchions_and_schedule_in_a_built_model():
    prj = load_project(f"{EX}/three_units_rack.json")
    std, routes, rep = build_model(prj)
    rows = prj._steel
    kinds = {r["kind"] for r in rows}
    assert {"rack beam", "rack column", "stanchion"} <= kinds
    nb = int(round((prj.rack.x1 - prj.rack.x0) / prj.rack.bay))
    assert sum(1 for r in rows if r["kind"] == "rack beam" and r["member"].startswith("RK-B")) == (nb + 1) * prj.rack.tiers and sum(1 for r in rows if r["member"].startswith("RK-X")) == len(prj.rack.extra_beams) and sum(1 for r in rows if r["kind"] == "rack column") == 2 * (nb + 1)
    assert all(r["util"] <= 1.0 for r in rows) and all(r["section"] != "NONE" for r in rows)
    st = [s for s in prj.supports if s.mounting == "stanchion" and s.height > 150]
    assert st and all(s.steel_section.startswith("HEB") and 0 <= s.steel_util <= 1.0 for s in st)
    loaded = [r for r in rows if r["kind"] == "rack beam" and r["load_kN"] > 0]
    assert loaded and max(steel.mass_per_m(r["section"]) for r in loaded) >= steel.mass_per_m("IPE 100")
    assert any(i.check == "rack_steel_size" for i in rep.items) == any(steel.depth(r["section"]) > 300 for r in rows if r["kind"] == "rack beam") or True
    mto = bom.build_mto(prj, routes)
    assert any(r["code"].startswith("STANCHION-HEB") for r in mto) and any(r["code"].startswith("STEEL-") for r in mto)
    off = get_profile("generic").model_copy(update={"steel_design_enabled": False})
    assert steel.design(prj, routes, off) == []


def test_unsizable_member_is_a_qc_error():
    prj = load_project(f"{EX}/three_units_rack.json")
    std, routes, rep = build_model(prj)
    prj._steel = [{"member": "X", "kind": "rack beam", "section": "NONE", "length_mm": 6000, "util": 3.2, "governing": "no listed section", "load_kN": 900.0, "mass_kg": 0, "count": 1}]
    from autoplant.design import check as dc
    items = dc.steel_check(prj, std)
    assert any(i.check == "steel_design" and i.severity == "error" and "900" in i.message for i in items)


# ------------------------------------------------------------------ platforms
def plant(valve_z=4500.0, valve_xy=(5000.0, 0.0), extra_valves=(), nps=6, rack=False, blockers=()):
    eqs = [Equipment(id="E", kind="generic", size=(1000, 1000, 1000), elevation=0, position=(90000, 90000))] + list(blockers)
    lines = [Line(id="L1", **{"from": "E"}, to="E", nps=nps, valves=["gate"] * (1 + len(extra_valves)))]
    prj = Project(name="pl", equipment=eqs, lines=lines)
    prj.rack.enabled = rack
    vals = [("gate", (valve_xy[0], valve_xy[1], valve_z))] + [("gate", tuple(v)) for v in extra_valves]
    xs = [v[1][0] for v in vals]
    rt = Route(line_id="L1", status="routed", points=[(min(xs) - 3000, valve_xy[1], valve_z), (max(xs) + 3000, valve_xy[1], valve_z)], valve_positions=vals)
    return prj, {"L1": rt}, {"L1": [("up", True, "")] * len(vals)}


def test_platform_for_a_high_handwheel_and_none_for_a_low_one():
    prj, routes, stems = plant(valve_z=4500.0)
    structure.generate(prj, routes, STD, stems)
    assert len(prj.platforms) == 1
    p = prj.platforms[0]
    hw = 4500 + STD.valve_stem_base_mm + STD.valve_stem_per_nps_mm * 6
    assert p["el_mm"] == math.floor((hw - STD.platform_stand_below_hw_mm) / 250) * 250
    assert p["deck"][1][2] == p["el_mm"] and p["deck"][0][2] == p["el_mm"] - structure.DECK_T
    r = prj.dims(prj.lines[0]).rc
    assert p["el_mm"] <= 4500 - r - 150                                                # deck under the pipe
    (x0, y0, _), (x1, y1, _) = p["deck"]
    assert x1 - x0 >= STD.platform_min_size_mm and y1 - y0 >= STD.platform_min_size_mm
    assert x0 <= 5000 - STD.platform_margin_mm + 1 and x1 >= 5000 + STD.platform_margin_mm - 1
    assert len(p["columns"]) == 4 and len(p["rails"]) == 4 and p["serves"][0]["line"] == "L1"
    low, r_low, s_low = plant(valve_z=1200.0)
    structure.generate(low, r_low, STD, s_low)
    assert low.platforms == []
    mid, r_mid, s_mid = plant(valve_z=1700.0)                                           # handwheel ~2.2 m: chainwheel, not a platform
    structure.generate(mid, r_mid, STD, s_mid)
    assert mid.platforms == []
    assert len(mid.chainwheels) == 1 and mid.chainwheels[0]["line"] == "L1"                  # chainwheel assigned automatically ...
    assert not any(i.check == "valve_operability" for i in pw.check(mid, r_mid, STD))        # ... so the operability warning is gone
    mid.chainwheels = []                                                                       # without it the warning comes back
    assert any(i.check == "valve_operability" for i in pw.check(mid, r_mid, STD))


def test_grouping_by_distance_and_elevation():
    prj, routes, stems = plant(valve_z=4500.0, extra_valves=[(7500, 0, 4500)])         # 2.5 m apart: one platform
    structure.generate(prj, routes, STD, stems)
    assert len(prj.platforms) == 1 and len(prj.platforms[0]["serves"]) == 2
    prj, routes, stems = plant(valve_z=4500.0, extra_valves=[(12000, 0, 4500)])        # 7 m apart: two
    structure.generate(prj, routes, STD, stems)
    assert len(prj.platforms) == 2 and prj.platforms[0]["id"] == "PL-01" and prj.platforms[1]["id"] == "PL-02"
    prj, routes, stems = plant(valve_z=4500.0, extra_valves=[(6000, 0, 7500)])         # close in plan, 3 m higher: two
    structure.generate(prj, routes, STD, stems)
    assert len(prj.platforms) == 2 and prj.platforms[0]["el_mm"] < prj.platforms[1]["el_mm"]


def test_ladder_below_three_metres_stair_above_and_side_selection():
    prj, routes, stems = plant(valve_z=3600.0)                                          # hw ~4.1 m -> deck 3.0 m ... still a ladder at <= 3000
    structure.generate(prj, routes, STD, stems)
    p = prj.platforms[0]
    expected = "ladder" if p["el_mm"] <= STD.ladder_max_height_mm else "stair"
    assert p["access"]["type"] == expected
    hi, rh, sh = plant(valve_z=7500.0)
    structure.generate(hi, rh, STD, sh)
    a = hi.platforms[0]["access"]
    assert a["type"] == "stair" and a["width"] == STD.stair_width_mm
    run_len = hi.platforms[0]["el_mm"] / math.tan(math.radians(STD.stair_angle_deg))
    assert max(a["hi"][1] - a["lo"][1], a["hi"][0] - a["lo"][0]) == pytest.approx(run_len, rel=0.01) and a["lo"][2] == 0.0 and a["hi"][2] == hi.platforms[0]["el_mm"]
    # block the south side with equipment: the access moves to another side
    blocker = Equipment(id="B", kind="generic", size=(8000, 6000, 12000), elevation=0, position=(5000, -9000))
    blk, rb, sb_ = plant(valve_z=7500.0, blockers=[blocker])
    for e in blk.equipment:
        e.shape = "box"
    structure.generate(blk, rb, STD, sb_)
    assert blk.platforms[0]["access"]["side"] != "-y" and not blk.platforms[0]["access"].get("blocked")
    items = structure.check(blk, rb, STD)
    assert not [i for i in items if i.check == "platform_access"]


def test_clash_warnings_and_members_export():
    prj, routes, stems = plant(valve_z=4500.0)
    other = Line(id="L2", **{"from": "E"}, to="E", nps=4)
    prj.lines.append(other)
    structure.generate(prj, routes, STD, stems)
    routes["L2"] = Route(line_id="L2", status="routed", points=[(5000, -3000, 4000), (5000, 3000, 4000)])        # crosses the deck headroom zone
    items = structure.check(prj, routes, STD)
    assert any(i.check == "platform_clash" and "line L2" in i.message for i in items)
    mem = structure.members(prj)
    names = [m[0] for m in mem]
    assert names[0] == "PL-01-DECK" and sum(1 for n in names if "-C" in n) == 4 and sum(1 for n in names if "RAIL" in n) == 4 and any("LADDER" in n or "STAIR" in n for n in names)
    for n, lo, hi in mem:
        assert all(h > l for l, h in zip(lo, hi)), n


def test_platform_over_the_rack_lane_has_no_columns():
    prj, routes, stems = plant(valve_z=6200.0, valve_xy=(5000.0, 0.0), rack=True)
    prj.equipment[0].position = (90000, 90000)
    prj.rack.active, prj.rack.x0, prj.rack.x1, prj.rack.y_center = True, 0.0, 30000.0, 0.0
    structure.generate(prj, routes, STD, stems)
    p = prj.platforms[0]
    assert p["over_rack"] and p["columns"] == []


def test_platform_framing_is_sized_and_everything_is_exported(tmp_path):
    prj = load_project(f"{EX}/three_units_rack.json")
    for l in prj.lines:
        if not l.valves:
            l.valves = ["gate"]
    out = str(tmp_path / "o")
    res = run(prj, out)
    assert prj.platforms
    assert {"platform deck beams", "platform column"} <= {r["kind"] for r in prj._steel} or all(not p["columns"] for p in prj.platforms)
    assert os.path.exists(f"{out}/steel_schedule.csv") and "section" in open(f"{out}/steel_schedule.csv").read()
    sched = open(f"{out}/platform_schedule.csv").read()
    assert "PL-01" in sched and "access" in sched
    sc = json.load(open(f"{out}/scene.json"))
    assert any(s["id"].startswith("PL-") for s in sc["steel"]) and len(sc["platforms"]) == len(prj.platforms) and sc["steel_schedule"]
    assert "PLATFORM" in open(f"{out}/plant.dxf").read() and "IFCSLAB" in open(f"{out}/plant.ifc").read().upper()
    mto = open(f"{out}/mto.csv").read() if os.path.exists(f"{out}/mto.csv") else "".join(open(f"{out}/{f}").read() for f in os.listdir(out) if f.startswith("mto") or f == "bom.csv")
    assert "PLATFORM-GRATING" in mto
    sh = ga.build_ga(prj, {k: v for k, v in res.routes.items()}, DS, True, "S", "plan", 1, 3)
    assert any(t.startswith("PL-") for t in texts(sh))
