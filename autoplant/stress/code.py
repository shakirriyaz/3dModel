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
