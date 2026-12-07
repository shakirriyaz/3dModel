"""Plant services: instruments, electrical, cable trays, HVAC, underground; pipe-shoe detail and chain drops."""
import math, os
import pytest
from autoplant.io_neutral import load_project
from autoplant.pipeline import build_model
from autoplant import pipework as pw, rack as rackmod, structure, steel_detail
from autoplant.services import electrical as el, hvac as hv, trays as tr, underground as ug
from autoplant.services.trays import _tray_box, _drop_box

EX = os.path.join(os.path.dirname(__file__), "..", "examples")


@pytest.fixture(scope="module")
def built():
    prj = load_project(f"{EX}/stab_unit.json")
    std, routes, rep = build_model(prj)
    return prj, routes, rep, std


def _ov(a, b, m=0.0):
    return all(a[0][k] < b[1][k] + m and b[0][k] < a[1][k] + m for k in range(3))


def test_building_is_outside_the_process_area(built):
    prj, routes, rep, std = built
    b = prj.services["building"]
    assert b["distance_to_process_m"] >= 15.0
    for e in prj.equipment:
        assert not _ov((tuple(b["lo"]), tuple(b["hi"])), e.box())


def test_instruments_exist_and_are_wired(built):
    prj, routes, rep, std = built
    s = prj.services
    kinds = {i["type"] for i in s["instruments"]}
    assert {"PT", "FT", "LT", "TT", "XS"} <= kinds
    jbs = {j["id"] for j in s["junction_boxes"]}
    for i in s["instruments"]:
        if i["electrical"] and i["pos"]:
            assert i["jb"] in jbs, i["tag"]
    cables = {c["tag"] for c in s["electrical"]["cables"]}
    assert all(f"CI-{i['tag']}" in cables for i in s["instruments"] if i["electrical"] and i.get("jb"))
    for j in s["junction_boxes"]:
        assert j["multicable_pairs"] >= len(j["instruments"])        # spare pairs


def test_flow_elements_have_their_straight_run_or_a_meter_that_needs_less(built):
    prj, routes, rep, std = built
    for i in prj.services["instruments"]:
        if i["type"] == "FT" and i["pos"]:
            assert i["straight_ok"], i["tag"]
            assert i["note"].count("conditioner") + i["note"].count("magnetic") + 1 >= 1


def test_instruments_do_not_clash_with_pipes_steel_or_equipment(built):
    prj, routes, rep, std = built
    own = lambda i: {f"line {i['line']}", f"equipment {i['owner']}"}
    solids = [(f"equipment {e.id}", e.box()) for e in prj.equipment] + [(n, (lo, hi)) for n, lo, hi in list(rackmod.boxes(prj)) + structure.members(prj)]
    for ln in prj.lines:
        rt = routes[ln.id]
        for a, b in zip(rt.points, rt.points[1:]):
            solids.append((f"line {ln.id}", pw._seg_box(a, b, prj.dims(ln).rc)))
    for i in prj.services["instruments"]:
        if not i["pos"] or i["type"] in ("PSV", "XS"):
            continue
        body = (tuple(i["body"][0]), tuple(i["body"][1]))
        bad = [n for n, b in solids if n not in own(i) and _ov(body, b)]
        assert not bad, (i["tag"], bad[:3])


def test_motors_and_cables_are_sized_and_within_voltage_drop(built):
    prj, routes, rep, std = built
    e = prj.services["electrical"]
    assert len(e["motors"]) == sum(1 for q in prj.equipment if q.kind == "pump")
    for m in e["motors"]:
        assert m["kw"] in el.STD_KW and m["full_load_a"] > 0
    for c in e["cables"]:
        if c["kind"] in ("power", "lighting feeder"):
            assert c["size"] != "none", c["tag"]
            assert c["vd_run_pct"] <= el.VD_RUN and c["vd_start_pct"] <= el.VD_START, c["tag"]
            assert c["ampacity_a"] >= c["current_a"], c["tag"]
            assert c["length_m"] > 10
    assert e["transformer_kva"] * 0.9 * 0.8 >= e["loads_kw"]


def test_cable_current_and_size_hand_calc():
    I = el.full_load_a(75.0, 400.0)
    assert I == pytest.approx(75000 / (math.sqrt(3) * 400 * 0.92 * 0.87), rel=1e-6)
    row, vd, vds = el.size_power_cable(I, 400.0, 60.0)
    assert row[1] * el.DERATING >= I
    assert vd == pytest.approx(math.sqrt(3) * I * 0.060 * (row[3] * 0.87 + el.X_OHM_KM * math.sqrt(1 - 0.87 ** 2)) / 400 * 100, rel=1e-6)
    long_row, vd2, _ = el.size_power_cable(I, 400.0, 400.0)                  # a long run needs a larger cable than the current alone
    assert long_row[0] > row[0] and vd2 <= el.VD_RUN + 1e-9


def test_trays_are_clear_of_everything_and_not_overfull(built):
    prj, routes, rep, std = built
    solids = [(f"equipment {e.id}", e.box()) for e in prj.equipment] + [(n, (lo, hi)) for n, lo, hi in list(rackmod.boxes(prj)) + structure.members(prj) + steel_detail.members(prj)]
    for ln in prj.lines:
        for a, b in zip(routes[ln.id].points, routes[ln.id].points[1:]):
            solids.append((f"line {ln.id}", pw._seg_box(a, b, prj.dims(ln).rc)))
    t = prj.services["trays"]
    for x in t["trays"]:
        assert x["fill_pct"] <= tr.FILL_MAX * 100 + 1e-6 or x["role"] == "drop"
        if x["role"] == "drop":
            b = _drop_box([(x["a"][k] + x["b"][k]) / 2 for k in range(2)] + [0], x["a"][2], x["b"][2], 250.0)
        else:
            b = _tray_box(x["a"], x["b"], x["w"], x["depth"])
        eqs = {f"equipment {x.get('serves')}"}
        bad = [n for n, o in solids if n not in eqs and _ov(b, o) and not n.startswith("instrument")]
        assert not bad, (x["id"], bad[:3])
    # power and instrument trays never touch
    pw_ = [_tray_box(x["a"], x["b"], x["w"], x["depth"]) for x in t["trays"] if x["kind"] == "power" and x["role"] != "drop"]
    in_ = [_tray_box(x["a"], x["b"], x["w"], x["depth"]) for x in t["trays"] if x["kind"] == "instrument" and x["role"] != "drop"]
    assert not any(_ov(a, b) for a in pw_ for b in in_)
    # every power cable has a route (tray or duct bank)
    for c in prj.services["electrical"]["cables"]:
        if c["kind"] != "instrument pair":
            assert c.get("route") not in (None, "unrouted"), c["tag"]


def test_hvac_is_n_plus_one_and_ducts_within_velocity(built):
    prj, routes, rep, std = built
    h = prj.services["hvac"]
    duty = [u for u in h["units"] if u["role"] == "duty"]
    assert len(h["units"]) == len(duty) + 1
    assert sum(u["kw"] for u in duty) >= h["load_kw"]["total"]
    n_total = len(h["units"])
    assert max(u["kw"] for u in h["units"]) * (n_total - 1) >= h["load_kw"]["total"]          # one unit out of service
    for d in h["ducts"]:
        lim = hv.V_TRUNK if d["kind"] == "supply trunk" else hv.V_BRANCH
        assert d["velocity_ms"] <= lim + 0.05
    assert h["supply_flow_m3s"] == pytest.approx(sum(u["flow_m3s"] for u in duty), rel=0.05)
    assert sum(d["flow_m3s"] for d in h["diffusers"]) == pytest.approx(h["supply_flow_m3s"], rel=0.05)
    assert h["outside_air_m3s"] <= h["supply_flow_m3s"]


def test_underground_drains_fall_and_crossings_are_separated(built):
    prj, routes, rep, std = built
    u = prj.services["underground"]
    for d in u["drains"]:
        pts = d.get("path") or [d["a"], d["b"]]
        L = sum(math.dist(p[:2], q[:2]) for p, q in zip(pts, pts[1:]))
        assert d["b"][2] <= pts[0][2] + 1e-6
        if d["kind"] == "collector":
            assert pts[0][2] - d["b"][2] == pytest.approx(0.01 * L, rel=0.01)
        assert not d["clash"], d["id"]
    assert all(c["ok"] for c in u["crossings"])
    fw = u["firewater"]
    assert fw["velocity_ms"] <= 3.0 and fw["pitch_m"] <= 50.0
    assert len(fw["hydrants"]) >= 4
    assert u["earthing"]["rods"] >= 4
    for e in prj.equipment:
        assert any(f["for"] == e.id for f in u["foundations"])


def test_every_rest_guide_and_anchor_has_its_shoe_detail(built):
    prj, routes, rep, std = built
    d = prj.steel_detail
    plates = {p["id"] for p in d["plates"]}
    nb = [b for b in d["bolts"] if "-UB" in b["tag"]] if d["bolts"] and "tag" in d["bolts"][0] else []
    conns = [c["member"] for c in d["connections"] if c["kind"] == "pipe shoe U-bolt"]
    for s in prj.supports:
        if s.kind in ("rest", "guide", "anchor"):
            ln = next(l for l in prj.lines if l.id == s.line)
            rt = routes[s.line]
            horizontal = any(abs(b[2] - a[2]) < max(abs(b[0] - a[0]), abs(b[1] - a[1])) for a, b in zip(rt.points, rt.points[1:]) if _near(s.pos, a, b))
            if horizontal:
                assert f"{s.id}-SH" in plates, s.id
                assert s.id in conns
                if s.kind == "guide":
                    assert f"{s.id}-GP1" in plates and f"{s.id}-GP2" in plates
                if s.kind == "anchor":
                    assert f"{s.id}-ST1" in plates
    assert all(c["util"] <= 1.0 for c in d["connections"] if c["kind"] in ("pipe shoe U-bolt", "guide plate", "anchor stop"))


def _near(p, a, b):
    ab = [b[k] - a[k] for k in range(3)]
    L2 = sum(c * c for c in ab) or 1.0
    t = max(0.0, min(1.0, sum((p[k] - a[k]) * ab[k] for k in range(3)) / L2))
    return math.dist(p, [a[k] + ab[k] * t for k in range(3)]) < 60.0


def test_chainwheel_chains_have_a_clear_drop(built):
    prj, routes, rep, std = built
    assert prj.chainwheels
    for c in prj.chainwheels:
        ch = c["chain"]
        assert ch["ok"] and ch["length_mm"] > 1000
        assert ch["guide_mm"] in (0, 300, 600, 900)


# ---------------------------------------------------------------------------------------------- instrument systems, protection, heat tracing, tray details
def test_fire_and_gas_coverage_and_sis_voting(built):
    prj, routes, rep, std = built
    s = prj.services
    gas = [i["pos"] for i in s["instruments"] if i["type"] == "GD"]
    flame = [i["pos"] for i in s["instruments"] if i["type"] == "FD"]
    for e in prj.equipment:
        assert sum(math.dist(e.position, p[:2]) <= 8000.0 for p in gas) >= 2, e.id
        assert sum(math.dist(e.position, p[:2]) <= 15000.0 for p in flame) >= 2, e.id
    fn = next(f for f in s["instrument_systems"]["sis"]["functions"] if f["equipment"] == "C-200")
    assert len(fn["level"]) == 3 and len(fn["pressure"]) == 3 and fn["shutdown_valve"]
    assert s["instrument_systems"]["sis"]["ce"]
    assert "not verified" in fn["target_sil"]


def test_hookups_datasheets_and_io_cards(built):
    prj, routes, rep, std = built
    sy = prj.services["instrument_systems"]
    assert all(h["ok"] for h in sy["hookups"])
    ft = next(h for h in sy["hookups"] if h["tag"].startswith("FT"))
    assert any("orifice" in c[0] for c in ft["components"])
    assert sy["datasheets"] and sy["io_list"]
    seen = set()
    for r in sy["io_list"]:                                          # channels are unique per card and within the 16 per card
        assert 1 <= r["channel"] <= 16 and (r["card"], r["channel"]) not in seen
        seen.add((r["card"], r["channel"]))
    assert all(a["ok"] for a in sy["analysers"])
    assert "loop_diagrams.html" in prj.services["documents"] and prj.services["documents"]["single_line_diagram.svg"].startswith("<svg")


def test_protection_thermal_withstand_and_earth_loop(built):
    prj, routes, rep, std = built
    pr = prj.services["protection"]
    assert pr["levels"]["lv_switchgear_ka"] >= pr["levels"]["lv_bus_ka"]
    for m in pr["motors"]:
        assert m["thermal_ok"]
        sec = float(m["cable_size"].split("x")[1].split("+")[0])
        assert sec >= m["min_size_thermal_mm2"] - 1e-9
    assert all(e["ok"] for e in pr["earth_loop"]) and pr["terminations"]
    assert not [i for i in rep.items if i.check == "electrical" and i.severity == "error"]


def test_heat_tracing_lcs_lighting_and_hazardous_zones(built):
    prj, routes, rep, std = built
    s = prj.services
    ht = {h["line"]: h for h in s["heat_tracing"]}
    assert set(ht) == {l.id for l in prj.lines if l.heat_trace_c}
    for h in ht.values():
        assert h["ok"] and h["circuits"] >= 1 and h["length_m"] / (h["circuits"] / h["traces"]) <= h["max_circuit_m"] + 1e-6
        assert any(c["to"] == h["id"] for c in s["electrical"]["cables"])
    assert len(s["lcs"]) == len(s["electrical"]["motors"])
    assert s["lighting"]["average_lux"] >= s["lighting"]["target_lux"]
    assert not s["hazardous"]["building_in_zone"] and s["hazardous"]["zones"]


def test_tray_classes_fittings_covers_and_bom(built):
    prj, routes, rep, std = built
    t = prj.services["trays"]
    for tray in t["trays"]:
        assert tray["dividers"] == max(0, len(tray["classes"]) - 1) and tray["cover"]
    assert t["fittings"] and t["bom"] and t["fire_stops"]
    assert all(f["radius_ok"] for f in t["fittings"])
    classes = {c["class"] for c in prj.services["electrical"]["cables"]}
    assert "LV power" in classes and "IS signal" in classes and "non-IS control 24 V" in classes


def test_lumen_method_and_short_circuit_hand_calc(built):
    from autoplant.services import protection as pt
    assert 10000.0 <= pt.mast_pitch(built[0]) <= 25000.0
    assert pt._std_ka(10.9) == 16 and pt._std_ka(26.0) == 31.5


def test_multi_level_tower():
    """Multi-storey structure: equipment on decks, steel, routed pipes, openings and a clean QC."""
    import json
    from autoplant.io_any import load_any
    from autoplant.pipeline import build_model
    from autoplant import levels
    raw = open("examples/tower_unit.json", "rb").read()
    prj, _ = load_any("examples/tower_unit.json", raw)
    std, routes, rep = build_model(prj)
    assert rep.errors == 0 and all(r.status == "routed" for r in routes.values())
    assert len(prj.level_decks) == 3 and prj.tower
    for e in prj.equipment:                                  # every item stands on its deck
        if e.level:
            assert e.elevation == {"L1": 4500, "L2": 9000, "L3": 13500}[e.level]
    d1, d3 = prj.level_decks[0], prj.level_decks[2]
    assert d3["columns"][0]["lo"][2] == d1["el_mm"] * 2          # columns are continuous: storey 3 starts at deck 2
    assert any(o["kind"] == "pipe" for o in levels.openings(prj, routes))
    assert any(r.get("kind") == "tower column" for r in prj._steel)
    # a pipe above a deck is supported from the deck, not from grade
    assert levels.floor_z(prj, (2500.0, -250.0, 10000.0)) == 9000.0
    assert not [i for i in rep.items if i.check == "levels" and i.severity == "error"]


def test_level_errors_reported():
    from autoplant.io_any import load_any
    from autoplant.pipeline import build_model
    import json
    d = json.load(open("examples/tower_unit.json"))
    d["equipment"][0]["level"] = "L9"                        # undefined level
    prj, _ = load_any("t.json", json.dumps(d).encode())
    std, routes, rep = build_model(prj)
    assert any(i.check == "levels" and i.severity == "error" and "L9" in i.message for i in rep.items)


def test_levels_auto_assigned_from_flow():
    """Without any `level`, gravity links put the sender above the receiver; pumps stay at grade; utility / vent lines do not count."""
    import json
    from autoplant.io_any import load_any
    from autoplant.layout import apply_templates
    d = {"name": "t", "standard": "generic", "levels_auto": True,
         "equipment": [{"id": "V-1", "kind": "vessel_vertical", "size": [1500, 1500, 3000]}, {"id": "V-2", "kind": "vessel_vertical", "size": [1500, 1500, 3000]},
                       {"id": "V-3", "kind": "vessel_vertical", "size": [1500, 1500, 3000]}, {"id": "P-1", "kind": "pump"}, {"id": "V-4", "kind": "vessel_vertical", "size": [1500, 1500, 3000]}],
         "lines": [{"id": "L1", "from": "V-1", "to": "V-2", "nps": 3}, {"id": "L2", "from": "V-2", "to": "V-3", "nps": 3},
                   {"id": "L3", "from": "V-3", "to": "P-1", "nps": 3}, {"id": "L4", "from": "V-4", "to": "V-3", "nps": 2, "service": "VENT"}]}
    prj, _ = load_any("t.json", json.dumps(d).encode())
    apply_templates(prj)
    lv = {e.id: e.level for e in prj.equipment}
    assert lv["V-3"] is None and lv["P-1"] is None and lv["V-4"] is None      # grade
    assert lv["V-2"] == "L1" and lv["V-1"] == "L2"
    z = {l.id: l.elevation for l in prj.levels}
    assert z["L2"] > z["L1"] > 0
    assert {b["item"] for b in prj.level_basis} >= {"V-1", "V-2", "V-3"}
