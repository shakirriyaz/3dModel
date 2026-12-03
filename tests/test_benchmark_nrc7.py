"""NRC / Brookhaven NUREG/CR-1677 Vol. 1, Benchmark Problem 7 (54 pipe elements, 4 in / 3 in line with stiff valves, 30 boundary elements, 23 lumped masses).

Geometry, sections, materials (pipe E = 27e6 psi, valve E = 81e6 psi), bend tangent-intersection points, boundary springs, nodal masses and the 22
printed frequencies are transcribed from the report (EPIPE solution). Report axes: Y vertical. Nodes 1, 55, 65, 95, 140 are full anchors (translation
and rotation springs 1e10/1e12); 20 and 110 are vertical 1e10 supports; nodes 10, 40, 80, 120 carry 1 lb/in springs (negligible)."""
import math
import numpy as np
import pytest
from autoplant.stress import solver as S, modal
from test_benchmark_nrc4 import _arc, _pt, IN, PSI, M

N7 = {1: (0, 0, 0), 2: (0, -6, 0), 4: (0, -12, -6), 5: (0, -12, -38.04), 6: (0, -12, -54), 8: (0, -18, -60), 10: (0, -36, -60), 11: (0, -65.04, -60),
      13: (0, -71.04, -54), 15: (0, -71.04, -36), 16: (0, -71.04, -6), 18: (-6, -71.04, 0), 20: (-21.96, -71.04, 0), 25: (-57.96, -71.04, 0),
      30: (-117, -71.04, 0), 31: (-139.68, -71.04, -22.68), 33: (-141, -71.04, -25.86), 35: (-141, -71.04, -46.56), 40: (-141, -71.04, -82.56),
      41: (-141, -71.04, -102.06), 44: (-136.5, -71.04, -106.56), 45: (-122.46, -71.04, -106.56), 46: (-97.44, -71.04, -106.56),
      48: (-92.94, -75.54, -106.56), 50: (-92.94, -91.08, -106.56), 55: (-92.94, -107.04, -106.56), 60: (-165, -71.04, 0), 65: (-213, -71.04, 0),
      70: (-255, -71.04, 0), 71: (-277.68, -71.04, -22.68), 73: (-279, -71.04, -25.86), 75: (-279, -71.04, -46.56), 80: (-279, -71.04, -82.56),
      81: (-279, -71.04, -102.06), 84: (-274.5, -71.04, -106.56), 85: (-260.46, -71.04, -106.56), 86: (-235.44, -71.04, -106.56),
      88: (-230.94, -75.54, -106.56), 90: (-230.94, -91.08, -106.56), 95: (-230.94, -107.04, -106.56), 98: (-259.08, -71.04, 0),
      100: (-263.04, -71.04, 0), 105: (-315, -71.04, 0), 110: (-375, -71.04, 0), 111: (-412.5, -71.04, 0), 113: (-417, -71.04, -4.5),
      115: (-417, -71.04, -18.12), 120: (-417, -71.04, -78.12), 121: (-417, -71.04, -102.18), 124: (-412.5, -71.04, -106.68),
      125: (-398.46, -71.04, -106.68), 126: (-373.44, -71.04, -106.68), 128: (-368.94, -75.54, -106.68), 130: (-368.94, -91.08, -106.68),
      140: (-368.94, -107.04, -106.68)}
MAT7 = {1: 27e6, 2: 81e6}
SEC7 = {1: (4.5, .337), 2: (3.5, .300)}
# (node i, node j, material, section)
TAN7 = [(1, 2, 1, 1), (4, 5, 1, 1), (5, 6, 2, 1), (8, 10, 1, 1), (10, 11, 1, 1), (13, 15, 1, 1), (15, 16, 1, 1), (18, 20, 2, 1), (20, 25, 1, 1),
        (25, 30, 1, 1), (30, 31, 1, 2), (33, 35, 1, 2), (35, 40, 1, 2), (40, 41, 1, 2), (44, 45, 2, 2), (45, 46, 1, 2), (48, 50, 1, 2),
        (50, 55, 2, 2), (30, 60, 1, 1), (60, 65, 1, 1), (65, 70, 1, 1), (70, 71, 1, 2), (73, 75, 1, 2), (75, 80, 1, 2), (80, 81, 1, 2),
        (84, 85, 2, 2), (85, 86, 1, 2), (88, 90, 1, 2), (90, 95, 2, 2), (70, 98, 1, 1), (98, 100, 1, 1), (100, 105, 1, 2), (105, 110, 1, 2),
        (110, 111, 1, 2), (113, 115, 1, 2), (115, 120, 1, 2), (120, 121, 1, 2), (124, 125, 2, 2), (125, 126, 1, 2), (128, 130, 1, 2),
        (130, 140, 2, 2)]
# (node i, node j, section, radius, tangent-intersection point)
BEND7 = [(2, 4, 1, 6, (0, -12, 0)), (6, 8, 1, 6, (0, -12, -60)), (11, 13, 1, 6, (0, -71.04, -60)), (16, 18, 1, 6, (0, -71.04, 0)),
         (31, 33, 2, 4.5, (-141, -71.04, -24)), (41, 44, 2, 4.5, (-141, -71.04, -106.56)), (46, 48, 2, 4.5, (-92.94, -71.04, -106.56)),
         (71, 73, 2, 4.5, (-279, -71.04, -24)), (81, 84, 2, 4.5, (-279, -71.04, -106.56)), (86, 88, 2, 4.5, (-230.94, -71.04, -106.56)),
         (111, 113, 2, 4.5, (-417, -71.04, 0)), (121, 124, 2, 4.5, (-417, -71.04, -106.68)), (126, 128, 2, 4.5, (-368.94, -71.04, -106.68))]
# restraints: (node, ground offset direction, rate lb/in); full anchors are modelled as fixed nodes
ANCHOR7 = (1, 55, 65, 95, 140)
SPR7 = [(10, (0, -1, 0), 1.0), (40, (0, -1, 0), 1.0), (80, (0, -1, 0), 1.0), (120, (0, -1, 0), 1.0), (20, (0, -1, 0), 1e10), (110, (0, -1, 0), 1e10)]
MASS7 = {5: .47179, 10: .37604, 15: .40399, 20: .35016, 25: .22179, 30: .33799, 35: .14441, 40: .26889, 45: .29011, 50: .12733, 60: .22386,
         65: .20990, 70: .28620, 75: .14441, 80: .33799, 85: .29011, 90: .12733, 105: .19358, 110: .18737, 115: .18737, 120: .31366,
         125: .29736, 130: .12733}
REF7 = [5.034, 7.813, 8.193, 8.977, 9.312, 9.895, 13.22, 14.96, 15.07, 17.75, 18.21, 22.90, 25.02, 25.85, 26.94, 28.13, 30.30, 35.22, 37.10,
        42.61, 44.42, 48.09]
SHEAR = 0.5                         # shear area factor (A/2, thin tube): EPIPE beams include shear deformation; without it every problem runs high


def build_problem7(nsub=6):
    pts, idx = [], {}
    for n in sorted(N7):
        idx[n] = len(pts)
        pts.append(_pt(N7[n]))

    def props(sec):
        od, t = SEC7[sec]
        return (math.pi / 64 * ((od * IN) ** 4 - ((od - 2 * t) * IN) ** 4), math.pi / 4 * ((od * IN) ** 2 - ((od - 2 * t) * IN) ** 2))

    elems = []
    for a, b, mat, sec in TAN7:
        I, A = props(sec)
        elems.append(S.Elem(idx[a], idx[b], MAT7[mat] * PSI, A, I, 0.3, 1.0, 0.0, shear=SHEAR))
    for a, b, sec, R, T in BEND7:
        I, A = props(sec)
        od, t = SEC7[sec]
        r = (od - t) / 2
        k = 1.65 / (t * R / r ** 2)
        mids, _, _ = _arc(N7[a], N7[b], T, R, nsub)
        prev = idx[a]
        for q in mids:
            pts.append(_pt(q))
            elems.append(S.Elem(prev, len(pts) - 1, MAT7[1] * PSI, A, I, 0.3, k, 0.0, shear=SHEAR))
            prev = len(pts) - 1
        elems.append(S.Elem(prev, idx[b], MAT7[1] * PSI, A, I, 0.3, k, 0.0, shear=SHEAR))
    restr = [S.Restraint(idx[n]) for n in ANCHOR7]
    E = MAT7[1] * PSI
    for n, d, k in SPR7:
        g = len(pts)
        p = pts[idx[n]]
        dv = _pt(d)
        pts.append((p[0] + dv[0] * 100.0, p[1] + dv[1] * 100.0, p[2] + dv[2] * 100.0))
        elems.append(S.Elem(idx[n], g, E, k * M * 100.0 / E, 1e-3, 0.3, 1.0, 0.0))
        restr.append(S.Restraint(g))
    loads = {idx[n]: np.array([0, 0, -m * M * modal.G_MM, 0, 0, 0]) for n, m in MASS7.items()}
    return S.Frame(pts, elems, restr, loads)


def test_problem7_bend_geometry_is_consistent_with_the_printed_tangent_points():
    for a, b, s, R, T in BEND7:
        _, tl, d = _arc(N7[a], N7[b], T, R, 2)
        assert d == pytest.approx(tl, rel=0.03), (a, b, tl, d)


def test_problem7_frequencies_match_the_published_benchmark():
    mm = modal.ModalModel(build_problem7(6), cutoff_hz=120.0, max_modes=40)
    f = [float(x) for x in mm.f_hz[:22]]
    err = [100 * (a - b) / b for a, b in zip(f, REF7)]
    print("\nmodel   ", [round(x, 2) for x in f], "\nerror % ", [round(e, 1) for e in err])
    assert len(f) == 22 and max(abs(e) for e in err) < 0.5
