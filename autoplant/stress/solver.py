"""3D frame solver (Euler-Bernoulli beams, 6 DOF per node) with unilateral supports.
Units: N, mm, rad. Used for piping: elements carry axial force, torsion and bending in both planes."""
from __future__ import annotations
import math
from dataclasses import dataclass, field
import numpy as np


@dataclass
class Elem:
    n1: int
    n2: int
    E: float                 # N/mm2
    A: float                 # mm2
    I: float                 # mm4 (bending, both axes)
    nu: float = 0.3
    kflex: float = 1.0       # flexibility factor: bending stiffness is divided by this (elbows)
    w_down: float = 0.0      # distributed weight load, N/mm, acting in -Z
    eps_th: float = 0.0      # free thermal strain (alpha * dT)
    w_x: float = 0.0         # distributed horizontal load (inertia / seismic), N/mm, global +X
    w_y: float = 0.0         # same, global +Y
    shear: float = 0.0       # shear area factor kappa (A_s = kappa*A, thin tube ~0.5); 0 = no shear deformation (Euler-Bernoulli)

    @property
    def J(self):
        return 2.0 * self.I

    @property
    def G(self):
        return self.E / (2 * (1 + self.nu))


@dataclass
class Restraint:
    node: int
    fixed: tuple = (True,) * 6          # which DOFs are held (ux,uy,uz,rx,ry,rz)
    unilateral_z: bool = False          # DOF z only pushes up (rest): released when the pipe lifts off
    tag: str = ""
    spring: bool = False                # vertical spring / constant-effort support: pushes up with  preload - k * u_z
    k: float = 0.0                      # spring rate (N/mm); 0 = constant-effort support
    preload: float = 0.0                # force on the pipe at u_z = 0 (N, up)


@dataclass
class Frame:
    nodes: list
    elems: list
    restraints: list
    loads: dict = field(default_factory=dict)       # node -> 6-vector of applied nodal loads (N, N*mm)


@dataclass
class Result:
    u: np.ndarray                    # (n,6)
    reactions: dict                  # restraint index -> 6-vector (force the support applies on the pipe)
    end_forces: list                 # per element: 12-vector, LOCAL element end forces on the element
    active: dict                     # restraint index -> bool (unilateral supports in contact)
    axes: list                       # per element 3x3 local->global rotation (rows = local axes)
    iterations: int = 1


def shear_phi(el, L):
    """Timoshenko shear parameter 12 E I / (kappa G A L^2) of an element (0 when shear deformation is not requested)."""
    return 12.0 * el.E * (el.I / el.kflex) / (el.shear * el.G * el.A * L * L) if el.shear > 0 else 0.0


def local_k(E, G, A, I, J, L, phi=0.0):
    k = np.zeros((12, 12))
    a = E * A / L
    k[0, 0] = k[6, 6] = a
    k[0, 6] = k[6, 0] = -a
    t = G * J / L
    k[3, 3] = k[9, 9] = t
    k[3, 9] = k[9, 3] = -t
    b = E * I / L ** 3
    for (v1, r1, v2, r2, s) in ((1, 5, 7, 11, 1.0), (2, 4, 8, 10, -1.0)):
        d = 1.0 + phi
        k[v1, v1] = k[v2, v2] = 12 * b / d
        k[v1, v2] = k[v2, v1] = -12 * b / d
        k[v1, r1] = k[r1, v1] = 6 * b * L * s / d
        k[v1, r2] = k[r2, v1] = 6 * b * L * s / d
        k[r1, v2] = k[v2, r1] = -6 * b * L * s / d
        k[v2, r2] = k[r2, v2] = -6 * b * L * s / d
        k[r1, r1] = k[r2, r2] = (4 + phi) * b * L * L / d
        k[r1, r2] = k[r2, r1] = (2 - phi) * b * L * L / d
    return k


def axes(p1, p2):
    d = np.array(p2, float) - np.array(p1, float)
    L = np.linalg.norm(d)
    ex = d / L
    ref = np.array([0.0, 0.0, 1.0]) if abs(ex[2]) < 0.99 else np.array([1.0, 0.0, 0.0])
    ey = np.cross(ref, ex)
    ey /= np.linalg.norm(ey)
    ez = np.cross(ex, ey)
    return np.array([ex, ey, ez]), L


def _T(R):
    T = np.zeros((12, 12))
    for i in range(4):
        T[3 * i:3 * i + 3, 3 * i:3 * i + 3] = R
    return T


def _fixed_end_local(el: Elem, R, L):
    """Equivalent nodal loads (local) of weight + free thermal strain."""
    f = np.zeros(12)
    q = R @ np.array([el.w_x, el.w_y, -el.w_down])    # distributed load in local axes
    f[0] += q[0] * L / 2
    f[6] += q[0] * L / 2
    f[1] += q[1] * L / 2
    f[7] += q[1] * L / 2
    f[5] += q[1] * L ** 2 / 12
    f[11] -= q[1] * L ** 2 / 12
    f[2] += q[2] * L / 2
    f[8] += q[2] * L / 2
    f[4] -= q[2] * L ** 2 / 12
    f[10] += q[2] * L ** 2 / 12
    ea = el.E * el.A * el.eps_th                       # restrained thermal expansion
    f[0] -= ea
    f[6] += ea
    return f


def solve(fr: Frame, weight=True, thermal=True, max_iter=40, accel=(0.0, 0.0, 0.0), extra=None) -> Result:
    """accel = (ax, ay, az) in g: inertial (static-equivalent seismic) loads on all weight - horizontal ax/ay, az added to the weight factor.
    extra = {node: 6-vector} additional nodal loads (e.g. relief-valve thrust)."""
    n = len(fr.nodes)
    nd = 6 * n
    K = np.zeros((nd, nd))
    F = np.zeros(nd)
    Rm, Ls, kes, feqs = [], [], [], []
    for el in fr.elems:
        R, L = axes(fr.nodes[el.n1], fr.nodes[el.n2])
        ke = local_k(el.E, el.G, el.A, el.I / el.kflex, el.J, L, shear_phi(el, L))
        T = _T(R)
        idx = list(range(6 * el.n1, 6 * el.n1 + 6)) + list(range(6 * el.n2, 6 * el.n2 + 6))
        K[np.ix_(idx, idx)] += T.T @ ke @ T
        wd = el.w_down if weight else 0.0
        e2 = Elem(el.n1, el.n2, el.E, el.A, el.I, el.nu, el.kflex, wd * (1.0 + accel[2]), el.eps_th if thermal else 0.0, el.w_x + wd * accel[0], el.w_y + wd * accel[1], el.shear)
        fe = _fixed_end_local(e2, R, L)
        F[idx] += T.T @ fe
        Rm.append(R), Ls.append(L), kes.append(ke), feqs.append(fe)
    for node, v in fr.loads.items():
        v = np.asarray(v, float)
        F[6 * node:6 * node + 6] += v
        if any(accel):
            W = -v[2]
            F[6 * node] += accel[0] * W
            F[6 * node + 1] += accel[1] * W
            F[6 * node + 2] += v[2] * accel[2]
    for node, v in (extra or {}).items():
        F[6 * node:6 * node + 6] += np.asarray(v, float)
    Kb, Fb = K.copy(), F.copy()                                  # without springs (reactions are computed against these)
    springs = [(i, r) for i, r in enumerate(fr.restraints) if r.spring]
    for i, r in springs:
        K[6 * r.node + 2, 6 * r.node + 2] += r.k
        F[6 * r.node + 2] += r.preload
    # restraints: bilateral ones always hold; unilateral rests hold only while they push up
    active = {i: True for i, r in enumerate(fr.restraints)}
    it = 0
    for it in range(1, max_iter + 1):
        fixed = set()
        for i, r in enumerate(fr.restraints):
            if not active[i]:
                continue
            for d, hold in enumerate(r.fixed):
                if hold:
                    fixed.add(6 * r.node + d)
        free = [d for d in range(nd) if d not in fixed]
        u = np.zeros(nd)
        if free:
            Kff = K[np.ix_(free, free)]
            try:
                u[free] = np.linalg.solve(Kff, F[free])
            except np.linalg.LinAlgError as e:
                raise ValueError("pipe model is unstable (insufficient restraints)") from e
        # equilibrium at a held DOF: K u = F + R  ->  support force on the pipe R = K u - F (positive z = pushes up)
        sup = Kb @ u - Fb
        for _, r in springs:
            sup[6 * r.node + 2] -= r.preload - r.k * u[6 * r.node + 2]
        changed = False
        for i, r in enumerate(fr.restraints):
            if not r.unilateral_z:
                continue
            dz = 6 * r.node + 2
            if active[i] and sup[dz] < -1e-9:              # support would have to pull the pipe down -> lift-off
                active[i] = False
                changed = True
            elif not active[i] and u[dz] < -1e-9:          # pipe has moved down onto the support
                active[i] = True
                changed = True
        if not changed:
            break
    reactions = {}
    sup = Kb @ u - Fb
    for _, r in springs:
        sup[6 * r.node + 2] -= r.preload - r.k * u[6 * r.node + 2]
    for i, r in enumerate(fr.restraints):
        if r.spring:
            reactions[i] = np.array([0.0, 0.0, r.preload - r.k * u[6 * r.node + 2], 0.0, 0.0, 0.0])
        else:
            reactions[i] = sup[6 * r.node:6 * r.node + 6].copy() if active[i] else np.zeros(6)
    end_forces = []
    for el, R, ke, fe in zip(fr.elems, Rm, kes, feqs):
        T = _T(R)
        idx = list(range(6 * el.n1, 6 * el.n1 + 6)) + list(range(6 * el.n2, 6 * el.n2 + 6))
        end_forces.append(ke @ (T @ u[idx]) - fe)
    return Result(u.reshape(n, 6), reactions, end_forces, active, Rm, it)
