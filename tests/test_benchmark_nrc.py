"""External verification against a published benchmark: NRC / Brookhaven NUREG/CR-1677 Vol. 1, Problem 1 (the Hovgaard problem).

Source: P. Bezler, M. Hartzman, M. Reich, "Piping Benchmark Problems, Dynamic Analysis Uniform Support Motion Response Spectrum
Method", BNL-NUREG-51267 (1980), https://www.osti.gov/biblio/6403318 .  Geometry, section, material, nodal masses and the benchmark
frequencies below are read from the report (EPIPE solution).  A single 3D bend between two fixed anchors, 7.288" x 0.241", E = 24e6 psi,
bends R = 36.3" modelled as curved beams with the Karman flexibility factor, no distributed mass (nine lumped masses)."""
import math
import numpy as np
import pytest
from autoplant.stress import solver as S, modal

IN, LBF, PSI = 25.4, 4.4482216, 0.00689476
M_LB_S2_IN_T = 0.175127          # lb s^2/in -> tonne

# nodes: (X, Y, Z) in the report's axes, inches; bends are 90 degree arcs through (3,4,5) and (7,8,9)
NODES = {1: (0, 0, 0), 2: (0, 54.45, 0), 3: (0, 108.9, 0), 4: (10.632, 134.568, 0), 5: (36.3, 145.2, 0), 6: (54.15, 145.2, 0), 7: (72.0, 145.2, 0),
         8: (97.668, 145.2, 10.632), 9: (108.3, 145.2, 36.3), 10: (108.3, 145.2, 56.8), 11: (108.3, 145.2, 77.3)}
MASS = {2: .03988, 3: .05032, 4: .02088, 5: .01698, 6: .01307, 7: .01698, 8: .01044, 9: .01795, 10: .01501}      # lb s^2/in
REF_HZ = [28.53, 55.77, 81.50, 141.7, 162.8]                                                                    # report, "print of frequencies"
OD, T, E_PSI, NU, R_BEND = 7.288, 0.241, 24e6, 0.3, 36.3


def build(nsub=6):
    pts, mass_nodes, kfl = [], {}, []

    def add(p):
        pts.append((p[0] * IN, -p[2] * IN, p[1] * IN))              # report (X, Y up, Z) -> model (x, y, z up), right-handed
        return len(pts) - 1

    idx = {1: add(NODES[1])}
    r = (OD - T) / 2
    h = T * R_BEND / r ** 2
    kb = 1.65 / h
    I = math.pi / 64 * ((OD * IN) ** 4 - ((OD - 2 * T) * IN) ** 4)
    A = math.pi / 4 * ((OD * IN) ** 2 - ((OD - 2 * T) * IN) ** 2)
    E = E_PSI * PSI
    elems = []

    def seg(a, b, k=1.0):
        elems.append(S.Elem(a, b, E, A, I, NU, k, 0.0))

    def arc(c, n_from, n_mid, n_to):
        """two 45 degree halves about centre c, each cut into nsub pieces"""
        a, m, b = (np.array(NODES[i], float) for i in (n_from, n_mid, n_to))
        c = np.array(c, float)
        prev = idx[n_from]
        for (p, q, last) in ((a, m, n_mid), (m, b, n_to)):
            u, v = p - c, q - c
            for s in range(1, nsub + 1):
                t = s / nsub
                ang = math.acos(max(-1, min(1, u @ v / (np.linalg.norm(u) * np.linalg.norm(v))))) * t
                axis = np.cross(u, v)
                axis = axis / np.linalg.norm(axis)
                w = u * math.cos(ang) + np.cross(axis, u) * math.sin(ang) + axis * (axis @ u) * (1 - math.cos(ang))
                i = add(c + w) if s < nsub else add(NODES[last])
                seg(prev, i, kb)
                prev = i
            idx[last] = prev

    for a, b in ((1, 2), (2, 3)):
        idx[b] = add(NODES[b]); seg(idx[a], idx[b])
    arc((36.3, 108.9, 0), 3, 4, 5)
    for a, b in ((5, 6), (6, 7)):
        idx[b] = add(NODES[b]); seg(idx[a], idx[b])
    arc((72.0, 145.2, 36.3), 7, 8, 9)
    for a, b in ((9, 10), (10, 11)):
        idx[b] = add(NODES[b]); seg(idx[a], idx[b])
    loads = {idx[n]: np.array([0, 0, -m * M_LB_S2_IN_T * modal.G_MM, 0, 0, 0]) for n, m in MASS.items()}
    return S.Frame(pts, elems, [S.Restraint(idx[1]), S.Restraint(idx[11])], loads), kb


def test_hovgaard_frequencies_match_the_published_benchmark():
    fr, kb = build()
    mm = modal.ModalModel(fr, cutoff_hz=400.0, max_modes=10)
    f = list(mm.f_hz[:5])
    err = [100 * (a - b) / b for a, b in zip(f, REF_HZ)]
    print("flexibility factor", round(kb, 3), "\nmodel    ", [round(x, 2) for x in f], "\nbenchmark", REF_HZ, "\nerror %  ", [round(e, 1) for e in err])
    assert max(abs(e) for e in err) < 5.0          # published 3D beam codes agree within a few percent on this problem
    assert abs(err[0]) < 2.5
