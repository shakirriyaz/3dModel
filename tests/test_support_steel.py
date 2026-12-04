"""Steel under off-grade supports: every 'needs_steel' support is either carried by clash-free steel or says why not."""
import os
import pytest
from autoplant.io_neutral import load_project
from autoplant.pipeline import build_model
from autoplant import structure, pipework as pw

EX = os.path.join(os.path.dirname(__file__), "..", "examples")


def _ov(a, b):
    return all(a[0][k] < b[1][k] and b[0][k] < a[1][k] for k in range(3))


@pytest.fixture(scope="module")
def built():
    import json
    prj = load_project(f"{EX}/three_units_rack.json") if os.path.exists(f"{EX}/three_units_rack.json") else None
    return (prj,) + build_model(prj)


def test_every_off_grade_support_has_steel_or_a_reason(built):
    prj, std, routes, rep = built
    need = [s for s in prj.supports if s.mounting == "needs_steel"]
    assert need, "example should have off-grade supports"
    for s in need:
        assert s.steel_member or "SUPPORT STEEL NOT PLACED" in s.note, s.id
    frames = {f["id"] for f in prj.support_steel}
    assert all(s.steel_member in frames for s in need if s.steel_member)
    assert any(s.steel_member for s in need)


def test_support_steel_clears_pipes_equipment_and_other_steel(built):
    prj, std, routes, rep = built
    mem = [m for m in structure.members(prj) if m[0].startswith("SS-")]
    assert mem
    for n, lo, hi in mem:
        for e in prj.equipment:
            assert not _ov((lo, hi), e.box()), (n, e.id)
        for ln in prj.lines:
            rt = routes[ln.id]
            rc = prj.dims(ln).rc
            for a, b in zip(rt.points, rt.points[1:]):
                assert not _ov((lo, hi), pw._seg_box(a, b, rc)), (n, ln.id)


def test_support_steel_is_sized_and_scheduled(built):
    prj, std, routes, rep = built
    rows = [r for r in prj._steel if r["kind"] in ("support column", "support beam")]
    assert rows and all(r["section"] != "NONE" for r in rows)
    assert not [i for i in rep.items if i.check == "pipe_clash" and i.severity == "error"]


def test_platforms_are_clash_free_or_replaced_by_chainwheels(built):
    prj, std, routes, rep = built
    assert not [i for i in rep.items if i.check in ("platform_clash", "platform_access")]
    solids = [e.box() for e in prj.equipment] + [(lo, hi) for _, lo, hi in structure.members(prj) if _.startswith("SS-")]
    for p in prj.platforms:
        zone = (tuple(p["deck"][0]), (p["deck"][1][0], p["deck"][1][1], p["deck"][1][2] + std.platform_headroom_mm))
        assert not any(_ov(zone, b) for b in solids), p["id"]
    # every high handwheel is served by a platform or a chainwheel
    assert not [i for i in rep.items if i.check == "valve_operability"]
    served = {(s["line"], tuple(s["pos"])) for p in prj.platforms for s in p["serves"]} | {(c["line"], tuple(c["pos"])) for c in prj.chainwheels}
    assert served or not (prj.platforms or prj.chainwheels)


def test_crowded_unit_places_all_support_steel_including_along_pipe_cantilevers():
    prj = load_project(f"{EX}/stab_unit.json")
    std, routes, rep = build_model(prj)
    need = [s for s in prj.supports if s.mounting == "needs_steel"]
    assert need
    assert all(s.steel_member for s in need), [s.id for s in need if not s.steel_member]
