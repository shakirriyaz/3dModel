"""Material data for pipe stress. The built-in tables are INDICATIVE (typical carbon steel / 316L trends) - replace them by importing
your code tables as the spec's `materials` table (material, temp_c, e_mpa, alpha, sh_mpa, sc_mpa)."""
from __future__ import annotations
import math
from ..spec import MaterialPoint

# temp C, E MPa, mean alpha (20C->T) 1e-6/C, Sh MPa
_CS = [(20, 203000, 11.5, 138), (100, 200000, 11.9, 138), (150, 197500, 12.2, 138), (200, 195000, 12.5, 138), (250, 191500, 12.8, 131),
       (300, 188000, 13.0, 121), (350, 184500, 13.3, 115), (400, 181000, 13.6, 105)]
_SS = [(20, 195000, 15.9, 115), (100, 191000, 16.2, 115), (150, 189000, 16.5, 112), (200, 186000, 16.9, 108), (250, 183000, 17.2, 105),
       (300, 181000, 17.5, 102), (350, 178000, 17.7, 100), (400, 176000, 17.9, 98)]
BUILTIN = {"carbon steel (indicative)": [MaterialPoint(temp_c=t, e_mpa=e, alpha=a, sh_mpa=s, sc_mpa=_CS[0][3]) for t, e, a, s in _CS],
           "stainless 316L (indicative)": [MaterialPoint(temp_c=t, e_mpa=e, alpha=a, sh_mpa=s, sc_mpa=_SS[0][3]) for t, e, a, s in _SS]}


def table_for(material: str, imported: list | None = None) -> tuple[list, str]:
    if imported:
        return imported, "imported"
    m = (material or "").lower()
    if any(k in m for k in ("316", "304", "stainless", "ss ")):
        return BUILTIN["stainless 316L (indicative)"], "builtin (indicative)"
    return BUILTIN["carbon steel (indicative)"], "builtin (indicative)"


def _interp(tbl, T, attr):
    if T <= tbl[0].temp_c:
        return getattr(tbl[0], attr)
    if T >= tbl[-1].temp_c:
        return getattr(tbl[-1], attr)
    for a, b in zip(tbl, tbl[1:]):
        if a.temp_c <= T <= b.temp_c:
            f = (T - a.temp_c) / (b.temp_c - a.temp_c)
            return getattr(a, attr) + f * (getattr(b, attr) - getattr(a, attr))


def properties(tbl, T: float) -> dict:
    """E (MPa), mean alpha from 20 C (1/C), hot allowable Sh and cold allowable Sc (MPa) at temperature T."""
    sc = tbl[0].sc_mpa if tbl[0].sc_mpa else tbl[0].sh_mpa
    return {"E": _interp(tbl, T, "e_mpa"), "alpha": _interp(tbl, T, "alpha") * 1e-6, "Sh": _interp(tbl, T, "sh_mpa"), "Sc": sc,
            "E_cold": tbl[0].e_mpa}
