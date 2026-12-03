"""NRC / Brookhaven NUREG/CR-1677 Vol. 1, Benchmark Problem 6 (41 pipe nodes, 40 pipe elements, 30/32 inch line, 10 springs, 22 lumped masses).

Geometry, sections, material (E = 29.9e6 psi), bend tangent-intersection points, boundary springs, nodal masses and the printed frequencies are
transcribed from the report (EPIPE solution). Nodes 1 and 41 are anchors (translation and rotation springs 1e9 or stiffer are taken as fixed).
Frequencies 1-28 are used (the report's 29th line was not legible). Report axes: Y vertical."""
import math
import numpy as np
import pytest
from autoplant.stress import solver as S, modal
from test_benchmark_nrc4 import _arc, _pt, IN, PSI, M

N6 = {1: (126, 483.996, 705.84), 2: (126, 483.996, 704.64), 3: (126, 528.996, 659.64), 4: (126, 567.996, 659.64), 5: (126, 651.996, 659.64),
      6: (126, 735.996, 659.64), 7: (126, 802.596, 659.64), 8: (126, 869.196, 659.64), 9: (126, 917.196, 659.64), 10: (126, 965.196, 659.64),
      11: (126, 968.196, 659.64), 12: (169.86, 1013.196, 649.56), 13: (173.928, 1013.196, 648.624), 14: (229.836, 1013.196, 630.996),
      15: (283.992, 1013.196, 608.556), 16: (335.988, 1013.196, 581.484), 17: (385.428, 1013.196, 550.08), 18: (431.94, 1013.196, 514.392),
      19: (475.164, 1013.196, 474.78), 20: (514.776, 1013.196, 431.556), 21: (550.464, 1013.196, 385.044), 22: (581.964, 1013.196, 335.604),
      23: (609.036, 1013.196, 283.608), 24: (631.476, 1013.196, 229.452), 25: (649.104, 1013.196, 173.544), 26: (661.788, 1013.196, 116.304),
      27: (669.444, 1013.196, 58.176), 28: (672.0, 1013.196, -0.396), 29: (669.444, 1013.196, -58.968), 30: (661.788, 1013.196, -117.096),
      31: (649.104, 1013.196, -174.336), 32: (631.476, 1013.196, -230.244), 33: (609.036, 1013.196, -284.4), 34: (581.964, 1013.196, -336.396),
      35: (550.596, 1013.196, -385.572), 36: (375.312, 1013.196, -446.736), 37: (345.576, 1013.196, -436.5), 38: (262.368, 1013.196, -407.844),
      39: (221.7, 1013.196, -393.84), 40: (179.16, 968.196, -379.188), 41: (179.16, 968.172, -379.188),
      42: (127, 965.196, 659.64), 43: (126, 965.196, 660.64), 44: (515.776, 1013.196, 431.556), 45: (514.776, 1014.196, 431.556),
      46: (514.776, 1013.196, 432.556), 47: (662.788, 1013.196, 116.304), 48: (661.788, 1014.196, 116.304), 49: (661.788, 1013.196, 117.304),
      50: (661.788, 1014.196, -117.096), 51: (582.223, 1013.196, -337.362)}
E6 = 29.9e6
SEC6 = {1: (30.0, .85), 2: (32.0, .905)}
BEND6 = [(2, 3, 1, 45, (126, 483.996, 659.64)), (11, 12, 1, 45, (126, 1013.196, 659.64)), (35, 36, 1, 150, (487.056, 1013.196, -485.196)),
         (39, 40, 2, 45, (179.16, 1013.196, -379.188))]
BEND_PAIRS = {(b[0], b[1]) for b in BEND6}
SPR6 = [(10, 42, 1e6), (10, 43, 1e6), (20, 44, 2.5e5), (20, 45, 2e6), (20, 46, 2.5e5), (26, 47, 4.5e5), (26, 48, 2e6), (26, 49, 4.5e5), (30, 50, 2e6),
        (34, 51, 8e5)]
MASS6 = {4: 9.925, 5: 5.453, 6: 4.888, 7: 5.888, 9: 5.373, 11: 3.95, 12: 2.43, 13: 3.941, 15: 7.6092, 17: 7.6092, 19: 7.612, 21: 7.611, 23: 7.611,
         25: 7.611, 27: 7.611, 29: 7.611, 31: 7.611, 33: 7.601, 35: 10.293, 36: 7.518, 37: 3.877, 38: 10.528}
REF6 = [6.391, 9.993, 13.27, 14.49, 15.33, 17.50, 19.09, 19.62, 21.44, 28.71, 29.86, 31.48, 32.01, 36.37, 40.98, 41.37, 47.39, 49.77, 50.13, 52.93,
        56.90, 58.51, 67.47, 70.46, 75.41, 79.18, 80.74, 86.11]
SHEAR = 0.5                         # shear area factor (A/2, thin tube): EPIPE beams include shear deformation; without it every problem runs high


def build_problem6(nsub=6):
    pts, idx = [], {}
    for n in sorted(N6):
        idx[n] = len(pts)
        pts.append(_pt(N6[n]))
    E = E6 * PSI

    def props(sec):
        od, t = SEC6[sec]
        return (math.pi / 64 * ((od * IN) ** 4 - ((od - 2 * t) * IN) ** 4), math.pi / 4 * ((od * IN) ** 2 - ((od - 2 * t) * IN) ** 2))

    elems = []
    for a in range(1, 41):
        b = a + 1
        sec = 2 if a >= 39 else 1
        I, A = props(sec)
        if (a, b) in BEND_PAIRS:
            _, _, _, R, T = next(x for x in BEND6 if (x[0], x[1]) == (a, b))
            od, t = SEC6[sec]
            r = (od - t) / 2
            k = 1.65 / (t * R / r ** 2)
            mids, _, _ = _arc(N6[a], N6[b], T, R, nsub)
            prev = idx[a]
            for q in mids:
                pts.append(_pt(q))
                elems.append(S.Elem(prev, len(pts) - 1, E, A, I, 0.3, k, 0.0, shear=SHEAR))
                prev = len(pts) - 1
            elems.append(S.Elem(prev, idx[b], E, A, I, 0.3, k, 0.0, shear=SHEAR))
        else:
            elems.append(S.Elem(idx[a], idx[b], E, A, I, 0.3, 1.0, 0.0, shear=SHEAR))
    restr = [S.Restraint(idx[1]), S.Restraint(idx[41])]
    for n, g, k in SPR6:
        L = math.dist(pts[idx[g]], pts[idx[n]])
        elems.append(S.Elem(idx[n], idx[g], E, k * M * L / E, 1e-3, 0.3, 1.0, 0.0))
        restr.append(S.Restraint(idx[g]))
    loads = {idx[n]: np.array([0, 0, -m * M * modal.G_MM, 0, 0, 0]) for n, m in MASS6.items()}
    return S.Frame(pts, elems, restr, loads)


def test_problem6_bend_geometry_is_consistent_with_the_printed_tangent_points():
    for a, b, s, R, T in BEND6:
        _, tl, d = _arc(N6[a], N6[b], T, R, 2)
        assert d == pytest.approx(tl, rel=0.03), (a, b, tl, d)


def test_problem6_frequencies_match_the_published_benchmark():
    mm = modal.ModalModel(build_problem6(6), cutoff_hz=120.0, max_modes=40)
    f = [float(x) for x in mm.f_hz[:28]]
    err = [100 * (a - b) / b for a, b in zip(f, REF6)]
    print("\nmodel   ", [round(x, 2) for x in f], "\nerror % ", [round(e, 1) for e in err])
    assert len(f) == 28 and max(abs(e) for e in err) < 1.0
