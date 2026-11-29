"""Response-spectrum analysis: eigen-solver against beam theory, participation, combination, integration with snubbers and QC."""
import json, math
import numpy as np
import pytest
from autoplant import editing
from autoplant.io_neutral import load_project
from autoplant.model import Support
from autoplant.pipeline import build_model, run
from autoplant.standards import get_profile
from autoplant.stress import analysis, modal, solver as S
from test_dynamic import riser_project, EX
from autoplant import spec as sp

D, T, E, L, W = 114.3, 6.0, 200000.0, 3000.0, 0.4          # mm, mm, MPa, mm, N/mm
A = math.pi / 4 * (D * D - (D - 2 * T) ** 2)
I = math.pi / 64 * (D ** 4 - (D - 2 * T) ** 4)


def cantilever(n=24):
    nodes = [(L * i / n, 0.0, 0.0) for i in range(n + 1)]
    return S.Frame(nodes, [S.Elem(i, i + 1, E, A, I, 0.3, 1.0, W, 0.0) for i in range(n)], [S.Restraint(0, (True,) * 6)])


def flat(g=1.0, zpa=None):
    fn = modal.spectrum_fn([(0.1, g), (200.0, g)])
    fn.zpa = g if zpa is None else zpa
    return fn


def test_cantilever_frequencies_match_beam_theory():
    r = modal.response_spectrum(cantilever(), flat(), cutoff_hz=400.0)
    mu = W / 9810.0
    f1 = 1.875104 ** 2 / (2 * math.pi) * math.sqrt(E * I / (mu * L ** 4))
    f2 = 4.694091 ** 2 / (2 * math.pi) * math.sqrt(E * I / (mu * L ** 4))
    fs = sorted(r["freqs"])
    assert fs[0] == pytest.approx(f1, rel=0.01) and fs[1] == pytest.approx(f1, rel=0.01)           # y and z bending are degenerate
    assert fs[2] == pytest.approx(f2, rel=0.02)


def test_first_mode_effective_mass_and_base_shear():
    r = modal.response_spectrum(cantilever(), flat(1.0, zpa=0.0), cutoff_hz=20.0)                  # first bending mode only, no missing-mass term
    assert r["n_modes"] == 2
    assert r["fractions"][1] == pytest.approx(0.613, abs=0.01)                                   # known: 61.3 % of the mass in a cantilever's first mode
    M_w = W * L                                                                                  # total weight (N)
    # base shear in Y = effective mass x Sa  ->  0.613 x W L x 1 g (the Z-direction response does not load Y)
    V = r["react"][0][1]
    assert V == pytest.approx(0.6136 * M_w, rel=0.02)


def test_missing_mass_restores_the_rigid_response_at_high_frequency():
    # the axial modes lie far above the cut-off: the axial base reaction is the rigid (ZPA) response of the free mass = ZPA x weight
    r = modal.response_spectrum(cantilever(), flat(0.5, zpa=0.5), cutoff_hz=100.0)
    assert r["missing_mass"]
    free_weight = W * L * (1 - 1 / 48)                      # the half element at the clamped node moves with the ground
    assert r["react"][0][0] == pytest.approx(0.5 * free_weight, rel=0.01)


def test_response_scales_linearly_with_the_spectrum():
    a = modal.response_spectrum(cantilever(), flat(0.3), cutoff_hz=100.0)
    b = modal.response_spectrum(cantilever(), flat(0.6), cutoff_hz=100.0)
    assert np.allclose(b["elem_q"], 2 * a["elem_q"], rtol=1e-6) and np.allclose(b["react"], 2 * a["react"], rtol=1e-6)


def test_cqc_correlation_properties():
    w = 2 * math.pi * np.array([5.0, 5.2, 12.0, 40.0])
    rho = modal.cqc_matrix(w, 0.05)
    assert np.allclose(np.diag(rho), 1.0) and np.allclose(rho, rho.T)
    assert rho[0, 1] > 0.5                        # closely spaced modes are strongly correlated
    assert rho[0, 3] < 0.01 and (rho >= 0).all() and (rho <= 1.0 + 1e-9).all()
    r1 = modal.response_spectrum(cantilever(), flat(), comb="srss", cutoff_hz=100.0)
    r2 = modal.response_spectrum(cantilever(), flat(), comb="cqc", cutoff_hz=100.0)
    assert np.isfinite(r1["react"]).all() and np.isfinite(r2["react"]).all()


def test_spectrum_interpolation():
    fn = modal.spectrum_fn([(1.0, 1.0), (10.0, 0.1)])
    assert fn(1.0) == pytest.approx(1.0) and fn(10.0) == pytest.approx(0.1) and fn(100.0) == pytest.approx(0.1) and fn(0.1) == pytest.approx(1.0)
    assert 0.1 < fn(3.0) < 1.0 and fn.zpa == pytest.approx(0.1)
    g = modal.builtin_points(0.5)
    assert g[-1][1] == pytest.approx(0.5) and max(a for _, a in g) == pytest.approx(0.5 * 2.5)


# ------------------------------------------------------------------ integration
def rs_project(**kw):
    return riser_project(response_spectrum=True, seismic_g=0.4, snubbers_auto=False, **kw)


def test_rs_replaces_static_seismic_and_reports_modal_data():
    prj = rs_project()
    std, routes, rep = build_model(prj)
    res = prj._stress[0]
    assert res.occ_enabled and res.modal and res.modal[0]["freqs"] == sorted(res.modal[0]["freqs"])
    assert res.lines["S1"].worst_occ[2] == "RESPONSE SPECTRUM" and res.lines["S1"].r_occ > 0
    assert any(i.check == "stress_occasional" and "response spectrum" in i.message for i in rep.items)


def test_user_spectrum_scales_the_spectral_stress_part():
    r = {}
    for k in (4.0, 8.0, 12.0):
        prj = rs_project()
        prj.rs_spectrum = [[f, a * k] for f, a in modal.builtin_points(0.2)]
        build_model(prj)
        r[k] = prj._stress[0].lines["S1"].r_occ
    assert r[12.0] - r[8.0] == pytest.approx(r[8.0] - r[4.0], rel=0.05) and r[8.0] > r[4.0]


def test_a_snubber_stiffens_the_network_and_cuts_the_spectral_stress():
    prj = rs_project()
    std, routes, rep = build_model(prj)
    base = prj._stress[0]
    sup_mid = next(s for s in prj.supports if s.kind in ("rest", "guide", "spring") and 3000 < s.s < 9000)
    prj.supports.append(Support(id="SN-T", line="S1", s=sup_mid.s, pos=sup_mid.pos, kind="snubber", axis="y", auto=False))
    with_s = analysis.analyze(prj, routes, std)
    assert with_s.modal[0]["freqs"][0] >= base.modal[0]["freqs"][0] - 1e-9
    assert with_s.lines["S1"].r_occ <= base.lines["S1"].r_occ + 1e-9


def test_auto_snubbers_work_with_the_spectrum():
    prj = load_project(f"{EX}/three_units_rack.json")
    prj.specs = sp.load_spec_path(f"{EX}/spec_sample")[0]
    prj.specs["A1"].rating = "CL1500"                    # the sample class is 150#: hot / high-pressure test cases need a class that covers them
    for r_ in prj.specs["A1"].valves + prj.specs["A1"].flanges:
        r_.rating = "1500#"
    for l in prj.lines:
        l.spec = "A1"
    prj.response_spectrum, prj.seismic_g = True, 0.8
    std, routes, rep = build_model(prj)
    res = prj._stress[0]
    assert res.modal
    snub = [e for e in prj._stress[1] if e.get("kind") == "snubber"]
    assert snub and all(e["worst_after"] < e["worst_before"] for e in snub)
    assert any(s.kind == "snubber" and s.axis in ("x", "y", "z") for s in prj.supports)
    # the QC verdict agrees with the analysis: every line over the limit is reported, nothing else is
    over = {l for l, ls in res.lines.items() if ls.r_occ > 1.0}
    assert over == {i.subject for i in rep.items if i.check == "stress_occasional" and i.severity == "error"}
    assert len(over) <= 1


def test_spectrum_off_by_default_and_edit_ops(tmp_path):
    off = riser_project(seismic_g=0.4)
    build_model(off)
    assert off._stress[0].modal == []
    out = str(tmp_path / "o")
    run(load_project(f"{EX}/three_units_rack.json"), out)
    editing.edit_dir(out, [{"op": "set_dynamic", "response_spectrum": True, "seismic_g": 0.3, "rs_damping": 0.03, "rs_combination": "srss",
                            "rs_spectrum": [[1, 0.2], [5, 0.8], [20, 0.8], [50, 0.3]]}])
    p, r = editing.load_state(out)
    assert p.response_spectrum and p.rs_damping == 0.03 and p.rs_combination == "srss" and p.rs_spectrum[1] == [5.0, 0.8]
    sc = json.load(open(f"{out}/scene.json"))
    assert sc["response_spectrum"] is True and sc["modal"] and "mass_fraction" in sc["modal"][0]
    assert "Response spectrum" in open(f"{out}/stress_report.md").read()
    for bad in ({"rs_damping": 0.9}, {"rs_combination": "abs"}, {"rs_spectrum": [[1, 0.2]]}, {"rs_spectrum": [[1, 0.2], [1, 0.3]]}, {"rs_spectrum": "x"}):
        with pytest.raises(editing.EditError):
            editing.edit_dir(out, [{"op": "set_dynamic", **bad}])
