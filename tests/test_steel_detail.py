"""Base plates, anchor bolts, bracing and bolted connections: hand-calculation checks of the sizing functions and structural completeness of a built model."""
import math
import os
import pytest
from autoplant import steel_detail as sdt, pipework as pw, rack as rackmod, structure, bom
from autoplant.io_neutral import load_project
from autoplant.pipeline import build_model
from autoplant.standards import get_profile

EX = os.path.join(os.path.dirname(__file__), "..", "examples")
STD = get_profile("generic")


def test_bolt_capacities_match_the_textbook_values():
    Fv, Ft = sdt._bolt_cap(20, STD)                 # M20 8.8: As = 245 mm2, fub = 800 MPa, gamma_M2 = 1.25
    assert Fv == pytest.approx(0.6 * 800 * 245 / 1.25)
    assert Ft == pytest.approx(0.9 * 800 * 245 / 1.25)
    assert Fv == pytest.approx(94080, rel=1e-3) and Ft == pytest.approx(141120, rel=1e-3)


def test_shear_bolt_group_is_even_and_carries_the_load():
    for V in (5e3, 90e3, 300e3):
        n, d, u = sdt.shear_bolts(V, STD)
        assert n % 2 == 0 and n >= 2 and u <= 1.0 + 1e-9
        assert n * sdt._bolt_cap(d, STD)[0] >= V - 1e-6


def test_base_plate_bearing_and_thickness_by_hand():
    # N = 400 kN on a HEB 200, no moment: fjd = 0.667 * 1.5 * 25 / 1.5 = 16.675 MPa; plate area >= N / fjd
    bp = sdt.base_plate("HEB 200", 400e3, 0.0, 0.0, STD)
    fjd = 0.667 * 1.5 * 25.0 / 1.5
    assert bp["L"] * bp["B"] >= 400e3 / fjd - 1e-6
    c = max((bp["L"] - 200) / 2, (bp["B"] - 200) / 2)
    p = 400e3 / (bp["L"] * bp["B"])
    t_hand = c * math.sqrt(3 * p * STD.steel_gamma / STD.steel_fy_mpa)
    assert bp["t"] >= max(STD.base_plate_min_thickness_mm, t_hand) - 1e-6
    assert bp["util_bear"] <= 1.0 + 1e-9


def test_base_plate_anchor_bolts_grow_with_the_base_moment():
    light = sdt.base_plate("HEB 160", 50e3, 2e3, 5e6, STD)
    heavy = sdt.base_plate("HEB 160", 50e3, 15e3, 120e6, STD)
    assert heavy["d"] > light["d"] and heavy["util_bolt"] <= 1.0 + 1e-9
    assert heavy["embed"] >= 12 * heavy["d"]


def test_angle_selection_uses_half_length_for_crossed_diagonals():
    full = sdt.angle_for(20e3, 7000.0, STD)
    half = sdt.angle_for(20e3, 7000.0, STD, 0.5)
    assert half[0] is not None and (full[0] is None or sdt.ANGLES[[a[0] for a in sdt.ANGLES].index(half[0])][1] <= sdt.ANGLES[[a[0] for a in sdt.ANGLES].index(full[0])][1])
    name, u, leg = half
    A = next(a for a in sdt.ANGLES if a[0] == name)[1]
    assert 20e3 <= A * 100 * STD.steel_fy_mpa / STD.steel_gamma


@pytest.fixture(scope="module")
def built():
    prj = load_project(f"{EX}/three_units_rack.json")
    return (prj,) + build_model(prj)


def _ov(a, b):
    return all(a[0][k] < b[1][k] and b[0][k] < a[1][k] for k in range(3))


def test_every_column_has_a_base_plate_with_anchor_bolts(built):
    prj, std, routes, rep = built
    d = prj.steel_detail
    plates = {p["id"] for p in d["plates"] if p["kind"] == "base plate"}
    cols = [r["member"] for r in prj._steel if r["kind"] in ("rack column", "support column", "platform column", "stanchion")]
    assert cols and all(f"BP-{m}" in plates for m in cols)
    n_anchor = sum(1 for b in d["bolts"] if b["id"].startswith("AB-"))
    assert n_anchor == sum(b["nb"] for b in d["base_plates"])


def test_rack_is_braced_and_braces_clear_pipes_and_equipment(built):
    prj, std, routes, rep = built
    d = prj.steel_detail
    rack_br = [b for b in d["braces"] if b["kind"] == "rack vertical bracing"]
    assert len(rack_br) >= 4 and len(rack_br) % 2 == 0
    assert all(b["section"] != "NONE" for b in d["braces"])
    for b in d["braces"]:
        n = max(2, int(math.dist(b["a"], b["b"]) / 100))
        for i in range(1, n):
            p = [b["a"][k] + (b["b"][k] - b["a"][k]) * i / n for k in range(3)]
            for e in prj.equipment:
                lo, hi = e.box()
                assert not all(lo[k] < p[k] < hi[k] for k in range(3)), (b["id"], e.id)
            for ln in prj.lines:
                rt = routes[ln.id]
                r = prj.dims(ln).rc
                for a_, b_ in zip(rt.points, rt.points[1:]):
                    lo, hi = pw._seg_box(a_, b_, r)
                    assert not all(lo[k] < p[k] < hi[k] for k in range(3)), (b["id"], ln.id)


def test_connections_are_all_within_capacity_and_scheduled(built):
    prj, std, routes, rep = built
    cons = prj.steel_detail["connections"]
    assert {c["kind"] for c in cons} >= {"base plate", "beam end plate", "brace gusset", "stringer cleat"}
    assert all(c["util"] <= 1.0 + 1e-9 for c in cons)
    assert not [i for i in rep.items if i.check == "steel_detail" and i.severity == "error"]


def test_bom_carries_the_detail_steel(built):
    prj, std, routes, rep = built
    rows = bom.build_mto(prj, routes)
    codes = {r["code"] for r in rows}
    assert any(c.startswith("BOLT-M") for c in codes) and "PLATE-S275" in codes and any(c.startswith("BRACE-") for c in codes)
    bolts = sum(r["qty"] for r in rows if r["code"].startswith("BOLT-M"))
    assert bolts == len(prj.steel_detail["bolts"])


# ------------------------------------------------------------------ selectable governing code (EN 1993 default, AISC 360 option)
from autoplant.design import codes as cd, steel as sdsn
AISC = STD.model_copy(update={"steel_code": "AISC360"})


def test_default_code_is_en1993_and_unknown_codes_are_refused():
    assert STD.steel_code == "EN1993" and cd.code(STD) == "EN1993"
    with pytest.raises(ValueError):
        cd.code(STD.model_copy(update={"steel_code": "BS5950"}))
    prj = load_project(f"{EX}/three_units_rack.json")
    prj.steel_code = "BS5950"
    with pytest.raises(ValueError):
        build_model(prj)


def test_aisc_bolt_resistances_by_hand():
    Ab = math.pi * 20 ** 2 / 4
    Fv, Ft = cd.bolt_resistance(20, 245.0, AISC)
    assert Fv == pytest.approx(0.75 * 372 * Ab) and Ft == pytest.approx(0.75 * 620 * Ab)
    Fva, Fta = cd.bolt_resistance(20, 245.0, AISC, anchor=True)
    assert Fva == pytest.approx(0.75 * 0.45 * 400 * Ab) and Fta == pytest.approx(0.75 * 0.75 * 400 * Ab)
    assert cd.bolt_interaction(Fv, 0.0, Fv, Ft, AISC) == pytest.approx(1.0)
    assert cd.bolt_interaction(Fv / math.sqrt(2), Ft / math.sqrt(2), Fv, Ft, AISC) == pytest.approx(1.0)


def test_aisc_column_curve_and_interaction_by_hand():
    assert cd.chi(1.0, AISC) == pytest.approx(0.658)                      # Fy/Fe = 1  ->  0.658^1
    assert cd.chi(2.0, AISC) == pytest.approx(0.877 / 4.0)                # Fy/Fe = 4 > 2.25 -> 0.877 Fe
    A, W = 10000.0, 500e3
    fd = 0.9 * 275.0
    pr = 600e3 / (cd.chi(0.5, AISC) * A * fd)
    mr = 20e6 / (W * fd)
    assert pr >= 0.2
    assert cd.column_utilisation(600e3, 20e6, A, W, 0.5, AISC) == pytest.approx(pr + 8 / 9 * mr)
    light = cd.column_utilisation(60e3, 20e6, A, W, 0.5, AISC)
    assert light == pytest.approx(60e3 / (2 * cd.chi(0.5, AISC) * A * fd) + 20e6 / (W * fd))


def test_aisc_base_plate_bearing_and_thickness_by_hand():
    assert cd.bearing_strength(AISC) == pytest.approx(0.65 * 0.85 * 25.0)
    assert cd.bearing_strength(STD) == pytest.approx(0.667 * 1.5 * 25 / 1.5)
    bp = sdt.base_plate("HEB 200", 400e3, 0.0, 0.0, AISC)
    assert bp["L"] * bp["B"] >= 400e3 / (0.65 * 0.85 * 25.0) - 1e-6
    c = max((bp["L"] - 200) / 2, (bp["B"] - 200) / 2)
    p = 400e3 / (bp["L"] * bp["B"])
    assert bp["t"] >= max(AISC.base_plate_min_thickness_mm, c * math.sqrt(2 * p / (0.9 * 275))) - 1e-6


def test_the_two_codes_size_heavy_members_differently_and_en_default_is_unchanged():
    # EN: N / (chi A fd) + M / (W fd), fd = 275 / 1.1 ; reproduce one column by hand
    en = sdsn.design_column(900e3, 30e3, 4000.0, 2.0, STD)
    ai = sdsn.design_column(900e3, 30e3, 4000.0, 2.0, AISC)
    assert en[0] and ai[0]
    A, I, W, h = sdsn.HEB[en[0]]
    iz = math.sqrt(sdsn.HEB_IZ[en[0]] * 1e4 / (A * 1e2))
    lam = (2.0 * 4000.0 / iz) / (math.pi * math.sqrt(210000.0 / 275.0))
    M = 30e3 * 4000.0 + 900e3 * 50.0
    Nt = 900e3 + sdsn.mass_per_m(en[0]) * 9.81 * 4000.0 / 1000.0
    ph = 0.5 * (1 + 0.34 * (lam - 0.2) + lam * lam)
    chi_en = min(1.0, 1.0 / (ph + math.sqrt(max(ph * ph - lam * lam, 0.0))))
    assert en[1] == pytest.approx(Nt / (chi_en * A * 1e2 * 250.0) + M / (W * 1e3 * 250.0))
    assert sdsn.mass_per_m(ai[0]) != sdsn.mass_per_m(en[0]) or ai[1] != en[1]


def test_a_built_model_follows_the_selected_code():
    out = {}
    for code_ in ("EN1993", "AISC360"):
        prj = load_project(f"{EX}/three_units_rack.json")
        prj.steel_code = code_
        std, routes, rep = build_model(prj)
        assert std.steel_code == code_
        assert any(i.check == "steel_design" and ("EN 1993" in i.message if code_ == "EN1993" else "AISC 360" in i.message) for i in rep.items)
        out[code_] = prj
    en, ai = out["EN1993"].steel_detail["connections"], out["AISC360"].steel_detail["connections"]
    assert en and ai and all(c["util"] <= 1.0 + 1e-9 for c in en + ai)
    key = lambda cs: [(c["member"], c["bolts"], c["util"]) for c in cs]
    assert key(en) != key(ai)                                             # different resistances -> different bolt groups / utilisations
