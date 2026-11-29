"""Stress report outputs (JSON for the workspace, CSV and Markdown for people) incl. the assumptions every result rests on."""
from __future__ import annotations
import csv, io
from ..model import Project

ASSUMPTIONS = [
    "PRELIMINARY analysis for support/flexibility screening - not a certified stress analysis; verify critical lines in your stress tool.",
    "Code basis: the selected stress code (B31.3 default; B31.1, EN 13480, B31.4, B31.8 - see the README for what each does): sustained and expansion checks with SIFs / flexibility per B31.3 Appendix D (bends, welded tees).",
    "Load cases: SUS = weight (pipe + operating content + insulation + valve weights) with pressure stress Pd/4t added; OPE = SUS + thermal growth; EXP = OPE - SUS.",
    "Expansion stress includes the thermal axial stress range (conservative; the strict B31.3 formula omits it) - profile option.",
    "Equipment nozzles and boundary connections are rigid anchors (equipment growth and nozzle flexibility ignored). No support friction, gaps or settlements.",
    "Rest supports are one-way (lift-off is detected); guides restrain the horizontal axis normal to the pipe; anchors fix all six DOF.",
    "Elbows are two bars with the B31.3 flexibility factor; valves are modelled five times stiffer than pipe. Cold modulus is used throughout.",
    "Occasional cases are only those set in the project (static-equivalent seismic, static wind drag, screening relief-valve thrust; none otherwise); time-history events and hydrotest only when defined / switched on (yield strength is not in the material table, so its limit is a proxy); no surge/water-hammer or cyclic cases. Spring and snubber catalogues are generic placeholders. Material data are indicative unless a `materials` table was imported.",
]


def data(prj: Project, res, log) -> dict:
    lines = {}
    for lid, ls in res.lines.items():
        lines[lid] = {"ok": bool(ls.ok), "note": ls.note, "temp_c": ls.temp_c, "pressure_bar": ls.pressure_bar, "sh_mpa": round(ls.sh, 1), "sc_mpa": round(ls.sc, 1),
                      "r_sus": round(float(ls.r_sus), 4), "r_exp": round(float(ls.r_exp), 4), "r_occ": round(float(ls.r_occ), 4), "r_hydro": round(float(ls.r_hydro), 4), "sag_mm": round(float(ls.sag_mm), 2), "growth_mm": round(float(ls.max_growth_mm), 1),
                      "material_source": ls.material_source,
                      "nodes": [{"p": list(n.p), "r_sus": round(float(n.r_sus), 3), "r_exp": round(float(n.r_exp), 3), "disp": list(n.disp), "kind": n.kind} for n in ls.nodes]}
    supports = {t: {k: (round(float(v), 1) if isinstance(v, float) else v) for k, v in s.items()} for t, s in res.supports.items()}
    return {"joints": res.joints, "modal": res.modal, "transients": res.transients, "lines": lines, "supports": supports, "nozzles": res.nozzles, "loop": log, "failed_networks": res.failed_networks,
            "assumptions": ASSUMPTIONS, "external": {"source": (prj.stress_external or {}).get("source")}}


def rows(prj: Project, res) -> list[dict]:
    out = []
    for lid, ls in sorted(res.lines.items()):
        out.append({"line": lid, "design_temp_c": "" if ls.temp_c is None else ls.temp_c, "pressure_bar": ls.pressure_bar,
                    "sustained_ratio": round(float(ls.r_sus), 3), "expansion_ratio": round(float(ls.r_exp), 3), "occasional_ratio": round(float(ls.r_occ), 3) if res.occ_enabled else "", "hydrotest_ratio": round(float(ls.r_hydro), 3) if res.hydro_enabled else "", "sag_mm": round(float(ls.sag_mm), 2),
                    "max_growth_mm": round(float(ls.max_growth_mm), 1), "Sh_MPa": round(ls.sh, 1), "status": "OK" if ls.ok else ("NOT SOLVED" if ls.note else "FAIL"),
                    "material_data": ls.material_source})
    return out


def csv_text(rs: list[dict]) -> str:
    if not rs:
        return ""
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=list(rs[0]))
    w.writeheader()
    w.writerows(rs)
    return buf.getvalue()


def markdown(prj: Project, res, log) -> str:
    rs = rows(prj, res)
    fail = [r for r in rs if r["status"] != "OK"]
    out = [f"# Stress report - {prj.name}", "", f"Lines analysed: {len(rs)} - failing: {len(fail)}", ""]
    out += ["| Line | T C | P bar | SL/Sh | SE/SA | Sag mm | Growth mm | Status |", "|---|---|---|---|---|---|---|---|"]
    out += [f"| {r['line']} | {r['design_temp_c']} | {r['pressure_bar']} | {r['sustained_ratio']} | {r['expansion_ratio']} | {r['sag_mm']} | {r['max_growth_mm']} | {r['status']} |" for r in rs]
    if log:
        out += ["", "## Support changes made by the stress loop", ""] + [f"- {e['line']}: {e['action']} (worst ratio {e['worst_before']} -> {e['worst_after']})" for e in log]
    spr = [(t_, v) for t_, v in sorted(res.supports.items()) if v["kind"] in ("spring", "constant")]
    if spr:
        out += ["", "## Spring and constant-effort supports (design from the stress model)", "", "| Tag | Line | Type | Code | Hot kN | Cold kN | Rate N/mm | Travel mm | Variability |", "|---|---|---|---|---|---|---|---|---|"]
        out += [f"| {t_} | {v['line']} | {v['kind']} | {v.get('code', '')} | {v.get('hot_load_n', 0) / 1000:.2f} | {v.get('cold_load_n', 0) / 1000:.2f} | {v.get('rate', 0):.1f} | {v.get('travel_mm', 0):+.1f} | {v.get('variability', 0):.0%} |" for t_, v in spr]
    snub = [(t_, v) for t_, v in sorted(res.supports.items()) if v["kind"] == "snubber"]
    if snub:
        out += ["", "## Snubbers (occasional loads)", "", "| Tag | Line | Axis | Occasional load kN | Thermal travel along axis mm |", "|---|---|---|---|---|"]
        out += [f"| {t_} | {v['line']} | {v['axis'].upper()} | {v['occ_load_n'] / 1000:.2f} | {v['travel_axis_mm']:.1f} |" for t_, v in snub]
    if res.modal:
        out += ["", "## Response spectrum - modal results", "", "| Network | Modes | Cut-off Hz | f1 Hz | f2 Hz | f3 Hz | Mass X | Mass Y | Mass Z |", "|---|---|---|---|---|---|---|---|---|"]
        for m in res.modal:
            fq = (m["freqs"] + [0, 0, 0])[:3]
            out.append(f"| {m['network']} | {m['n_modes']} | {m['cutoff_hz']:g} | {fq[0]:.2f} | {fq[1]:.2f} | {fq[2]:.2f} | {m['mass_fraction']['x']:.0%} | {m['mass_fraction']['y']:.0%} | {m['mass_fraction']['z']:.0%} |")
    if res.transients:
        out += ["", "## Time-history / water hammer events", "", "| Event | Type | Line | Wave speed m/s | Full surge bar | Surge bar (this closure) | Duration s | Peak dynamic stress MPa |", "|---|---|---|---|---|---|---|---|"]
        out += [f"| {x['id']} | {x['type']} | {x['line']} | {x.get('wave_speed_ms', '')} | {x.get('dp_full_bar', '')} | {x.get('dp_peak_bar', '')} | {x['duration_s']} | {x['peak_dynamic_stress_mpa']} |" for x in res.transients]
    if res.joints:
        out += ["", "## Expansion joints", "", "| Line | s m | Axial mm | Lateral mm | Capacity mm | Thrust kN | Rate N/mm |", "|---|---|---|---|---|---|---|"]
        out += [f"| {j['line']} | {j['s'] / 1000:.1f} | {j['axial_mm']:+.1f} | {j['lateral_mm']:.1f} | {j['capacity_mm']:g} | {j['thrust_n'] / 1000:.1f} | {j['rate_n_mm']:g} |" for j in res.joints]
    if res.occ_notes:
        out += ["", "## Notes", ""] + [f"- {n}" for n in res.occ_notes]
    if res.nozzles:
        top = sorted(res.nozzles, key=lambda n: -n["F_ope_n"])[:10]
        out += ["", "## Highest nozzle loads (operating, rigid-anchor assumption)", "", "| Line | Nozzle | F kN | M kNm |", "|---|---|---|---|"]
        out += [f"| {n['line']} | {n['ref']} | {n['F_ope_n'] / 1000:.2f} | {n['M_ope_nm'] / 1000:.2f} |" for n in top]
    out += ["", "## Assumptions", ""] + [f"- {a}" for a in ASSUMPTIONS]
    return "\n".join(out) + "\n"
