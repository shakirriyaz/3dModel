"""Response-spectrum analysis of one piping network (modal analysis + spectrum + modal combination).

Model: the same beam model as the static analysis. All supports are treated as bilaterally held (rests carry the pipe in both directions, guides hold
laterally, anchors hold everything, springs act with their rate, snubbers hold their axis) - friction and gaps are ignored, as in standard spectrum
analyses. Mass: pipe + content + insulation (the sustained weight per length) + valve masses, lumped at the nodes; rotational DOFs are condensed out
(exact for zero rotary inertia).

Steps: eigenproblem K phi = w^2 M phi -> participation factors for X, Y, Z ground motion -> modal displacement = Gamma * Sa(f) / w^2 -> response
(member end forces, support reactions) per mode -> combination of modes (CQC with equal damping, or SRSS) -> missing-mass (static, ZPA) correction for
the modes above the cut-off -> SRSS of the three directions. Combined results are magnitudes (no sign), as in every spectrum analysis.

Spectrum: your own table of (frequency Hz, acceleration g) for 5 % / project damping, or the generic broad-band placeholder shape below scaled by the
project's `seismic_g` (= peak ground acceleration = ZPA). The vertical spectrum is the horizontal one times `seismic_vertical_ratio`."""
from __future__ import annotations
import math
import numpy as np
from . import solver as S

G_MM = 9810.0
# generic broad-band shape (frequency Hz, amplification of PGA) - PLACEHOLDER, replace with your site / code spectrum
GENERIC_SHAPE = [(0.1, 0.1), (0.3, 0.5), (0.5, 1.0), (1.0, 1.9), (2.0, 2.5), (8.0, 2.5), (16.0, 1.5), (33.0, 1.0), (100.0, 1.0)]


def spectrum_fn(points):
    pts = sorted((float(f), float(a)) for f, a in points)
    lf = np.log([p[0] for p in pts])
    aa = np.array([p[1] for p in pts])

    def fn(f):
        return float(np.interp(math.log(max(f, 1e-6)), lf, aa))
    fn.zpa = pts[-1][1]
    return fn


def builtin_points(pga_g):
    return [(f, a * pga_g) for f, a in GENERIC_SHAPE]


def cqc_matrix(w, zeta):
    r = w[None, :] / w[:, None]
    return 8 * zeta ** 2 * (1 + r) * r ** 1.5 / ((1 - r ** 2) ** 2 + 4 * zeta ** 2 * r * (1 + r) ** 2)


def response_spectrum(fr: S.Frame, spec, zeta=0.05, comb="cqc", vert_ratio=0.667, cutoff_hz=33.0, max_modes=80) -> dict:
    nodes, n = fr.nodes, len(fr.nodes)
    nd = 6 * n
    K = np.zeros((nd, nd))
    edata = []
    for el in fr.elems:
        R, L = S.axes(fr.nodes[el.n1], fr.nodes[el.n2])
        ke = S.local_k(el.E, el.G, el.A, el.I / el.kflex, el.J, L)
        T = S._T(R)
        idx = list(range(6 * el.n1, 6 * el.n1 + 6)) + list(range(6 * el.n2, 6 * el.n2 + 6))
        K[np.ix_(idx, idx)] += T.T @ ke @ T
        edata.append((R, ke, T, idx, L))
    mass = np.zeros(nd)
    for el, (R, ke, T, idx, L) in zip(fr.elems, edata):
        m = el.w_down * L / G_MM / 2.0
        for nn in (el.n1, el.n2):
            mass[6 * nn:6 * nn + 3] += m
    for node, v in fr.loads.items():
        mass[6 * node:6 * node + 3] += max(-float(np.asarray(v)[2]), 0.0) / G_MM
    held = set()
    for r in fr.restraints:
        if r.spring:
            K[6 * r.node + 2, 6 * r.node + 2] += r.k
        for d, h in enumerate(r.fixed):
            if h:
                held.add(6 * r.node + d)
    free = np.array([d for d in range(nd) if d not in held])
    mfree = mass[free]
    master = np.where(mfree > 1e-12)[0]
    slave = np.where(mfree <= 1e-12)[0]
    if len(master) == 0:
        raise ValueError("no mass in the model")
    Kff = K[np.ix_(free, free)]
    Kmm, Kms, Kss = Kff[np.ix_(master, master)], Kff[np.ix_(master, slave)], Kff[np.ix_(slave, slave)]
    if len(slave):
        try:
            X = np.linalg.solve(Kss, Kms.T)
        except np.linalg.LinAlgError as e:
            raise ValueError("pipe model is unstable (insufficient restraints)") from e
        Kred = Kmm - Kms @ X
    else:
        X = np.zeros((0, len(master)))
        Kred = Kmm
    dm = mfree[master]
    Dm = 1.0 / np.sqrt(dm)
    A = Kred * Dm[:, None] * Dm[None, :]
    A = (A + A.T) / 2
    w2, V = np.linalg.eigh(A)
    keep = np.where(w2 > 1e-6)[0]                                  # drop rigid-body / numerically zero modes
    if len(keep) == 0:
        raise ValueError("no flexible modes found")
    w = np.sqrt(w2[keep])
    f_hz = w / (2 * math.pi)
    sel = [i for i in range(len(keep)) if f_hz[i] <= cutoff_hz][:max_modes]
    if not sel:
        sel = [0]
    w, f_hz = w[sel], f_hz[sel]
    Phi_m = V[:, keep[sel]] * Dm[:, None]                           # mass-normalised: phi^T M phi = 1
    nm = len(sel)
    # full-DOF mode vectors
    Phi = np.zeros((nd, nm))
    Phi[free[master], :] = Phi_m
    if len(slave):
        Phi[free[slave], :] = -X @ Phi_m

    def Qvec(u):
        out = []
        for R, ke, T, idx, L in edata:
            f = ke @ (T @ u[idx])
            for e in (0, 1):
                ff = f[6 * e:6 * e + 6]
                out.extend([ff[0], *(R.T @ np.array([0.0, ff[4], ff[5]]))])
        for r in fr.restraints:
            row = np.zeros(6)
            for d, h in enumerate(r.fixed):
                if h:
                    row[d] = K[6 * r.node + d] @ u
            if r.spring:
                row[2] = r.k * u[6 * r.node + 2]
            out.extend(row)
        return np.array(out)

    rho = cqc_matrix(w, zeta) if comb == "cqc" else np.eye(nm)
    totals, fractions = [], []
    ne, nr = len(edata), len(fr.restraints)
    msum = float(sum(mass[6 * i] for i in range(n)))
    sq = 0.0
    for d in range(3):
        r_vec = np.zeros(nd)
        r_vec[d::6] = 1.0
        scale = vert_ratio if d == 2 else 1.0
        Mphi = Phi * mass[:, None]
        gamma = Mphi.T @ r_vec                                        # (nm,)
        frac = float((gamma ** 2).sum() / msum) if msum > 0 else 0.0
        fractions.append(frac)
        Qm = []
        for i in range(nm):
            Sa = spec(f_hz[i]) * scale * G_MM
            Qm.append(Qvec(Phi[:, i] * gamma[i] * Sa / w[i] ** 2))
        Qm = np.array(Qm)
        R2 = np.einsum("ij,ik,jk->k", rho, Qm, Qm) if comb == "cqc" else (Qm ** 2).sum(axis=0)
        R2 = np.maximum(R2, 0.0)
        resid = r_vec * 1.0
        resid = resid - Phi @ gamma                                   # rigid (missing-mass) part of the ground motion
        Fres = mass * resid * spec.zpa * scale * G_MM
        Fres[list(held)] = 0.0
        if np.abs(Fres).max() > 0 and frac < 0.999:
            u = np.zeros(nd)
            u[free] = np.linalg.solve(Kff, Fres[free])
            R2 = R2 + Qvec(u) ** 2
        sq = sq + R2
    tot = np.sqrt(sq)
    k = 0
    elem_q = np.zeros((ne, 2, 4))
    for ei in range(ne):
        for e in (0, 1):
            elem_q[ei, e, :] = tot[k:k + 4]
            k += 4
    react = tot[k:k + 6 * nr].reshape(nr, 6)
    return {"freqs": f_hz.tolist(), "fractions": fractions, "elem_q": elem_q, "react": react, "n_modes": nm, "cutoff_hz": cutoff_hz,
            "missing_mass": any(fr_ < 0.999 for fr_ in fractions), "total_mass_n": msum * G_MM}
