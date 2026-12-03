"""NRC / Brookhaven NUREG/CR-1677 Vol. 1, Benchmark Problem 5 (39 nodes, 32 pipe elements, two valves with offset operators, 6 supports).

Geometry, sections, materials (304 SS, 316 SS, and a 3x stiffer 'valve' material), tangent-intersection points of the bends, boundary springs,
nodal masses and the 11 reference frequencies are transcribed from the report (EPIPE solution). No internal pressure, no distributed mass.
Report axes: Y vertical."""
import math
import numpy as np
import pytest
from autoplant.stress import solver as S, modal
from test_benchmark_nrc4 import _arc, _pt, IN, PSI, M

N5 = {1: (0, 0, 0), 2: (18.636, 0, -4.368), 3: (23.424, 0, -4.92), 4: (26.4, 0, -4.92), 5: (47.4, 0, -25.92), 6: (47.4, 0, -79.92), 7: (68.4, 0, -100.92),
      8: (89.4, 0, -79.92), 9: (89.4, 0, -25.92), 10: (110.4, 0, -4.92), 11: (146.4, 0, -4.92), 12: (206.4, 0, -4.92), 13: (245.4, 0, -4.92),
      14: (266.4, 0, -25.92), 15: (266.4, 0, -72.48), 16: (266.4, 0, -87.732), 17: (272.436, -1.452, -102.636), 18: (323.28, -13.68, -154.56),
      19: (327.96, -14.76, -159.36), 20: (336.816, -16.944, -168.396), 21: (349.884, -18.264, -173.856), 22: (370.884, -18.264, -173.856),
      23: (370.884, 30.696, -173.856), 24: (391.884, -18.264, -173.856), 25: (404.844, -18.264, -173.856), 26: (417.804, -18.264, -173.856),
      27: (438.804, -18.264, -173.856), 28: (438.804, 30.696, -173.856), 29: (459.804, -18.264, -173.856), 30: (472.236, -18.264, -173.856),
      31: (485.148, -18.264, -179.316), 32: (507.3, -18.264, -202.128), 33: (519.84, -0.264, -215.04), 34: (245.4, 12, -4.92),
      35: (404.844, 12, -173.856), 36: (485.148, 12, -179.376), 37: (68.4, 12, -100.92), 38: (323.28, 12, -154.56), 39: (323.28, -13.68, -166.56)}
MAT5 = {1: 26.2e6, 2: 25.2e6, 3: 75.6e6}            # psi
SEC5 = {1: (14.0, .438), 2: (12.75, .375), 3: (12.75, 1.312), 4: (12.75, 2.0)}
TAN5 = [(1, 2, 1, 1), (3, 4, 1, 1), (5, 6, 1, 1), (8, 9, 1, 1), (10, 11, 1, 1), (11, 12, 1, 1), (12, 13, 1, 1), (14, 15, 1, 1), (15, 16, 1, 1), (17, 18, 1, 1),
        (18, 19, 1, 1), (19, 20, 1, 1), (21, 22, 3, 3), (22, 23, 2, 4), (22, 24, 3, 3), (24, 25, 2, 3), (25, 26, 2, 3), (26, 27, 3, 3), (27, 28, 2, 4),
        (27, 29, 3, 3), (29, 30, 2, 3), (31, 32, 2, 3)]                       # (i, j, material, section)
BEND5 = [(2, 3, 1, 1, 21, (21, 0, -4.92)), (4, 5, 1, 1, 21, (47.4, 0, -4.92)), (6, 7, 1, 1, 21, (47.4, 0, -100.92)), (7, 8, 1, 1, 21, (89.4, 0, -100.92)),
         (9, 10, 1, 1, 21, (89.4, 0, -4.92)), (13, 14, 1, 1, 21, (266.4, 0, -4.92)), (16, 17, 1, 1, 21, (266.4, 0, -96.48)),
         (20, 21, 1, 2, 18, (342.144, -18.264, -173.856)), (30, 31, 2, 3, 18, (479.844, -18.264, -173.856)), (32, 33, 2, 3, 18, (519.84, -18.264, -215.04))]
SPR5 = [(7, 37, 1e7), (18, 38, 1e7), (18, 39, 1e7), (13, 34, 450.0), (25, 35, 800.0), (31, 36, 600.0)]        # lb/in
MASS5 = {4: 2.8116, 7: 4.0432, 10: 2.5489, 11: 1.4063, 12: 1.4503, 13: 1.8685, 15: 2.8566, 18: 2.0246, 22: 6.7857, 23: .63406, 25: .59369, 27: 6.9539,
         28: .63406, 31: 3.7396}                                                  # lb s^2/in at each translational DOF
REF5 = [4.036, 4.257, 9.116, 11.19, 17.11, 18.17, 22.38, 27.19, 28.01, 37.98, 40.97]
SHEAR = 0.5                         # shear area factor (A/2, thin tube): EPIPE beams include shear deformation; without it every problem runs high


def build_problem5(nsub=6):
    pts, idx = [], {}
    for n in sorted(N5):
        idx[n] = len(pts)
        pts.append(_pt(N5[n]))

    def props(sec):
        od, t = SEC5[sec]
        I = math.pi / 64 * ((od * IN) ** 4 - ((od - 2 * t) * IN) ** 4)
        A = math.pi / 4 * ((od * IN) ** 2 - ((od - 2 * t) * IN) ** 2)
        return I, A

    elems = []
    for a, b, m, s in TAN5:
        I, A = props(s)
        elems.append(S.Elem(idx[a], idx[b], MAT5[m] * PSI, A, I, 0.3, 1.0, 0.0, shear=SHEAR))
    for a, b, m, s, R, T in BEND5:
        I, A = props(s)
        od, t = SEC5[s]
        r = (od - t) / 2
        k = 1.65 / (t * R / r ** 2)
        mids, tl, _ = _arc(N5[a], N5[b], T, R, nsub)
        prev = idx[a]
        for q in mids:
            pts.append(_pt(q))
            elems.append(S.Elem(prev, len(pts) - 1, MAT5[m] * PSI, A, I, 0.3, k, 0.0, shear=SHEAR))
            prev = len(pts) - 1
        elems.append(S.Elem(prev, idx[b], MAT5[m] * PSI, A, I, 0.3, k, 0.0, shear=SHEAR))
    restr = [S.Restraint(idx[1]), S.Restraint(idx[33])]
    for n, g, k in SPR5:
        L = math.dist(pts[idx[g]], pts[idx[n]])
        elems.append(S.Elem(idx[n], idx[g], 26.2e6 * PSI, k * M * L / (26.2e6 * PSI), 1e-3, 0.3, 1.0, 0.0))
        restr.append(S.Restraint(idx[g]))
    loads = {idx[n]: np.array([0, 0, -m * M * modal.G_MM, 0, 0, 0]) for n, m in MASS5.items()}
    return S.Frame(pts, elems, restr, loads)


def test_problem5_bend_geometry_is_consistent_with_the_printed_tangent_points():
    for a, b, m, s, R, T in BEND5:
        _, tl, d = _arc(N5[a], N5[b], T, R, 2)
        assert d == pytest.approx(tl, rel=0.02), (a, b, tl, d)


def test_problem5_frequencies_match_the_published_benchmark():
    mm = modal.ModalModel(build_problem5(8), cutoff_hz=80.0, max_modes=30)
    f = [float(x) for x in mm.f_hz[:11]]
    err = [100 * (a - b) / b for a, b in zip(f, REF5)]
    print("\nmodel   ", [round(x, 2) for x in f], "\nerror % ", [round(e, 1) for e in err])
    assert len(f) == 11 and max(abs(e) for e in err) < 1.0
