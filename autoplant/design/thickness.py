"""Pressure design wall thickness and standard schedules.

Straight pipe under internal pressure, ASME B31.3 para 304.1.2 (3a):   t = P D / (2 (S E W + P Y))
Minimum required thickness tm = t + c (corrosion / erosion / thread allowance); the nominal wall must satisfy  t_nom x (1 - mill tolerance) >= tm
(12.5 % for seamless pipe to ASME B36.10, unless your spec says otherwise).
P is the design pressure (barg -> MPa), S the allowable stress at the design temperature, E the quality (longitudinal joint) factor,
W the weld joint strength reduction factor (1 below the creep range), Y the coefficient of Table 304.1.1.
Other codes use the same shape of formula with their own allowable stress: pass `rule` to select the allowable (see autoplant.stress.code)."""
from __future__ import annotations
import math

# nominal wall (mm) by NPS for the common schedules, ASME B36.10M as commonly tabulated (verify against your pipe standard)
SCHEDULES = {
    "40":  {0.5: 2.77, 0.75: 2.87, 1: 3.38, 1.5: 3.68, 2: 3.91, 3: 5.49, 4: 6.02, 6: 7.11, 8: 8.18, 10: 9.27, 12: 10.31, 14: 11.13, 16: 12.70, 18: 14.27, 20: 15.09, 24: 17.48},
    "80":  {0.5: 3.73, 0.75: 3.91, 1: 4.55, 1.5: 5.08, 2: 5.54, 3: 7.62, 4: 8.56, 6: 10.97, 8: 12.70, 10: 15.09, 12: 17.48, 14: 19.05, 16: 21.44, 18: 23.83, 20: 26.19, 24: 30.96},
    "160": {0.5: 4.78, 0.75: 5.56, 1: 6.35, 1.5: 7.14, 2: 8.74, 3: 11.13, 4: 13.49, 6: 18.26, 8: 23.01, 10: 28.58, 12: 33.32, 14: 35.71, 16: 40.49, 18: 45.24, 20: 50.01, 24: 59.54},
}
MILL_TOLERANCE = 0.125


def y_coefficient(temp_c: float, austenitic: bool = False) -> float:
    """Table 304.1.1 (ductile ferritic / austenitic steels)."""
    if austenitic:
        return 0.4 if temp_c <= 566 else (0.4 if temp_c <= 593 else 0.5)
    if temp_c <= 482:
        return 0.4
    return 0.5 if temp_c <= 510 else 0.7


def required_thickness(p_bar: float, od_mm: float, s_mpa: float, temp_c: float, quality: float = 1.0, w: float = 1.0, austenitic: bool = False) -> float:
    """Pressure design thickness t (mm), before allowances."""
    p = max(p_bar, 0.0) * 0.1
    if p <= 0:
        return 0.0
    return p * od_mm / (2.0 * (s_mpa * quality * w + p * y_coefficient(temp_c, austenitic)))


def nominal_required(t_pressure: float, allowance: float, tol: float = MILL_TOLERANCE) -> float:
    """Nominal wall that leaves tm = t + c after the mill tolerance."""
    return (t_pressure + allowance) / (1.0 - tol)


def schedule_for(nps: float, t_nom_required: float) -> tuple[str, float] | None:
    """Lightest listed schedule whose wall covers the requirement, or None if even Sch 160 is not enough."""
    best = None
    for name, tbl in SCHEDULES.items():
        w = tbl.get(nps)
        if w is None and tbl:
            near = min(tbl, key=lambda k: abs(k - nps))
            w = tbl[near]
        if w is not None and w >= t_nom_required - 1e-9 and (best is None or w < best[1]):
            best = (f"Sch {name}", w)
    return best


def max_pressure(wall_nom: float, od_mm: float, s_mpa: float, temp_c: float, allowance: float, quality: float = 1.0, austenitic: bool = False, tol: float = MILL_TOLERANCE) -> float:
    """Maximum allowable working pressure (barg) of the nominal wall:  P = 2 S E W t / (D - 2 t Y)  with t = t_nom (1 - tol) - c."""
    t = wall_nom * (1.0 - tol) - allowance
    if t <= 0:
        return 0.0
    y = y_coefficient(temp_c, austenitic)
    return 10.0 * 2.0 * s_mpa * quality * t / (od_mm - 2.0 * t * y)
