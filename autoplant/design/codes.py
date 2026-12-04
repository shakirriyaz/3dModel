"""Selectable steel design basis for the simplified member / connection checks: `Profile.steel_code` = "EN1993" (default) or "AISC360".

Why an option: the governing code is a client decision. Both bases are SIMPLIFIED hand-calculation level and use the same service loads as input (no load
combinations or load factors are applied - the project applies its own); they differ in the resistance side only:

                       EN1993 (EN 1993-1-1 / -1-8, EN 1992-1-1 bearing)        AISC360 (AISC 360 LRFD, ACI 318 bearing)
 member strength       f_d = fy / gamma_M0 (steel_gamma)                       phi Fy, phi = 0.9
 column buckling       chi, curve b (6.3.1)                                    Fcr / Fy, E3 (0.658^(Fy/Fe) or 0.877 Fe)
 axial + bending       N/(chi A fd) + M/(W fd) <= 1                            H1-1: Pr/Pc + 8/9 Mr/Mc  (Pr/2Pc + Mr/Mc if Pr/Pc < 0.2)
 bolt shear / tension  0.6 fub As / 1.25  /  0.9 fub As / 1.25                 phi Fnv Ab / phi Fnt Ab, phi = 0.75, A325-N (Fnv 372, Fnt 620 MPa), gross area
 bolt interaction      Fv/Fv,Rd + Ft/(1.4 Ft,Rd) <= 1                         (V/phiRnv)^2 + (T/phiRnt)^2 <= 1 (elliptical simplification of J3.7)
 anchors               8.8 as above                                            F1554 Gr 36 style: phi 0.75, Fnt = 0.75 Fu, Fnv = 0.45 Fu, gross area
 bearing on concrete   fjd = beta_j kj fck / gamma_c  (kj = 1.5)                 phi_c 0.85 f'c, phi_c = 0.65  (A2 = A1)
 base plate thickness  t = c sqrt(3 p gamma_M0 / fy)                           t = c sqrt(2 p / (0.9 Fy))
 brace tension         A fd, L/i <= limit                                      phi Fy Ag, L/r <= limit
Not covered by either: beam lateral-torsional buckling, connection-specific limit states (prying, block shear, bearing / tear-out, weld design), seismic detailing."""
from __future__ import annotations
import math

E_MPA = 210000.0
CODES = ("EN1993", "AISC360")
LABEL = {"EN1993": "EN 1993 / EN 1992 (Eurocode), simplified", "AISC360": "AISC 360 LRFD / ACI 318, simplified"}
AISC_FNV, AISC_FNT, AISC_PHI_BOLT, AISC_PHI_C, AISC_PHI_B = 372.0, 620.0, 0.75, 0.65, 0.9
AISC_ANCHOR_FU = 400.0


def code(std) -> str:
    c = getattr(std, "steel_code", "EN1993")
    if c not in CODES:
        raise ValueError(f"steel_code {c!r} not supported; choose one of {CODES}")
    return c


def label(std) -> str:
    return LABEL[code(std)]


def design_strength(std) -> float:
    """Member design strength (MPa) for yielding / bending."""
    return std.steel_fy_mpa / std.steel_gamma if code(std) == "EN1993" else AISC_PHI_B * std.steel_fy_mpa


def chi(lam: float, std) -> float:
    """Column strength reduction vs. yield; lam = sqrt(Fy / Fe) (non-dimensional slenderness)."""
    if code(std) == "EN1993":
        phi = 0.5 * (1 + 0.34 * (lam - 0.2) + lam * lam)
        return min(1.0, 1.0 / (phi + math.sqrt(max(phi * phi - lam * lam, 0.0)))) if lam > 0.2 else 1.0
    q = lam * lam                                                          # Fy / Fe
    return 0.658 ** q if q <= 2.25 else 0.877 / q


def column_utilisation(Nt, M, A_mm2, W_mm3, lam, std) -> float:
    fd = design_strength(std)
    ch = chi(lam, std)
    if code(std) == "EN1993":
        return Nt / (ch * A_mm2 * fd) + M / (W_mm3 * fd)
    pr = Nt / (ch * A_mm2 * fd)
    mr = M / (W_mm3 * fd)
    return pr + 8.0 / 9.0 * mr if pr >= 0.2 else pr / 2.0 + mr


def bolt_resistance(d: int, As_mm2: float, std, anchor: bool = False) -> tuple[float, float]:
    """(shear, tension) design resistance of one bolt (N)."""
    if code(std) == "EN1993":
        fub = std.anchor_bolt_fub_mpa if anchor else std.bolt_fub_mpa
        g = std.anchor_bolt_gamma if anchor else 1.25
        return 0.6 * fub * As_mm2 / g, 0.9 * fub * As_mm2 / g
    Ab = math.pi * d * d / 4.0
    if anchor:
        return AISC_PHI_BOLT * 0.45 * AISC_ANCHOR_FU * Ab, AISC_PHI_BOLT * 0.75 * AISC_ANCHOR_FU * Ab
    return AISC_PHI_BOLT * AISC_FNV * Ab, AISC_PHI_BOLT * AISC_FNT * Ab


def bolt_interaction(V: float, T: float, Fv: float, Ft: float, std) -> float:
    if code(std) == "EN1993":
        return V / Fv + T / (1.4 * Ft)
    return (V / Fv) ** 2 + (T / Ft) ** 2


def bearing_strength(std) -> float:
    """Design bearing pressure on the concrete under the base plate (MPa)."""
    if code(std) == "EN1993":
        return std.base_plate_beta_j * 1.5 * std.concrete_fck_mpa / std.concrete_gamma
    return AISC_PHI_C * 0.85 * std.concrete_fck_mpa


def plate_thickness(c_mm: float, p_mpa: float, std) -> float:
    if code(std) == "EN1993":
        return c_mm * math.sqrt(3 * p_mpa * std.steel_gamma / std.steel_fy_mpa)
    return c_mm * math.sqrt(2 * p_mpa / (AISC_PHI_B * std.steel_fy_mpa))
