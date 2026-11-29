"""ASME B31.3-style stress evaluation (preliminary). Formulas: B31.3 para 302.3.5 and Appendix D (flexibility / SIF of bends and tees)."""
from __future__ import annotations
import math


def bend_h(t: float, R: float, r_mean: float) -> float:
    """Flexibility characteristic of a pipe bend: h = t R / r^2."""
    return t * R / (r_mean ** 2)


def elbow_factors(t: float, R: float, r_mean: float) -> dict:
    h = bend_h(t, R, r_mean)
    return {"h": h, "k": max(1.65 / h, 1.0), "io": max(0.9 / h ** (2 / 3), 1.0), "ii": max(0.75 / h ** (2 / 3), 1.0)}


def tee_factors(t: float, r_mean: float) -> dict:
    """Welded-in branch (no reinforcing pad): h = 4.4 t / r;  io = 0.9 / h^(2/3);  ii = 0.75 io + 0.25."""
    h = 4.4 * t / r_mean
    io = max(0.9 / h ** (2 / 3), 1.0)
    return {"h": h, "k": 1.0, "io": io, "ii": max(0.75 * io + 0.25, 1.0)}


def bending_stress(Mi: float, Mo: float, ii: float, io: float, Z: float) -> float:
    return math.sqrt((ii * Mi) ** 2 + (io * Mo) ** 2) / Z


def sustained(F_ax: float, A: float, Mi: float, Mo: float, ii: float, io: float, Z: float, P: float, d_out: float, t: float) -> float:
    """SL = |F|/A + sqrt((ii Mi)^2 + (io Mo)^2)/Z + P d / (4 t)   (P in MPa)."""
    return abs(F_ax) / A + bending_stress(Mi, Mo, ii, io, Z) + P * d_out / (4.0 * t)


def expansion(Mi: float, Mo: float, Mt: float, ii: float, io: float, Z: float, axial: float = 0.0) -> float:
    """SE = sqrt((Sb + Sax)^2 + 4 St^2), Sb = sqrt((ii Mi)^2+(io Mo)^2)/Z, St = Mt/(2 Z).
    Sax (thermal axial stress range) is NOT part of the strict B31.3 formula; including it is conservative and is a profile option."""
    sb = bending_stress(Mi, Mo, ii, io, Z) + axial
    st = abs(Mt) / (2.0 * Z)
    return math.sqrt(sb * sb + 4.0 * st * st)


def allowable_expansion(Sc: float, Sh: float, SL: float, f: float = 1.0) -> float:
    """SA = f [1.25 (Sc + Sh) - SL]  (B31.3 302.3.5(d), when SL < Sh the unused sustained margin is added)."""
    return f * (1.25 * (Sc + Sh) - SL)


# ------------------------------------------------------------------ code selection
class Rule:
    """Stress-code rules used by the analysis. name: B31.3 (default) | B31.1 | EN13480 | B31.4 | B31.8.

    * B31.3  - SL = |F|/A + sqrt((ii Mi)^2+(io Mo)^2)/Z + P d/4t <= Sh ;  SA = f[1.25(Sc+Sh) - SL] ;  occasional k = std.occasional_factor (1.33)
    * B31.1  - SL = P d/4t + 0.75 i M/Z (0.75 i not below 1) <= Sh ;  SA = f[1.25 Sc + 0.25 Sh + (Sh - SL)] (= B31.3 for f = 1) ;  occasional k = 1.15
    * EN13480 - same formulas as B31.1 (EN 13480-3 12.3, with the design stresses f_h, f_c supplied as the material's Sh, Sc) ;  k = 1.15
    * B31.4 / B31.8 (pipelines) - SL <= 0.75 x 0.72 SMYS (B31.4) / 0.75 F SMYS (B31.8) ;  SE <= 0.72 SMYS ;  occasional up to 0.8 SMYS (k = 0.8 / limit)
    Allowable stresses for B31.1 / EN come from the material table (import yours); pipeline codes use the project's SMYS (placeholder 245 MPa)."""
    NAMES = ("B31.3", "B31.1", "EN13480", "B31.4", "B31.8")

    def __init__(self, name="B31.3", smys=245.0, design_factor=0.72):
        if name not in self.NAMES:
            raise ValueError(f"unknown stress code {name!r}")
        self.name, self.smys, self.F = name, smys, design_factor

    @property
    def pipeline(self):
        return self.name in ("B31.4", "B31.8")

    def sustained(self, F_ax, A, Mi, Mo, ii, io, Z, P, d_out, t):
        if self.name in ("B31.1", "EN13480"):
            a_i, a_o = max(0.75 * ii, 1.0), max(0.75 * io, 1.0)
            return P * d_out / (4.0 * t) + math.sqrt((a_i * Mi) ** 2 + (a_o * Mo) ** 2) / Z
        return sustained(F_ax, A, Mi, Mo, ii, io, Z, P, d_out, t)

    def sus_limit(self, Sh):
        if self.name == "B31.4":
            return 0.75 * 0.72 * self.smys
        if self.name == "B31.8":
            return 0.75 * self.F * self.smys
        return Sh

    def allowable_expansion(self, Sc, Sh, SL, f=1.0):
        if self.pipeline:
            return 0.72 * self.smys
        return allowable_expansion(Sc, Sh, SL, f)

    def occ_k(self, std):
        if self.pipeline:
            return 0.8 * self.smys / self.sus_limit(0.0)
        return 1.15 if self.name in ("B31.1", "EN13480") else std.occasional_factor


def rule_for(prj) -> Rule:
    return Rule(getattr(prj, "stress_code", "B31.3"), getattr(prj, "smys_mpa", 245.0), getattr(prj, "design_factor", 0.72))


def cycle_factor(n_cycles: int) -> float:
    """B31.3 302.3.5(c): f = 6 N^-0.2 (1.0 up to 7000 full cycles, never below 0.15)."""
    return max(0.15, min(1.0, 6.0 * max(float(n_cycles), 1.0) ** -0.2))
