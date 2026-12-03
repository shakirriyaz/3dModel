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
SHEAR = 0.5                         # shear area factor (A/2, thin tube): EPIPE beams include shear deformation; without it every problem runs high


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
        elems.append(S.Elem(a, b, E, A, I, NU, k, 0.0, shear=SHEAR))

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
    assert max(abs(e) for e in err) < 0.5


# ---------------------------------------------------------------------------------------------------------------------------------
# Problem 2, the "coffee table": four 98 inch legs under a rectangular pipe frame, 2.375" x 0.154" pipe, E = 27.9e6 psi, no bends, eighteen
# straight elements, fourteen lumped masses (the report's own EPIPE solution gives the five frequencies below).
COFFEE = {1: (0, -30, 0), 2: (27.25, -30, 0), 3: (27.25, -30, 17.25), 4: (0, -30, 17.25), 5: (0, 18.625, 17.25), 6: (0, 18.625, 8.625), 7: (0, 18.625, 0),
          8: (8.625, 18.625, 0), 9: (18.625, 18.625, 0), 10: (27.25, 18.625, 0), 11: (27.25, 18.625, 8.625), 12: (27.25, 18.625, 17.25),
          13: (18.625, 18.625, 17.25), 14: (8.625, 18.625, 17.25), 15: (0, -80, 0), 16: (27.25, -80, 0), 17: (27.25, -80, 17.25), 18: (0, -80, 17.25)}
COFFEE_ELEMS = [(15, 1), (1, 7), (7, 6), (6, 5), (5, 4), (4, 18), (16, 2), (2, 10), (10, 11), (11, 12), (12, 3), (3, 17), (12, 13), (13, 14), (14, 5), (7, 8), (8, 9), (9, 10)]
COFFEE_MASS = {**{n: .04470 for n in (1, 2, 3, 4)}, **{n: .04327 for n in (5, 7, 10, 12)}, **{n: .00894 for n in (6, 8, 9, 11, 13, 14)}}
COFFEE_REF_HZ = [8.712, 8.806, 17.51, 40.37, 41.63]


def build_coffee_table():
    ids = sorted(COFFEE)
    pos = {n: i for i, n in enumerate(ids)}
    nodes = [(COFFEE[n][0] * IN, -COFFEE[n][2] * IN, COFFEE[n][1] * IN) for n in ids]
    od, t = 2.375 * IN, 0.154 * IN
    A = math.pi / 4 * (od ** 2 - (od - 2 * t) ** 2)
    I = math.pi / 64 * (od ** 4 - (od - 2 * t) ** 4)
    elems = [S.Elem(pos[a], pos[b], 27.9e6 * PSI, A, I, 0.3, 1.0, 0.0, shear=SHEAR) for a, b in COFFEE_ELEMS]
    loads = {pos[n]: np.array([0, 0, -m * M_LB_S2_IN_T * modal.G_MM, 0, 0, 0]) for n, m in COFFEE_MASS.items()}
    return S.Frame(nodes, elems, [S.Restraint(pos[n]) for n in (15, 16, 17, 18)], loads)


def test_coffee_table_frequencies_match_the_published_benchmark():
    mm = modal.ModalModel(build_coffee_table(), cutoff_hz=400.0, max_modes=10)
    f = list(mm.f_hz[:5])
    err = [100 * (a - b) / b for a, b in zip(f, COFFEE_REF_HZ)]
    print("\nmodel    ", [round(float(x), 3) for x in f], "\nbenchmark", COFFEE_REF_HZ, "\nerror %  ", [round(float(e), 2) for e in err])
    assert max(abs(e) for e in err) < 0.2


# Spectrum of Figure 2.2 (period s, acceleration in/s2), applied with weights X 1.0, Y (vertical) 0.6667, Z 1.0.  Only the displacements of the
# report's solution 2a ("TOTAL", grand total of the three directions) are compared; modes of one direction are combined by SRSS here (in this
# problem a single mode dominates each direction, so the report's grouping method gives the same).
COFFEE_SPECTRUM = [(.1698e-1, 145.0), (.2860e-1, 380.0), (.5800e-1, 775.0), (.7100e-1, 775.0), (.9100e-1, 440.0), (.1140, 1188.0), (.1410, 1188.0),
                   (.1720, 700.0), (.2000, 871.0), (.2500, 871.0), (.3230, 400.0)]


def _coffee_spec():
    pts = sorted((1.0 / T, a / 386.0886) for T, a in COFFEE_SPECTRUM)           # (Hz, g)
    return modal.spectrum_fn(pts)


def test_coffee_table_participation_factors_match_the_report():
    fr = build_coffee_table()
    mm = modal.ModalModel(fr, cutoff_hz=400.0, max_modes=10)
    unit = math.sqrt(M_LB_S2_IN_T)                                                 # tonne^0.5 -> (lb s2/in)^0.5
    gam = lambda d: np.abs(((mm.Phi * mm.mass[:, None]).T @ np.eye(mm.nd)[d::6].sum(axis=0))) / unit
    gx, gy, gz = gam(0), gam(1), gam(2)                                             # model x = report X, model y = report Z, model z = report Y (vertical)
    assert gx[0] == pytest.approx(.6066, rel=0.01) and gy[1] == pytest.approx(.6074, rel=0.01)
    assert gz[3] == pytest.approx(.00872, rel=0.03) and gz[4] == pytest.approx(.002450, rel=0.03)


def test_coffee_table_response_spectrum_displacements_match_solution_2a():
    fr = build_coffee_table()
    mm = modal.ModalModel(fr, cutoff_hz=400.0, max_modes=10)
    spec = _coffee_spec()
    nd = mm.nd
    tot = np.zeros(nd)
    for d, scale in ((0, 1.0), (1, 1.0), (2, 0.6667)):
        r = np.zeros(nd)
        r[d::6] = 1.0
        gamma = (mm.Phi * mm.mass[:, None]).T @ r
        u = np.array([mm.Phi[:, i] * gamma[i] * spec(mm.f_hz[i]) * scale * modal.G_MM / mm.w[i] ** 2 for i in range(mm.nm)])
        tot += (u ** 2).sum(axis=0)
    tot = np.sqrt(tot) / IN
    ids = sorted(COFFEE)
    at = lambda node, dof: tot[6 * ids.index(node) + dof]
    print("\ntop X", round(at(5, 0), 4), "(report .46184)  top Z", round(at(5, 1), 4), "(.44623)  leg X", round(at(1, 0), 4), "(.23025)  leg Z", round(at(1, 1), 4), "(.22512)")
    assert at(5, 0) == pytest.approx(.461837, rel=0.04) and at(5, 1) == pytest.approx(.446230, rel=0.04)
    assert at(1, 0) == pytest.approx(.230252, rel=0.04) and at(1, 1) == pytest.approx(.225121, rel=0.04)


# ---------------------------------------------------------------------------------------------------------------------------------
# Problem 3: expanded Hovgaard bend with a branch, spring hangers (nodes 11, 13), snubbers / stiff restraints (nodes 7, 9, 15), a fixed anchor (node 1),
# a pinned anchor (node 17) and a fixed anchor (node 21).  7.288" x 0.241", E = 24e6 psi, distributed mass 0.005639 lb s2/in per in, internal pressure
# 350 psi (bend flexibility factor with the B31 pressure correction), 1.518 lb s2/in valve mass at node 18.  Report frequencies below.
P3 = {1: (0, 0, 0), 2: (0, 54.45, 0), 3: (0, 108.9, 0), 4: (10.632, 134.568, 0), 5: (36.3, 145.2, 0), 6: (54.15, 145.2, 0), 7: (72.0, 145.2, 0),
      8: (97.668, 145.2, 10.632), 9: (108.3, 145.2, 36.3), 10: (108.3, 145.2, 56.8), 11: (108.3, 145.2, 77.3), 12: (108.3, 145.2, 97.8),
      13: (108.3, 145.2, 118.3), 14: (108.3, 145.2, 188.8), 15: (108.3, 181.5, 225.1), 16: (108.3, 236.0, 225.1), 17: (108.3, 290.0, 225.1),
      18: (148.3, 145.2, 97.8), 19: (188.3, 145.2, 97.8), 20: (224.6, 145.2, 61.5), 21: (224.6, 145.2, 20.0)}
P3_TANGENTS = [(1, 2), (2, 3), (5, 6), (6, 7), (9, 10), (10, 11), (11, 12), (12, 13), (13, 14), (15, 16), (16, 17), (12, 18), (18, 19), (20, 21)]
P3_BENDS = [(3, 4, 36.3, (36.3, 108.9, 0)), (4, 5, 36.3, (36.3, 108.9, 0)), (7, 8, 36.3, (72.0, 145.2, 36.3)), (8, 9, 36.3, (72.0, 145.2, 36.3)),
            (14, 15, 36.3, (108.3, 181.5, 188.8)), (19, 20, 36.3, (188.3, 145.2, 61.5))]
# (pipe node, ground point, stiffness lb/in): stiff restraints act along the pipe-node -> ground-point direction
# Boundary elements 6 and 7 of the report cross-connect the two supports: node 11 is tied to a ground point beside
# node 13 and vice versa (ground nodes 27 and 28), so the axial springs lie ~41 in along the run, not vertical.
# (the report prints the rate as .1000E+05, i.e. 0.1 x 10^5 = 1e4 lb/in; the rigid ones are .1000E+09 = 1e8)
P3_HANGER_K = 1e4
P3_SPRINGS = [(7, (72, 145.2, -1), 1e8), (9, (109.3, 145.2, 36.3), 1e8), (11, (108.3, 146.2, 118.3), P3_HANGER_K), (13, (108.3, 146.2, 77.3), P3_HANGER_K), (15, (107.3, 182.5, 226.5), 1e8)]
P3_REF_HZ = [7.118, 12.65, 15.80, 17.19, 21.39, 25.01, 28.59, 36.41, 40.67, 48.73]


def build_problem3(nsub=4):
    od, t, R = 7.288, 0.241, 36.3
    r = (od - t) / 2
    p, Epsi = 350.0, 24e6
    h = t * R / r ** 2
    kb = 1.65 / h / (1 + 6 * (p / Epsi) * (r / t) ** (7 / 3) * (R / r) ** (1 / 3))
    E = Epsi * PSI
    I = math.pi / 64 * ((od * IN) ** 4 - ((od - 2 * t) * IN) ** 4)
    A = math.pi / 4 * ((od * IN) ** 2 - ((od - 2 * t) * IN) ** 2)
    wd = 0.005639 * M_LB_S2_IN_T / IN * modal.G_MM                               # N/mm giving 0.005639 lb s2/in per in
    pts, idx = [], {}

    def add(q):
        pts.append((q[0] * IN, -q[2] * IN, q[1] * IN))
        return len(pts) - 1

    for n in P3:
        idx[n] = add(P3[n])
    elems = [S.Elem(idx[a], idx[b], E, A, I, NU, 1.0, wd, shear=SHEAR) for a, b in P3_TANGENTS]
    for a, b, _, c in P3_BENDS:
        pa, pb, c = np.array(P3[a], float), np.array(P3[b], float), np.array(c, float)
        u, v = pa - c, pb - c
        ang = math.acos(max(-1, min(1, u @ v / (np.linalg.norm(u) * np.linalg.norm(v)))))
        axis = np.cross(u, v)
        axis /= np.linalg.norm(axis)
        prev = idx[a]
        for s in range(1, nsub + 1):
            th = ang * s / nsub
            w = u * math.cos(th) + np.cross(axis, u) * math.sin(th) + axis * (axis @ u) * (1 - math.cos(th))
            i = idx[b] if s == nsub else add(c + w)
            elems.append(S.Elem(prev, i, E, A, I, NU, kb, wd, shear=SHEAR))
            prev = i
    restr = [S.Restraint(idx[1]), S.Restraint(idx[21]), S.Restraint(idx[17], fixed=(True, True, True, False, False, False))]
    for n, g, k in P3_SPRINGS:                                                    # axial truss to a fixed ground node: EA/L = k
        gi = add(g)
        L = math.dist(pts[gi], pts[idx[n]])
        k_nmm = k * 0.175127
        elems.append(S.Elem(idx[n], gi, E, k_nmm * L / E, 1e-3, NU, 1.0, 0.0))
        restr.append(S.Restraint(gi))
    loads = {idx[18]: np.array([0, 0, -1.518 * M_LB_S2_IN_T * modal.G_MM, 0, 0, 0])}
    return S.Frame(pts, elems, restr, loads), kb


def test_problem3_frequencies_match_the_published_benchmark():
    fr, kb = build_problem3(8)
    mm = modal.ModalModel(fr, cutoff_hz=400.0, max_modes=14)
    f = [float(x) for x in mm.f_hz[:10]]
    err = [100 * (a - b) / b for a, b in zip(f, P3_REF_HZ)]
    print("\nflexibility factor", round(kb, 3), "\nmodel    ", [round(x, 2) for x in f], "\nbenchmark", P3_REF_HZ, "\nerror %  ", [round(e, 1) for e in err])
    assert max(abs(e) for e in err) < 2.5 and abs(err[0]) < 1.0


# Printed eigenvectors (report pages "MODAL ANALYSIS", normalised to a unit mass matrix, in inch / sqrt(lb s2/in)), translations X, Y, Z at nodes 4, 8, 13.
P3_EIGENVECTORS = {
    1: {4: (-2.50960e-2, -2.89950e-2, -1.24017e-2), 8: (2.04463e-2, -5.95168e-1, 1.27490e-2), 13: (-3.17135e-2, -5.45620e-1, 2.11523e-2)},
    2: {4: (.152903, -.0330046, -.582740), 8: (.0935723, -.347602, .262320), 13: (.323489, .0379783, .320739)},
    3: {4: (.240552, -.0306954, -.266687), 8: (.220682, -.232807, .116002), 13: (-.534183, .0484124, .194446)},
    4: {4: (.223781, .0776455, -.346277), 8: (.0466849, 1.19416, .108980), 13: (-.0221967, -.0114936, .133092)},
    5: {4: (-.128679, -.00863997, -.994546), 8: (-.108934, -.104188, .0562029), 13: (-.0195165, -.214707, .00655231)},
    6: {4: (.289406, .00284709, .683694), 8: (.187985, .145042, .137384), 13: (.0136040, -.425290, .237698)},
}


def test_problem3_mode_shapes_match_the_printed_eigenvectors():
    """Mode-by-mode shape check against the report's own eigenvector pages (modal assurance criterion on the nine printed translations, sign-free).
    The report's separate participation-factor table disagrees with these pages for modes 1-2 (its mode-1 eigenvector is vertical, its mode-1
    participation horizontal), so the eigenvector pages are the reference."""
    fr, _ = build_problem3(8)
    mm = modal.ModalModel(fr, cutoff_hz=400.0, max_modes=14)
    ids = list(P3)
    unit = math.sqrt(M_LB_S2_IN_T)                                      # model mm / sqrt(tonne) -> report in / sqrt(lb s2/in)
    for k, ref in P3_EIGENVECTORS.items():
        a, b = [], []
        for n, v in ref.items():
            i = ids.index(n)
            p = mm.Phi[6 * i:6 * i + 3, k - 1] * unit
            a += [p[0], p[2], -p[1]]                                     # report X, Y (up), Z
            b += list(v)
        a, b = np.array(a), np.array(b)
        mac = (a @ b) ** 2 / ((a @ a) * (b @ b))
        assert mac > 0.97 and 0.8 < np.linalg.norm(a) / np.linalg.norm(b) < 1.2, (k, mac, np.linalg.norm(a) / np.linalg.norm(b))
