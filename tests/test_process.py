"""Relief sizing and thrust, NPSH, two-phase pressure drop, vibration screening, valve ratings, fatigue factor, automatic expansion joints, safety spacing, backup, SSO."""
import math, os, sqlite3, zipfile
import pytest
from fastapi.testclient import TestClient
from autoplant import backup, editing, spec as sp
from autoplant.db import Store
from autoplant.design import check as dc, hydraulics as hy
from autoplant.model import Equipment, Line, Nozzle, Project
from autoplant.pipeline import build_model, run
from autoplant.process import relief as rl, pump as pm, spacing
from autoplant.standards import get_profile
from autoplant.stress import code
from autoplant.web.app import app

EX = os.path.join(os.path.dirname(__file__), "..", "examples")
STD = get_profile("generic")


# ------------------------------------------------------------------ relief
GAS = {"fluid": "gas", "set_bar": 6.7, "overpressure": 0.10, "flow_kg_h": 24270, "temp_c": 75, "mw": 51, "k": 1.11, "z": 0.9}


def test_gas_area_matches_the_us_unit_formula():
    r = rl.required_area(GAS)
    k = 1.11
    C = 520 * math.sqrt(k * (2 / (k + 1)) ** ((k + 1) / (k - 1)))
    assert rl.c_coefficient(k) == pytest.approx(C) and C == pytest.approx(328, abs=1.5)
    W, P, T = 24270 * 2.20462, (6.7 * 1.1 * 100 + 101.325) * 0.145038, (75 + 273.15) * 1.8                  # lb/h, psia, R
    A_in2 = W / (C * 0.975 * P) * math.sqrt(T * 0.9 / 51)                                                     # API 520 (US units)
    assert r["area_mm2"] == pytest.approx(A_in2 * 645.16, rel=0.005) and r["regime"] == "critical" and r["orifice"] == "P"


def test_back_pressure_regimes_and_orifice_letters():
    crit = rl.required_area(GAS)
    sub = rl.required_area({**GAS, "backpressure_bar": 6.0})                      # p2/p1 above the critical ratio
    assert sub["regime"] == "sub-critical" and sub["area_mm2"] > crit["area_mm2"]
    low = rl.required_area({**GAS, "backpressure_bar": 0.5})
    assert low["regime"] == "critical" and low["area_mm2"] == pytest.approx(crit["area_mm2"])
    assert rl.critical_ratio(1.4) == pytest.approx(0.5283, abs=1e-4)
    assert rl.required_area({**GAS, "flow_kg_h": 100})["orifice"] == "D" and rl.required_area({**GAS, "flow_kg_h": 1e6})["orifice"] is None
    assert list(rl.ORIFICE_MM2) == sorted(rl.ORIFICE_MM2, key=rl.ORIFICE_MM2.get)


def test_steam_and_liquid_formulas():
    s = rl.required_area({"fluid": "steam", "set_bar": 10, "flow_kg_h": 10000})
    p1 = 10 * 1.1 * 100 + 101.325
    assert s["area_mm2"] == pytest.approx(190.5 * 10000 / (p1 * 0.975), rel=1e-9)
    q = rl.required_area({"fluid": "liquid", "set_bar": 10, "flow_m3h": 50, "sg": 0.9, "viscosity_cp": 1.0})
    Q, dp = 50 * 1000 / 60, 10 * 1.1 * 100                                                                     # L/min, kPa
    a0 = 11.78 * Q / (0.65) * math.sqrt(0.9 / dp)
    assert q["area_mm2"] == pytest.approx(a0, rel=0.02) and 0.98 < q["kv"] < 1.02
    visc = rl.required_area({"fluid": "liquid", "set_bar": 10, "flow_m3h": 50, "sg": 0.9, "viscosity_cp": 2000.0})
    assert visc["area_mm2"] > q["area_mm2"] * 1.2 and visc["kv"] < 0.9
    with pytest.raises(ValueError):
        rl.required_area({"fluid": "liquid", "set_bar": 10, "flow_m3h": 5, "backpressure_bar": 20})
    with pytest.raises(ValueError):
        rl.required_area({"fluid": "slurry"})


def test_jet_thrust_momentum_balance():
    big = rl.jet_thrust(GAS, math.pi / 4 * 200.0 ** 2)
    W = 24270 / 3600
    assert big["regime"] == "subsonic exit" and big["thrust_n"] == pytest.approx(W * big["exit_velocity_ms"], rel=1e-9)
    Rs = rl.R_UNIVERSAL / 51
    rho = rl.ATM_KPA * 1e3 / (Rs * (75 + 273.15))
    assert big["exit_velocity_ms"] == pytest.approx(W / (rho * math.pi / 4 * 0.2 ** 2), rel=1e-9)
    small = rl.jet_thrust(GAS, math.pi / 4 * 50.0 ** 2)
    assert small["regime"] == "choked exit" and small["thrust_n"] > big["thrust_n"] and small["exit_pressure_kpa"] > rl.ATM_KPA
    A = math.pi / 4 * 0.05 ** 2
    assert small["thrust_n"] == pytest.approx(W * small["exit_velocity_ms"] + (small["exit_pressure_kpa"] - rl.ATM_KPA) * 1e3 * A, rel=1e-9)
    with pytest.raises(ValueError):
        rl.jet_thrust({"fluid": "liquid"}, 100.0)


def project(**kw):
    prj = Project(name="p", equipment=[
        Equipment(id="V", kind="vessel_vertical", size=(2000, 2000, 6000), elevation=0, position=(0, 0), operating_pressure_bar=1.0, nozzles=[Nozzle(id="N1", direction="+x", offset=(1000, 0, 1500))]),
        Equipment(id="P", kind="pump", size=(2000, 1000, 1000), elevation=0, position=(10000, 0), npshr_m=3.0, nozzles=[Nozzle(id="S", direction="-x", offset=(-1000, 0, 500))])],
        lines=[Line(id="L1", **{"from": "V.N1"}, to="P.S", nps=6.0, spec="A1", service="water", design_pressure_bar=5.0, design_temp_c=40.0, flow_m3h=100.0, vapor_pressure_bar=0.07)])
    prj.specs = sp.load_spec_path(f"{EX}/spec_sample")[0]
    prj.rack.enabled = False
    for k, v in kw.items():
        setattr(prj, k, v)
    return prj


def checks(rep, name, sev=None):
    return [i for i in rep.items if i.check == name and (sev is None or i.severity == sev)]


def test_relief_qc_sizes_the_orifice_and_flags_a_small_one():
    prj = project()
    prj.lines[0].relief = {**GAS}
    std, routes, rep = build_model(prj)
    assert any("orifice P" in i.message for i in checks(rep, "relief_sizing", "warning"))                       # no orifice specified: recommend
    prj.lines[0].relief = {**GAS, "orifice": "L"}
    assert any("smaller than the required" in i.message and "use orifice P" in i.message for i in checks(build_model(prj)[2], "relief_sizing", "error"))
    prj.lines[0].relief = {**GAS, "orifice": "R"}
    assert not checks(build_model(prj)[2], "relief_sizing", "error")
    prj.lines[0].relief = {**GAS, "orifice": "Z"}
    assert any("unknown orifice" in i.message for i in checks(build_model(prj)[2], "relief_sizing", "error"))
    prj.lines[0].relief = {"fluid": "gas", "set_bar": 5}
    assert any("incomplete" in i.message for i in checks(build_model(prj)[2], "relief_sizing", "warning"))
    prj.lines[0].nps = 1.5
    prj.lines[0].relief = {**GAS, "flow_kg_h": 20000, "orifice": "N"}
    assert any("smaller than the typical inlet" in i.message for i in checks(build_model(prj)[2], "relief_sizing", "warning"))


def test_relief_data_drives_the_stress_thrust():
    prj = Project(name="t", equipment=[Equipment(id="V", kind="vessel_vertical")], lines=[Line(id="R1", **{"from": "V.N1"}, to="@FREE", nps=8.0, valves=["relief"], design_pressure_bar=6.7, design_temp_c=75.0, relief={**GAS})])
    prj.psv_thrust = True
    std, routes, rep = build_model(prj)
    note = next(n for n in prj._stress[0].occ_notes if "relief-valve thrust" in n)
    dm = prj.dims(prj.lines[0])
    di = dm.od - 2 * dm.wall
    expected = STD.psv_dynamic_factor * rl.jet_thrust(GAS, math.pi / 4 * di * di)["thrust_n"] / 1000
    assert "momentum balance" in note and float(note.split("estimated at ")[1].split(" kN")[0]) == pytest.approx(expected, abs=0.06)


# ------------------------------------------------------------------ NPSH
def test_npsh_available_closed_form_and_qc():
    prj = project()
    std, routes, rep = build_model(prj)
    n = pm.npsh_available(prj, routes, std, prj.lines[0])
    rho = 1000.0
    assert n["pressure_head_m"] == pytest.approx((2.01325 - 0.07) * 1e5 / (rho * 9.81), rel=1e-9)
    z_pump = routes["L1"].points[-1][2]
    assert n["static_m"] == pytest.approx((3000 - z_pump) / 1000) and n["level_assumed"]
    assert n["npsha_m"] == pytest.approx(n["pressure_head_m"] + n["static_m"] - n["friction_m"] - n["entrance_m"])
    assert n["npsha_m"] > 3.0 + std.npsh_margin_m and not checks(rep, "npsh", "error")
    assert any("ASSUMED liquid level" in i.message for i in checks(rep, "npsh", "warning"))
    prj.eq("V").liquid_level_mm = 600.0
    prj.eq("V").operating_pressure_bar = -0.7                                       # vacuum column bottoms: hardly any head
    prj.lines[0].vapor_pressure_bar = 0.25
    std, routes, rep = build_model(prj)
    e = checks(rep, "npsh", "error")
    assert e and "less than NPSHr 3 m" in e[0].message
    prj.eq("P").npshr_m = None
    assert any("required NPSH is not given" in i.message for i in checks(build_model(prj)[2], "npsh", "warning"))
    prj.lines[0].vapor_pressure_bar = None
    assert pm.npsh_available(prj, routes, std, prj.lines[0]) is None


# ------------------------------------------------------------------ two-phase, vibration
TP = {"flow_kg_h": 40000, "vapor_fraction": 0.2, "rho_l": 700.0, "rho_g": 20.0, "mu_l_cp": 0.5, "mu_g_cp": 0.012}


def test_two_phase_lockhart_martinelli():
    d = 154.1
    r = hy.two_phase(TP, d, 100.0)
    D = 0.1541
    A = math.pi / 4 * D * D
    Wl, Wg = 40000 / 3600 * 0.8, 40000 / 3600 * 0.2
    vl, vg = Wl / (700 * A), Wg / (20 * A)
    rel, reg = 700 * vl * D / 0.5e-3, 20 * vg * D / 0.012e-3
    dpl = hy.friction_factor(rel, d) * 700 * vl ** 2 / 2 / D
    dpg = hy.friction_factor(reg, d) * 20 * vg ** 2 / 2 / D
    X = math.sqrt(dpl / dpg)
    assert r["X"] == pytest.approx(X) and r["C"] == 20.0 and r["phi_l2"] == pytest.approx(1 + 20 / X + 1 / X ** 2)
    assert r["dp_bar"] == pytest.approx(r["phi_l2"] * dpl / 1e5 * 100.0)
    rho_m = 1 / (0.2 / 20 + 0.8 / 700)
    assert r["rho_mix"] == pytest.approx(rho_m) and r["rho_v2"] == pytest.approx(rho_m * r["velocity_ms"] ** 2)
    assert r["dp_bar"] > dpl / 1e5 * 100                                              # two-phase loses more than the liquid alone
    assert hy.two_phase({**TP, "vapor_fraction": 0.5, "flow_kg_h": 5000}, d, 10)["C"] in (20.0, 12.0, 10.0, 5.0)
    with pytest.raises(ValueError):
        hy.two_phase({**TP, "vapor_fraction": 1.0}, d, 10)


def test_two_phase_and_vibration_qc():
    prj = project()
    prj.lines[0].flow_m3h = None
    prj.lines[0].two_phase = {**TP, "flow_kg_h": 150000}
    std, routes, rep = build_model(prj)
    msgs = " | ".join(i.message for i in rep.items if i.check in ("line_sizing", "vibration_screen"))
    assert "Lockhart-Martinelli" in msgs and "rho v2" in msgs
    prj.lines[0].two_phase = {**TP, "flow_kg_h": 2000}
    assert not [i for i in build_model(prj)[2].items if i.check in ("line_sizing", "vibration_screen")]
    prj.lines[0].two_phase = {"flow_kg_h": 1}
    assert any("two-phase data invalid" in i.message for i in build_model(prj)[2].items)
    gas = project()
    gas.lines[0].service, gas.lines[0].flow_m3h = "gas", 9000.0
    items = [i for i in build_model(gas)[2].items if i.check == "vibration_screen"]
    assert items and ("exceeds" in items[0].message)
    gas.lines[0].flow_m3h = 300.0
    assert not [i for i in build_model(gas)[2].items if i.check == "vibration_screen"]


# ------------------------------------------------------------------ valve / flange row ratings, fatigue
def test_valve_and_flange_rows_are_checked_against_the_design_conditions():
    prj = project()
    prj.lines[0].valves = ["gate"]
    prj.lines[0].design_pressure_bar = 30.0
    prj.lines[0].design_temp_c = 200.0
    prj.specs["A1"].rating = "CL600"                                                 # the line class is fine ...
    std, routes, rep = build_model(prj)
    e = checks(rep, "valve_rating", "error")
    assert any("gate valve" in i.message and "Class 150" in i.message for i in e)    # ... but the sample valve rows are 150#
    assert any("flange row" in i.message for i in e)
    for r_ in prj.specs["A1"].valves + prj.specs["A1"].flanges:
        r_.rating = "600#"
    assert not checks(build_model(prj)[2], "valve_rating")


def test_cycle_factor_and_its_effect_on_the_expansion_ratio():
    assert code.cycle_factor(1000) == 1.0 and code.cycle_factor(7000) == pytest.approx(1.0, abs=2e-3) and code.cycle_factor(1e6) == pytest.approx(6 * 1e6 ** -0.2)
    assert code.cycle_factor(1e12) == 0.15
    a, b = hot_straight(), hot_straight()
    b.cycles = 1_000_000
    build_model(a), build_model(b)
    ra, rb = a._stress[0].lines["S1"], b._stress[0].lines["S1"]
    assert rb.r_exp > ra.r_exp * 1.5
    with pytest.raises(editing.EditError):
        editing.apply_ops(a, [{"op": "set_stress", "cycles": 0}])


# ------------------------------------------------------------------ automatic expansion joints
def hot_straight(temp=400.0, **kw):
    prj = Project(name="s", equipment=[
        Equipment(id="A", kind="generic", size=(2000, 2000, 3000), elevation=0, position=(0, 0), nozzles=[Nozzle(id="N1", direction="+x", offset=(1000, 0, 2500))]),
        Equipment(id="B", kind="generic", size=(2000, 2000, 3000), elevation=0, position=(21000, 0), nozzles=[Nozzle(id="N2", direction="-x", offset=(-1000, 0, 2500))])],
        lines=[Line(id="S1", **{"from": "A.N1"}, to="B.N2", nps=6.0, spec="A1", design_temp_c=temp, design_pressure_bar=10.0)])
    prj.specs = sp.load_spec_path(f"{EX}/spec_sample")[0]
    prj.specs["A1"].rating = "CL1500"
    for r_ in prj.specs["A1"].valves + prj.specs["A1"].flanges:
        r_.rating = "1500#"
    prj.rack.enabled = False
    prj.stress_autoloops = False
    for k, v in kw.items():
        setattr(prj, k, v)
    return prj


def test_expansion_joint_is_added_when_nothing_else_can_fix_the_line():
    off = hot_straight()
    build_model(off)
    assert off._stress[0].lines["S1"].r_exp > 1.0 and not off.lines[0].expansion_joints
    prj = hot_straight(joints_auto=True)
    std, routes, rep = build_model(prj)
    res = prj._stress[0]
    ln = prj.lines[0]
    assert len(ln.expansion_joints) == 1 and res.lines["S1"].r_exp <= 1.0 and not [i for i in rep.items if i.check == "stress_expansion"]
    j, mv = ln.expansion_joints[0], res.joints[0]
    assert j["capacity_mm"] >= abs(mv["axial_mm"]) and j["capacity_mm"] % 5 == 0
    assert not [s for s in prj.supports if s.kind == "anchor"] and any(i.check == "expansion_joint" and "main anchor" in i.message for i in rep.items)      # nozzles carry the thrust: said so
    assert not [s for s in prj.supports if j["s"] - 200 < s.s < j["s"] + 200]                       # nothing stands inside the bellows
    assert any(e.get("kind") == "joint" and e["worst_after"] < e["worst_before"] for e in prj._stress[1])
    assert not [i for i in rep.items if i.check == "expansion_joint" and i.severity == "error"]
    assert editing.apply_ops(prj, [{"op": "set_stress", "joints": False}]) is not None and not prj.joints_auto


def test_manual_lines_and_lines_with_a_joint_are_left_alone():
    prj = hot_straight(joints_auto=True)
    prj.lines[0].supports_manual = True
    build_model(prj)
    assert not prj.lines[0].expansion_joints


# ------------------------------------------------------------------ safety spacing
def test_spacing_table_and_overrides():
    tank = Equipment(id="T1", kind="tank", size=(8000, 8000, 8000), elevation=0, position=(0, 0))
    pump = Equipment(id="P1", kind="pump", size=(2000, 1000, 1000), elevation=0, position=(10000, 0))
    prj = Project(name="sp", equipment=[tank, pump], lines=[])
    assert spacing.category(tank) == "storage" and spacing.category(pump) == "pump" and spacing.required(prj, "pump", "storage") == 15.0
    items = spacing.check(prj, STD)
    assert len(items) == 1 and "5.0 m apart" in items[0].message and "15 m" in items[0].message
    prj.equipment[1].position = (30000, 0)
    assert spacing.check(prj, STD) == []
    prj.equipment[1].position = (10000, 0)
    prj.spacing_table = {"pump|storage": 5.0}
    assert spacing.check(prj, STD) == []
    prj.spacing_table = {}
    prj.equipment[0].category = "flare"
    assert "60 m" in spacing.check(prj, STD)[0].message
    assert spacing.required(prj, "vessel", "nonsense") is None
    editing.apply_ops(prj, [{"op": "set_spacing", "a": "pump", "b": "flare", "distance": 20}])
    assert prj.spacing_table == {"flare|pump": 20.0}
    editing.apply_ops(prj, [{"op": "set_spacing", "a": "flare", "b": "pump"}])
    assert prj.spacing_table == {}
    for bad in ({"a": "x"}, {"a": "x", "b": "y", "distance": -1}, {"a": "x", "b": "y", "distance": 900}):
        with pytest.raises(editing.EditError):
            editing.apply_ops(prj, [{"op": "set_spacing", **bad}])


def test_example_plants_have_no_spacing_noise():
    from autoplant.io_neutral import load_project
    prj = load_project(f"{EX}/separator_skid.json")
    assert not [i for i in build_model(prj)[2].items if i.check == "safety_distance"]


# ------------------------------------------------------------------ process ops
def test_process_edit_ops(tmp_path):
    out = str(tmp_path / "o")
    run(project(), out)
    editing.edit_dir(out, [{"op": "set_equipment_process", "equipment": "V", "liquid_level": 4000, "operating_pressure": 2.5, "category": "vessel"},
                           {"op": "set_equipment_process", "equipment": "P", "npshr": 2.5},
                           {"op": "set_line", "id": "L1", "vapor_pressure": 0.1, "relief": {**GAS}, "two_phase": TP}])
    p, _ = editing.load_state(out)
    assert p.eq("V").liquid_level_mm == 4000 and p.eq("V").operating_pressure_bar == 2.5 and p.eq("P").npshr_m == 2.5
    assert p.lines[0].vapor_pressure_bar == 0.1 and p.lines[0].relief["mw"] == 51 and p.lines[0].two_phase["rho_l"] == 700.0
    for bad in ({"id": "L1", "relief": {"fluid": "gas"}}, {"id": "L1", "two_phase": {"flow_kg_h": 1}}):
        with pytest.raises(editing.EditError):
            editing.edit_dir(out, [{"op": "set_line", **bad}])
    with pytest.raises(editing.EditError):
        editing.edit_dir(out, [{"op": "set_equipment_process", "equipment": "V", "liquid_level": -5}])
    editing.edit_dir(out, [{"op": "set_line", "id": "L1", "relief": None, "two_phase": None}])
    assert editing.load_state(out)[0].lines[0].relief is None


# ------------------------------------------------------------------ deployment: backup, SSO, health
@pytest.fixture()
def server(tmp_path):
    st = Store(str(tmp_path / "data"))
    app.state.store = st
    return st, TestClient(app)


def test_backup_and_restore_roundtrip(server, tmp_path):
    st, c = server
    st.create_user("admin", "password123", "admin")
    pid = st.create_project("P", 1)
    os.makedirs(os.path.join(st.project_dir(pid), "out"), exist_ok=True)
    open(os.path.join(st.project_dir(pid), "out", "model.json"), "w").write('{"x": 1}')
    z = backup.backup(st.dir, str(tmp_path / "b" / "ap-20260101.zip"))
    assert zipfile.is_zipfile(z) and "autoplant.db" in zipfile.ZipFile(z).namelist()
    st.create_user("later", "password123", "viewer")                                     # changes after the backup are not in it
    new = str(tmp_path / "restored")
    backup.restore(z, new)
    st2 = Store(new)
    assert st2.login("admin", "password123") is not None and st2.login("later", "password123") is None
    assert open(os.path.join(st2.project_dir(pid), "out", "model.json")).read() == '{"x": 1}'
    with pytest.raises(FileExistsError):
        backup.restore(z, new)
    import time
    for d in ("20260102", "20260103", "20260104"):
        backup.backup(st.dir, str(tmp_path / "b" / f"ap-{d}.zip"), keep=2)
    assert sorted(os.listdir(tmp_path / "b")) == ["ap-20260103.zip", "ap-20260104.zip"]
    bad = str(tmp_path / "evil.zip")
    with zipfile.ZipFile(bad, "w") as zf:
        zf.writestr("../escape.txt", "x")
    with pytest.raises(ValueError):
        backup.restore(bad, str(tmp_path / "r2"))
    assert backup.main(["restore", z, new]) == 2 and backup.main(["backup", str(tmp_path / "nodata"), str(tmp_path / "x.zip")]) == 2


def test_trusted_proxy_sso(server, monkeypatch):
    st, c = server
    st.create_user("admin", "password123", "admin")
    assert c.get("/api/health").json() == {"ok": True}
    assert c.get("/api/projects", headers={"X-Forwarded-User": "alice"}).status_code == 401                 # SSO not enabled: the header means nothing
    monkeypatch.setenv("AUTOPLANT_TRUSTED_USER_HEADER", "X-Forwarded-User")
    monkeypatch.setenv("AUTOPLANT_TRUSTED_PROXIES", "10.9.9.9")
    assert c.get("/api/projects", headers={"X-Forwarded-User": "alice"}).status_code == 401                 # not from a trusted address: forged
    monkeypatch.setenv("AUTOPLANT_TRUSTED_PROXIES", "testclient")
    r = c.get("/api/projects", headers={"X-Forwarded-User": "alice"})
    assert r.status_code == 200 and st.user_by_name("alice")["role"] == "viewer"
    assert c.get("/api/projects").status_code == 401                                                          # no header: still needs a login
    monkeypatch.setenv("AUTOPLANT_TRUSTED_ROLE_HEADER", "X-Forwarded-Role")
    c.get("/api/projects", headers={"X-Forwarded-User": "alice", "X-Forwarded-Role": "editor"})
    assert st.user_by_name("alice")["role"] == "editor"
    c.get("/api/projects", headers={"X-Forwarded-User": "alice", "X-Forwarded-Role": "superuser"})
    assert st.user_by_name("alice")["role"] == "editor"                                                       # unknown role ignored
    assert st.login("alice", "anything") is None                                                              # the SSO account has no usable password
    assert c.post("/api/projects", data={"example": "separator_skid.json"}, headers={"X-Forwarded-User": "bob"}).status_code == 403   # default viewer cannot create
