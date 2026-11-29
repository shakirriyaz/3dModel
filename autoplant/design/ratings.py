"""Flange / fitting pressure-temperature ratings.

Built-in table: ASME B16.5 material group 1.1 (carbon steel, e.g. A105 / A216 WCB) working pressure in psig by temperature, as commonly tabulated
(Class 150 ... 2500). **Verify against the standard** and replace through `project.pt_ratings` ({"300": [[temp_c, bar], ...]}) or your spec, especially for
other material groups (stainless, alloy), which have lower ratings and are NOT in this table."""
from __future__ import annotations
import re

TEMPS_C = (38, 100, 150, 200, 250, 300, 325, 350, 375, 400, 425, 450, 475, 500)
_PSI = {
    150:  (285, 260, 230, 200, 170, 140, 125, 110, 95, 80, 65, 50, 35, 20),
    300:  (740, 675, 655, 635, 600, 550, 535, 535, 505, 410, 270, 170, 105, 50),
    600:  (1480, 1350, 1310, 1265, 1200, 1100, 1075, 1065, 1010, 825, 540, 345, 205, 105),
    900:  (2220, 2025, 1965, 1900, 1800, 1650, 1610, 1600, 1515, 1235, 805, 515, 310, 155),
    1500: (3705, 3375, 3270, 3170, 3000, 2745, 2685, 2665, 2530, 2060, 1345, 860, 515, 260),
    2500: (6170, 5625, 5450, 5280, 5000, 4575, 4475, 4440, 4220, 3430, 2245, 1430, 860, 430),
}
PSI_TO_BAR = 0.0689476
CLASSES = tuple(sorted(_PSI))


def class_of(rating: str) -> int | None:
    """'300', '300#', 'CL300', 'Class 300', 'PN50' (-> None) ... -> 300."""
    m = re.search(r"(?:cl(?:ass)?\s*)?(\d{3,4})\s*(?:#|lb)?", (rating or "").lower())
    if m and int(m.group(1)) in _PSI:
        return int(m.group(1))
    return None


def curve(cls: int, override: dict | None = None):
    if override and str(cls) in override:
        return sorted((float(t), float(p)) for t, p in override[str(cls)])
    return [(t, p * PSI_TO_BAR) for t, p in zip(TEMPS_C, _PSI[cls])]


def rating_bar(cls: int, temp_c: float, override: dict | None = None) -> float:
    pts = curve(cls, override)
    if temp_c <= pts[0][0]:
        return pts[0][1]
    if temp_c > pts[-1][0]:
        return 0.0                                              # beyond the table (> 500 C): not rated here
    for (t0, p0), (t1, p1) in zip(pts, pts[1:]):
        if t0 <= temp_c <= t1:
            return p0 + (p1 - p0) * (temp_c - t0) / (t1 - t0)
    return 0.0


def lowest_class_for(p_bar: float, temp_c: float, override: dict | None = None) -> int | None:
    for c in CLASSES:
        if rating_bar(c, temp_c, override) >= p_bar:
            return c
    return None


def is_carbon(material: str) -> bool:
    m = (material or "").lower()
    return not any(k in m for k in ("316", "304", "321", "347", "stainless", "duplex", "inconel", "monel", "alloy", "cr-mo", "p11", "p22", "p91", "hastelloy", "titan"))
