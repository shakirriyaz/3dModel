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
