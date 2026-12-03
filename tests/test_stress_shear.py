"""Timoshenko shear deformation option of the beam element (Elem.shear = shear area factor kappa; 0 = Euler-Bernoulli)."""
import math
from autoplant.stress import solver as S


def _cantilever_tip(shear, L=200.0, od=100.0, t=2.0):
    I = math.pi / 64 * (od ** 4 - (od - 2 * t) ** 4)
    A = math.pi / 4 * (od ** 2 - (od - 2 * t) ** 2)
    E = 2e5
    el = S.Elem(0, 1, E, A, I, 0.3, 1.0, 0.0, shear=shear)
    R, _ = S.axes((0, 0, 0), (L, 0, 0))
    ke = S.local_k(E, el.G, A, I, el.J, L, S.shear_phi(el, L))
    return ke, E, I, A, el.G, L


def test_euler_bernoulli_is_unchanged_when_shear_is_off():
    ke, E, I, A, G, L = _cantilever_tip(0.0)
    assert abs(ke[1, 1] - 12 * E * I / L ** 3) < 1e-9 * ke[1, 1]


def test_cantilever_tip_deflection_includes_the_shear_term():
    ke, E, I, A, G, L = _cantilever_tip(0.5)
    # cantilever: fix node 1 dofs, load node 2 transverse force; tip deflection = P L^3/(3EI) + P L/(kappa G A)
    import numpy as np
    free = [7, 11]                                   # v2 and rotation about z at node 2
    d = np.linalg.solve(ke[np.ix_(free, free)], [1.0, 0.0])[0]
    expected = L ** 3 / (3 * E * I) + L / (0.5 * G * A)
    assert abs(d - expected) / expected < 1e-9
