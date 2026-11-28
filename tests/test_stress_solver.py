"""The stress solver is validated against closed-form engineering solutions and an independent open-source FE package."""
import math
import numpy as np
import pytest
from autoplant.stress import solver as S

E, A, I = 200e3, 1500.0, 3.0e6
G = E / 2.6


def line(n, L, direction=(1, 0, 0), origin=(0, 0, 0)):
    d = np.array(direction, float)
    d /= np.linalg.norm(d)
    return [tuple(np.array(origin) + d * L * i / (n - 1)) for i in range(n)]


def beam(nodes, **kw):
    return [S.Elem(i, i + 1, E, A, I, **kw) for i in range(len(nodes) - 1)]


def test_cantilever_tip_load_all_three_planes():
    L, P = 3000.0, 700.0
    for direction, load, dof in (((1, 0, 0), (0, 0, -P), 2), ((1, 0, 0), (0, -P, 0), 1), ((0, 1, 0), (-P, 0, 0), 0), ((0, 0, 1), (P, 0, 0), 0)):
        nodes = line(6, L, direction)
        fr = S.Frame(nodes, beam(nodes), [S.Restraint(0)], {5: [*load, 0, 0, 0]})
        r = S.solve(fr)
        assert abs(r.u[5, dof]) == pytest.approx(P * L ** 3 / (3 * E * I), rel=1e-9)
        assert sum(abs(v) for v in r.reactions[0][:3]) == pytest.approx(P, rel=1e-9)        # reaction = applied load
        assert np.allclose(r.reactions[0][:3], -np.array(load), atol=1e-6)                  # ... and opposes it (sign convention)
        assert abs(r.reactions[0][3:]).max() == pytest.approx(P * L, rel=1e-9)               # root moment P*L


def test_simply_supported_uniform_load_midspan_deflection_and_moment():
    L, w = 6000.0, 0.8
    n = 9
    nodes = line(n, L)
    els = beam(nodes, w_down=w)
    fr = S.Frame(nodes, els, [S.Restraint(0, (True, True, True, True, False, False)), S.Restraint(n - 1, (False, True, True, False, False, False))])
    r = S.solve(fr)
    assert r.u[n // 2, 2] == pytest.approx(-5 * w * L ** 4 / (384 * E * I), rel=1e-9)
    # reactions wL/2 each; midspan moment wL^2/8 from the element end forces
    assert r.reactions[0][2] == pytest.approx(w * L / 2, rel=1e-9) and r.reactions[1][2] == pytest.approx(w * L / 2, rel=1e-9)
    mid_moment = abs(r.end_forces[n // 2 - 1][10])
    assert mid_moment == pytest.approx(w * L ** 2 / 8, rel=1e-9)


def test_fixed_fixed_bar_thermal_force_is_EA_alpha_dT():
    eps = 11.7e-6 * 150
    nodes = line(5, 8000.0)
    fr = S.Frame(nodes, beam(nodes, eps_th=eps), [S.Restraint(0), S.Restraint(4)])
    r = S.solve(fr, weight=False)
    assert abs(r.reactions[0][0]) == pytest.approx(E * A * eps, rel=1e-9)
    assert r.reactions[0][0] == pytest.approx(-r.reactions[1][0], rel=1e-9)               # equal and opposite
    assert abs(r.u).max() == pytest.approx(0.0, abs=1e-9)


def test_free_thermal_growth_is_alpha_dT_L():
    eps = 12e-6 * 200
    nodes = line(4, 6000.0)
    fr = S.Frame(nodes, beam(nodes, eps_th=eps), [S.Restraint(0)])
    r = S.solve(fr, weight=False)
    assert r.u[3, 0] == pytest.approx(eps * 6000.0, rel=1e-9)
    assert abs(r.reactions[0]).max() == pytest.approx(0.0, abs=1e-6)                      # free expansion -> no stress


def test_torsion_twist_is_TL_over_GJ():
    T, L = 2.0e6, 2500.0
    nodes = line(5, L)
    fr = S.Frame(nodes, beam(nodes), [S.Restraint(0)], {4: [0, 0, 0, T, 0, 0]})
    r = S.solve(fr)
    assert r.u[4, 3] == pytest.approx(T * L / (G * 2 * I), rel=1e-6)


def test_guided_cantilever_stiffness_12EI_over_L3():
    d, L = 5.0, 4000.0                                   # fixed-guided beam: tip translates d with no rotation
    nodes = line(6, L)
    fr = S.Frame(nodes, beam(nodes), [S.Restraint(0), S.Restraint(5, (False, False, False, True, True, True))], {})
    fr.loads = {5: [0, 12 * E * I / L ** 3 * d, 0, 0, 0, 0]}
    r = S.solve(fr)
    assert r.u[5, 1] == pytest.approx(d, rel=1e-9) and abs(r.u[5, 5]) < 1e-9


def rot_z(p, ang):
    c, s = math.cos(ang), math.sin(ang)
    return (c * p[0] - s * p[1], s * p[0] + c * p[1], p[2])


def test_results_are_invariant_under_rotation_about_the_vertical():
    pts = [(0, 0, 0), (3000, 0, 0), (3000, 0, 2000), (3000, 2500, 2000), (6000, 2500, 2000)]
    outs = []
    for ang in (0.0, math.pi / 2, math.pi, 0.7):
        nodes = [rot_z(p, ang) for p in pts]
        fr = S.Frame(nodes, beam(nodes, w_down=0.5, eps_th=1.5e-3), [S.Restraint(0), S.Restraint(4)])
        r = S.solve(fr)
        outs.append((abs(r.reactions[0][:3]).sum(), np.linalg.norm(r.reactions[0][:3]), np.linalg.norm(r.reactions[0][3:]),
                     np.linalg.norm(r.reactions[1][:3]), np.linalg.norm(r.reactions[1][3:]), max(abs(f[3:6]).max() for f in r.end_forces) > 0))
    for o in outs[1:]:
        assert np.allclose(o[1:5], outs[0][1:5], rtol=1e-9)        # force/moment magnitudes identical whatever the heading


def test_equilibrium_of_a_3d_frame():
    pts = [(0, 0, 0), (4000, 0, 0), (4000, 0, 2500), (4000, 3000, 2500), (7000, 3000, 2500)]
    nodes = []
    for a, b in zip(pts, pts[1:]):
        nodes += [a] if not nodes else []
        for k in range(1, 4):
            nodes.append(tuple(np.array(a) + (np.array(b) - np.array(a)) * k / 3))
    nodes = list(dict.fromkeys(nodes))
    els = beam(nodes, w_down=0.4)
    fr = S.Frame(nodes, els, [S.Restraint(0), S.Restraint(len(nodes) - 1, (True, True, True, False, False, False))], {3: [0, 0, -3000, 0, 0, 0]})
    r = S.solve(fr)
    total = sum(el.w_down * np.linalg.norm(np.array(nodes[el.n2]) - np.array(nodes[el.n1])) for el in els) + 3000
    assert sum(r.reactions[i][2] for i in r.reactions) == pytest.approx(total, rel=1e-9)      # vertical equilibrium
    assert sum(r.reactions[i][0] for i in r.reactions) == pytest.approx(0, abs=1e-6)
    assert sum(r.reactions[i][1] for i in r.reactions) == pytest.approx(0, abs=1e-6)


def test_unilateral_rest_lifts_off_and_reactions_stay_positive():
    L = 3000.0
    nodes = line(4, L)                                    # pinned at both ends, rest in the middle; push the middle node UP hard
    fr = S.Frame(nodes, beam(nodes, w_down=0.05), [S.Restraint(0, (True, True, True, True, False, False)), S.Restraint(3, (False, True, True, False, False, False)),
                                                    S.Restraint(1, (False, False, True, False, False, False), unilateral_z=True)],
                 {2: [0, 0, 8000, 0, 0, 0]})
    r = S.solve(fr)
    assert r.active[2] is False and np.allclose(r.reactions[2], 0)                       # the rest is lifted off
    assert r.reactions[2][2] >= -1e-9                                                    # a rest never pulls (pinned ends may)
    assert sum(r.reactions[i][2] for i in r.reactions) == pytest.approx(0.05 * L - 8000, rel=1e-6)         # vertical equilibrium with the uplift
    fr2 = S.Frame(nodes, beam(nodes, w_down=0.05), fr.restraints, {})                    # without the uplift it carries load
    r2 = S.solve(fr2)
    assert r2.active[2] and r2.reactions[2][2] > 0


def test_cross_check_against_independent_open_source_solver():
    """Same 3D frame (weight + point loads) in PyNite (MIT-licensed FE package) and in ours."""
    Pynite = pytest.importorskip("Pynite")
    from Pynite import FEModel3D
    pts = [(0, 0, 0), (4000, 0, 0), (4000, 0, 2500), (4000, 3000, 2500), (7000, 3000, 2500)]
    nodes = []
    for a, b in zip(pts, pts[1:]):
        if not nodes:
            nodes.append(a)
        for k in range(1, 5):
            nodes.append(tuple(np.array(a) + (np.array(b) - np.array(a)) * k / 4))
    nodes = list(dict.fromkeys(nodes))
    w = 0.3
    # ours
    els = beam(nodes, w_down=w)
    fr = S.Frame(nodes, els, [S.Restraint(0), S.Restraint(len(nodes) - 1)], {5: [0, 0, -2500, 0, 0, 0]})
    ours = S.solve(fr)
    # PyNite (Y up) -> map our (x,y,z) to PyNite (x, z, y)
    m = FEModel3D()
    G_ = E / 2.6
    m.add_material("steel", E, G_, 0.3, 7.85e-9)
    m.add_section("sec", A, I, I, 2 * I)
    for i, p in enumerate(nodes):
        m.add_node(f"N{i}", p[0], p[2], p[1])
    for i in range(len(nodes) - 1):
        m.add_member(f"M{i}", f"N{i}", f"N{i+1}", "steel", "sec")
        m.add_member_dist_load(f"M{i}", "FY", -w, -w)
    m.def_support("N0", True, True, True, True, True, True)
    m.def_support(f"N{len(nodes) - 1}", True, True, True, True, True, True)
    m.add_node_load("N5", "FY", -2500)
    m.analyze(check_statics=False)
    for i in (3, 5, 9, 12):
        n = m.nodes[f"N{i}"]
        # PyNite (x, y_up, z) = our (x, z, y)
        assert n.DX["Combo 1"] == pytest.approx(ours.u[i, 0], rel=1e-4, abs=1e-6)
        assert n.DY["Combo 1"] == pytest.approx(ours.u[i, 2], rel=1e-4, abs=1e-6)
        assert n.DZ["Combo 1"] == pytest.approx(ours.u[i, 1], rel=1e-4, abs=1e-6)
    r0 = m.nodes["N0"]
    assert abs(r0.RxnFY["Combo 1"]) == pytest.approx(abs(ours.reactions[0][2]), rel=1e-4)
