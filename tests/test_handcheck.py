"""Independent hand / closed-form checks of the calculation core (no tool code in the expected values)."""
import math
import numpy as np
import pytest
from autoplant.design import thickness as th
from autoplant.process import relief
from autoplant.stress import solver as S, modal

E, NU = 200000.0, 0.3
OD, WALL = 168.3, 7.11
A = math.pi / 4 * (OD ** 2 - (OD - 2 * WALL) ** 2)
I = math.pi / 64 * (OD ** 4 - (OD - 2 * WALL) ** 4)


def test_b313_pressure_thickness_hand_calculation():
    # ASME B31.3 eq. 3a: t = P D / (2 (S E W + P Y)),  P = 4.0 MPa, D = 168.3, S = 138 MPa, E = W = 1, Y = 0.4 (below 482 C)
    t = 4.0 * 168.3 / (2 * (138.0 + 4.0 * 0.4))
    assert th.required_thickness(40.0, 168.3, 138.0, 200.0) == pytest.approx(t, rel=1e-9) and round(t, 3) == 2.411
    assert th.required_thickness(40.0, 168.3, 138.0, 540.0) == pytest.approx(4.0 * 168.3 / (2 * (138.0 + 4.0 * 0.7)), rel=1e-9)   # Y = 0.7 above 510 C


def test_relief_gas_area_from_the_choked_flow_equation():
    # first principles: choked ideal-gas mass flow through the effective orifice  W = Kd A P1 sqrt(k M / (Z R T) (2/(k+1))^((k+1)/(k-1)))
    r = dict(fluid="gas", set_bar=10.0, overpressure=0.10, flow_kg_h=20000.0, temp_c=60.0, mw=22.0, k=1.25, z=0.95)
    out = relief.required_area(r)
    p1, T, M, k, z, kd = (10.0 * 1.1 * 1e5 + 101325.0), 333.15, 22.0, 1.25, 0.95, 0.975
    flux = p1 * math.sqrt(k * M / (z * 8314.46 * T) * (2 / (k + 1)) ** ((k + 1) / (k - 1)))      # kg / (m2 s), kg/mol handled by M/R in kmol units
    area_mm2 = 20000.0 / 3600.0 / (kd * flux) * 1e6
    assert out["regime"] == "critical"
    assert out["area_mm2"] == pytest.approx(area_mm2, rel=0.01)                      # API 520 constant 13160 / 520 are rounded: 1 % band


def test_relief_liquid_area_from_the_orifice_equation():
    # Q = Kd A sqrt(2 dP / rho): 36 m3/h water; dP = relieving pressure - back pressure = 11 bar (10 barg set + 10 % overpressure)
    out = relief.required_area(dict(fluid="liquid", set_bar=10.0, overpressure=0.10, flow_m3h=36.0, sg=1.0, viscosity_cp=1.0))
    dp = 11.0e5                                                                      # Pa
    area = (36.0 / 3600.0) / (0.65 * math.sqrt(2 * dp / 1000.0)) * 1e6
    assert out["area_mm2"] == pytest.approx(area, rel=0.02)


def _chain(n, L, w_down=0.0, kflex=1.0):
    nodes = [(i * L / n, 0.0, 0.0) for i in range(n + 1)]
    return nodes, [S.Elem(i, i + 1, E, A, I, NU, kflex, w_down) for i in range(n)]


def test_cantilever_tip_deflection_pl3_over_3ei():
    nodes, el = _chain(10, 3000.0)
    P = 1000.0
    fr = S.Frame(nodes, el, [S.Restraint(0)], {10: np.array([0, 0, -P, 0, 0, 0])})
    res = S.solve(fr, weight=False, thermal=False)
    assert abs(res.u[10][2]) == pytest.approx(P * 3000.0 ** 3 / (3 * E * I), rel=1e-6)


def test_uniform_load_simply_supported_midspan_deflection_5wl4_over_384ei():
    n, L, w = 20, 6000.0, 2.0
    nodes, el = _chain(n, L, w_down=w)
    fr = S.Frame(nodes, el, [S.Restraint(0, fixed=(True, True, True, True, False, True)), S.Restraint(n, fixed=(False, True, True, True, False, True))])
    res = S.solve(fr, weight=True, thermal=False)
    assert abs(res.u[n // 2][2]) == pytest.approx(5 * w * L ** 4 / (384 * E * I), rel=1e-4)


def test_fully_restrained_thermal_force_is_e_a_alpha_dt():
    alpha, dT = 12e-6, 150.0
    nodes, el = _chain(4, 4000.0)
    for e in el:
        e.eps_th = alpha * dT
    fr = S.Frame(nodes, el, [S.Restraint(0), S.Restraint(4)])
    res = S.solve(fr, weight=False, thermal=True)
    assert abs(res.reactions[0][0]) == pytest.approx(E * A * alpha * dT, rel=1e-6)


def test_guided_cantilever_thermal_bending_moment():
    # an L leg of length L between a fixed end and a point that moves d: with the far end free to rotate-guided, M = 6 E I d / L^2 (fixed-guided beam, d lateral)
    L, d = 3000.0, 20.0
    nodes, el = _chain(12, L)
    fr = S.Frame(nodes, el, [S.Restraint(0)], {})
    # guided end: all DOF fixed except the lateral translation, which is displaced by prescribed force chosen to give d
    kdelta = 12 * E * I / L ** 3
    fr.restraints.append(S.Restraint(12, fixed=(True, False, True, True, True, True)))
    fr.loads[12] = np.array([0, kdelta * d, 0, 0, 0, 0])
    res = S.solve(fr, weight=False, thermal=False)
    assert abs(res.u[12][1]) == pytest.approx(d, rel=1e-6)
    assert abs(res.reactions[0][5]) == pytest.approx(6 * E * I * d / L ** 2, rel=1e-3)


def test_cantilever_first_frequency_euler_bernoulli():
    # fn1 = (1.8751^2 / 2 pi) sqrt(E I / (m L^4)), m = mass per length from the distributed weight
    n, L = 40, 4000.0
    mpl_t = 0.0079                                                                    # t/mm of line? use weight: N/mm -> tonne/mm = w / 9810
    w = mpl_t * 9810.0
    nodes, el = _chain(n, L, w_down=w)
    fr = S.Frame(nodes, el, [S.Restraint(0)])
    mm = modal.ModalModel(fr, cutoff_hz=1e4, max_modes=6)
    ref = 1.8751 ** 2 / (2 * math.pi) * math.sqrt(E * I / (mpl_t * L ** 4))
    assert mm.f_hz[0] == pytest.approx(ref, rel=0.01)


def test_simply_supported_first_frequency_pi_squared_over_two_pi():
    n, L = 40, 6000.0
    mpl_t = 0.0079
    nodes, el = _chain(n, L, w_down=mpl_t * 9810.0)
    fr = S.Frame(nodes, el, [S.Restraint(0, fixed=(True, True, True, True, False, True)), S.Restraint(n, fixed=(False, True, True, True, False, True))])
    mm = modal.ModalModel(fr, cutoff_hz=1e4, max_modes=6)
    ref = math.pi / 2 * math.sqrt(E * I / (mpl_t * L ** 4))
    assert mm.f_hz[0] == pytest.approx(ref, rel=0.01)
