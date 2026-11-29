"""Pressure-relief valve sizing (API 520 Part I, conventional valve, single-phase) and the discharge reaction force.

Gas / vapour, critical or sub-critical flow:   A = 13160 W / (C Kd P1 Kb Kc) sqrt(T Z / M)           (W kg/h, P1 kPa abs, T K, A mm2; sub-critical: C -> F2 form)
Steam:                                         A = 190.5 W / (P1 Kd Kb Kc Kn Ksh)                     (Kn = 1 up to 10.3 MPa, Ksh = 1 saturated - conservative for superheat)
Liquid:                                        A = 11.78 Q / (Kd Kw Kc Kv) sqrt(G / (P1 - P2))        (Q L/min, P kPa gauge), Kv from the Reynolds number
C = 520 sqrt(k (2/(k+1))^((k+1)/(k-1))).  Kd = 0.975 (gas, steam) / 0.65 (liquid); Kb = 1 (conventional valve with constant back pressure < 10 % of set, else supply Kb);
Kc = 1 (0.9 with a rupture disk upstream).  The standard orifice areas are those of API 526 (letters D..T).
Check: required area <= orifice area, inlet pipe >= valve inlet, outlet pipe >= valve outlet; for open discharge the reaction force of the choked jet is computed from the momentum balance
(F = m v_t + (P_t - P_atm) A_exit) and feeds the stress analysis (replaces the screening estimate).
NOT included: two-phase / flashing relief (API 520 Annex C), balanced bellows Kb curves, pilot valves, fire-case heat input and wetted-area calculation, inlet pressure-loss (3 %) and
back-pressure calculations of the relief network - supply the governing scenario's mass flow."""
from __future__ import annotations
import math

ORIFICE_MM2 = {"D": 70.97, "E": 126.45, "F": 198.06, "G": 324.5, "H": 506.45, "J": 830.3, "K": 1185.8, "L": 1840.6, "M": 2322.6, "N": 2800.0, "P": 4116.1, "Q": 7128.9, "R": 10322.6, "T": 16774.2}
R_UNIVERSAL = 8314.46          # J / (kmol K)
ATM_KPA = 101.325


def c_coefficient(k: float) -> float:
    return 520.0 * math.sqrt(k * (2.0 / (k + 1.0)) ** ((k + 1.0) / (k - 1.0)))


def critical_ratio(k: float) -> float:
    return (2.0 / (k + 1.0)) ** (k / (k - 1.0))


def required_area(r: dict) -> dict:
    try:
        return _required_area(r)
    except KeyError as e:
        raise ValueError(f"missing field {e}") from None


def _required_area(r: dict) -> dict:
    """r: fluid ('gas' | 'steam' | 'liquid'), set_bar (barg), overpressure (fraction, default 0.10), and per fluid:
       gas: flow_kg_h, temp_c (relieving), mw, k, z (default 1); steam: flow_kg_h; liquid: flow_m3h, sg, viscosity_cp; optional backpressure_bar (barg), kd, kb, kc."""
    fluid = r.get("fluid")
    if fluid not in ("gas", "steam", "liquid"):
        raise ValueError(f"fluid must be gas, steam or liquid (got {fluid!r})")
    over = float(r.get("overpressure", 0.10))
    p1 = (float(r["set_bar"]) * (1 + over)) * 100.0 + ATM_KPA                       # kPa abs, relieving pressure
    p2g = float(r.get("backpressure_bar", 0.0)) * 100.0                                 # kPa gauge
    kb, kc = float(r.get("kb", 1.0)), float(r.get("kc", 1.0))
    out = {"fluid": fluid, "p1_kpa_abs": p1}
    if fluid == "gas":
        W, T, M, k, z = float(r["flow_kg_h"]), float(r["temp_c"]) + 273.15, float(r["mw"]), float(r["k"]), float(r.get("z", 1.0))
        kd = float(r.get("kd", 0.975))
        p2 = p2g + ATM_KPA
        crit = p2 / p1 <= critical_ratio(k)
        if crit:
            C = c_coefficient(k)
            A = 13160.0 * W / (C * kd * p1 * kb * kc) * math.sqrt(T * z / M)
            out["regime"] = "critical"
        else:                                                                         # sub-critical: A = 17.9 W / (F2 Kd Kc) sqrt(T Z / (M P1 (P1 - P2)))
            rr = p2 / p1
            F2 = math.sqrt(k / (k - 1.0) * rr ** (2.0 / k) * (1.0 - rr ** ((k - 1.0) / k)) / (1.0 - rr))
            A = 17.9 * W / (F2 * kd * kc) * math.sqrt(T * z / (M * p1 * (p1 - p2)))
            out["regime"] = "sub-critical"
        out["kd"] = kd
    elif fluid == "steam":
        W = float(r["flow_kg_h"])
        kd = float(r.get("kd", 0.975))
        kn = 1.0 if p1 <= 10339.0 else (0.02764 * p1 - 1000.0) / (0.03324 * p1 - 1061.0)
        ksh = float(r.get("ksh", 1.0))
        A = 190.5 * W / (p1 * kd * kb * kc * kn * ksh)
        out["regime"] = "steam"
        out["kd"] = kd
    elif fluid == "liquid":
        Q = float(r["flow_m3h"]) * 1000.0 / 60.0                                       # L/min
        G = float(r.get("sg", 1.0))
        kd = float(r.get("kd", 0.65))
        dp = (p1 - ATM_KPA) - p2g                                                      # kPa
        if dp <= 0:
            raise ValueError("back pressure is not below the relieving pressure")
        kw = float(r.get("kw", 1.0))
        A = 11.78 * Q / (kd * kw * kc) * math.sqrt(G / dp)
        mu = float(r.get("viscosity_cp", 1.0))
        for _ in range(20):                                                            # viscosity correction (iterate on the area)
            re_ = Q * 18800.0 * G / (mu * math.sqrt(A))
            kv = 1.0 / (0.9935 + 2.878 / re_ ** 0.5 + 342.75 / re_ ** 1.5)
            A_new = 11.78 * Q / (kd * kw * kc * kv) * math.sqrt(G / dp)
            if abs(A_new - A) < 1e-6 * A:
                break
            A = A_new
        out.update(kv=kv, reynolds=re_, regime="liquid", kd=kd)
    else:
        raise ValueError(f"fluid must be gas, steam or liquid (got {fluid!r})")
    out["area_mm2"] = A
    out["orifice"] = next((k_ for k_, a in ORIFICE_MM2.items() if a >= A), None)
    out["orifice_mm2"] = ORIFICE_MM2.get(out["orifice"])
    return out


def jet_thrust(r: dict, flow_area_mm2: float, flow_kg_h: float | None = None) -> dict:
    """Reaction force (N) of an open, choked discharge of the relieving gas through a pipe of `flow_area_mm2` (momentum balance at the exit plane)."""
    if r["fluid"] == "steam":
        k, M = 1.3, 18.0
        T0 = 453.0
    elif r["fluid"] == "gas":
        k, M, T0 = float(r["k"]), float(r["mw"]), float(r["temp_c"]) + 273.15
    else:
        raise ValueError("jet thrust is defined for gas / steam discharge")
    W = (flow_kg_h if flow_kg_h is not None else float(r["flow_kg_h"])) / 3600.0                # kg/s
    p0 = (float(r["set_bar"]) * (1 + float(r.get("overpressure", 0.10)))) * 1e5 + ATM_KPA * 1e3     # Pa abs (stagnation, upstream of the exit)
    Rs = R_UNIVERSAL / M
    A = flow_area_mm2 * 1e-6
    # open pipe exit: subsonic exit at atmospheric pressure unless the mass flux chokes the exit plane
    rho_atm = ATM_KPA * 1e3 / (Rs * T0)
    v = W / (rho_atm * A)
    a0 = math.sqrt(k * Rs * T0)
    if v < a0 * 0.95:
        return {"thrust_n": W * v, "exit_velocity_ms": v, "exit_pressure_kpa": ATM_KPA, "mass_flow_kg_s": W, "regime": "subsonic exit"}
    Tt = 2.0 * T0 / (k + 1.0)
    vt = math.sqrt(k * Rs * Tt)
    Pt = W / (A * vt) * Rs * Tt                                  # choked exit plane: rho_t = W / (A vt), P_t = rho_t Rs T_t
    F = W * vt + (Pt - ATM_KPA * 1e3) * A
    return {"thrust_n": max(F, 0.0), "exit_velocity_ms": vt, "exit_pressure_kpa": Pt / 1e3, "mass_flow_kg_s": W, "regime": "choked exit"}
