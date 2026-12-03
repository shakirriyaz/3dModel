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


class ModalModel:
    """Modes of one frame (see the module docstring for the model); also gives static solutions and linear response extraction."""

    def __init__(self, fr: S.Frame, cutoff_hz=33.0, max_modes=80):
        self.fr = fr
        nodes, n = fr.nodes, len(fr.nodes)
        self.n, self.nd = n, 6 * n
        nd = self.nd
        K = np.zeros((nd, nd))
        self.edata = []
        for el in fr.elems:
            R, L = S.axes(fr.nodes[el.n1], fr.nodes[el.n2])
            ke = S.local_k(el.E, el.G, el.A, el.I / el.kflex, el.J, L, S.shear_phi(el, L))
            T = S._T(R)
            idx = list(range(6 * el.n1, 6 * el.n1 + 6)) + list(range(6 * el.n2, 6 * el.n2 + 6))
            K[np.ix_(idx, idx)] += T.T @ ke @ T
            self.edata.append((R, ke, T, idx, L))
        mass = np.zeros(nd)
        for el, (R, ke, T, idx, L) in zip(fr.elems, self.edata):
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
        self.K, self.mass, self.held = K, mass, held
        free = np.array([d for d in range(nd) if d not in held])
        self.free = free
        mfree = mass[free]
        master = np.where(mfree > 1e-12)[0]
        slave = np.where(mfree <= 1e-12)[0]
        if len(master) == 0:
            raise ValueError("no mass in the model")
        Kff = K[np.ix_(free, free)]
        self.Kff = Kff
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
        w2, V = np.linalg.eigh((A + A.T) / 2)
        keep = np.where(w2 > 1e-6)[0]                                  # drop rigid-body / numerically zero modes
        if len(keep) == 0:
            raise ValueError("no flexible modes found")
        w = np.sqrt(w2[keep])
        f_hz = w / (2 * math.pi)
        sel = [i for i in range(len(keep)) if f_hz[i] <= cutoff_hz][:max_modes] or [0]
        self.w, self.f_hz = w[sel], f_hz[sel]
        Phi_m = V[:, keep[sel]] * Dm[:, None]                           # mass-normalised: phi^T M phi = 1
        self.nm = len(sel)
        Phi = np.zeros((nd, self.nm))
        Phi[free[master], :] = Phi_m
        if len(slave):
            Phi[free[slave], :] = -X @ Phi_m
        self.Phi = Phi
        self.msum = float(sum(mass[6 * i] for i in range(n)))
        self.ne, self.nr = len(self.edata), len(fr.restraints)
        self.ncomp = self.ne * 8 + self.nr * 6

    def static(self, F):
        u = np.zeros(self.nd)
        Ff = np.array(F, float)[self.free]
        if np.abs(Ff).max() > 0:
            u[self.free] = np.linalg.solve(self.Kff, Ff)
        return u

    def Qvec(self, u):
        out = []
        for R, ke, T, idx, L in self.edata:
            f = ke @ (T @ u[idx])
            for e in (0, 1):
                ff = f[6 * e:6 * e + 6]
                out.extend([ff[0], *(R.T @ np.array([0.0, ff[4], ff[5]]))])
        for r in self.fr.restraints:
            row = np.zeros(6)
            for d, h in enumerate(r.fixed):
                if h:
                    row[d] = self.K[6 * r.node + d] @ u
            if r.spring:
                row[2] = r.k * u[6 * r.node + 2]
            out.extend(row)
        return np.array(out)

    def split(self, vec):
        """(elem_q (ne,2,4), react (nr,6)) from a Qvec-ordered vector."""
        k = self.ne * 8
        return np.asarray(vec[:k]).reshape(self.ne, 2, 4), np.asarray(vec[k:k + 6 * self.nr]).reshape(self.nr, 6)


def response_spectrum(fr: S.Frame, spec, zeta=0.05, comb="cqc", vert_ratio=0.667, cutoff_hz=33.0, max_modes=80) -> dict:
    m = ModalModel(fr, cutoff_hz, max_modes)
    w, f_hz, Phi, nm, nd, mass, held = m.w, m.f_hz, m.Phi, m.nm, m.nd, m.mass, m.held
    rho = cqc_matrix(w, zeta) if comb == "cqc" else np.eye(nm)
    fractions = []
    sq = 0.0
    for d in range(3):
        r_vec = np.zeros(nd)
        r_vec[d::6] = 1.0
        scale = vert_ratio if d == 2 else 1.0
        gamma = (Phi * mass[:, None]).T @ r_vec                       # (nm,)
        frac = float((gamma ** 2).sum() / m.msum) if m.msum > 0 else 0.0
        fractions.append(frac)
        Qm = np.array([m.Qvec(Phi[:, i] * gamma[i] * spec(f_hz[i]) * scale * G_MM / w[i] ** 2) for i in range(nm)])
        R2 = np.einsum("ij,ik,jk->k", rho, Qm, Qm) if comb == "cqc" else (Qm ** 2).sum(axis=0)
        R2 = np.maximum(R2, 0.0)
        Fres = mass * (r_vec - Phi @ gamma) * spec.zpa * scale * G_MM  # rigid (missing-mass) part of the ground motion
        Fres[list(held)] = 0.0
        if np.abs(Fres).max() > 0 and frac < 0.999:
            R2 = R2 + m.Qvec(m.static(Fres)) ** 2
        sq = sq + R2
    elem_q, react = m.split(np.sqrt(sq))
    return {"freqs": f_hz.tolist(), "fractions": fractions, "elem_q": elem_q, "react": react, "n_modes": nm, "cutoff_hz": cutoff_hz,
            "missing_mass": any(fr_ < 0.999 for fr_ in fractions), "total_mass_n": m.msum * G_MM}
