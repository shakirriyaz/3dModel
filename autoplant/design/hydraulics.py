"""Single-phase line hydraulics for line sizing: velocity, erosional velocity (API RP 14E), pressure drop (Darcy-Weisbach, Swamee-Jain friction factor).
Fluid properties come from the service name (placeholder tables - set the density per service in the design rules; viscosity here)."""
from __future__ import annotations
import math

GAS = {"gas", "vapor", "vapour", "steam", "air", "flare"}
VISCOSITY_MPAS = {"gas": 0.012, "vapor": 0.012, "vapour": 0.012, "steam": 0.015, "air": 0.018, "flare": 0.010, "crude": 15.0, "oil": 10.0,
                  "hydrocarbon": 0.6, "condensate": 0.5, "water": 1.0}
LE_D = {"gate": 8, "ball": 3, "globe": 340, "check": 100, "butterfly": 45, "relief": 8, "plug": 18}      # equivalent length / diameter (Crane style)
ELBOW_LE_D = 20.0                                                                                        # long-radius 90 degree
ROUGHNESS_MM = 0.045


def phase(service: str) -> str:
    s = (service or "").lower()
    return "gas" if any(k in s for k in GAS) else "liquid"


def viscosity(service: str) -> float:
    s = (service or "").lower()
    for k, v in VISCOSITY_MPAS.items():
        if k in s:
            return v
    return 1.0


def friction_factor(re_: float, d_mm: float, rough_mm: float = ROUGHNESS_MM) -> float:
    if re_ < 1e-9:
        return 0.0
    if re_ < 2300:
        return 64.0 / re_
    return 0.25 / math.log10(rough_mm / (3.7 * d_mm) + 5.74 / re_ ** 0.9) ** 2


def erosional_velocity_ms(density: float, c: float = 100.0) -> float:
    """API RP 14E:  v_e = C / sqrt(rho)  (ft/s, lb/ft3)  ->  m/s, kg/m3."""
    return 0.3048 * c / math.sqrt(max(density, 1e-6) * 0.062428)


def evaluate(flow_m3h: float, d_in_mm: float, density: float, service: str, equiv_length_m: float) -> dict:
    a = math.pi / 4 * (d_in_mm / 1000.0) ** 2
    v = flow_m3h / 3600.0 / a
    mu = viscosity(service) * 1e-3
    re_ = density * v * (d_in_mm / 1000.0) / mu if mu > 0 else 0.0
    f = friction_factor(re_, d_in_mm)
    dp_per_m = f * density * v * v / 2.0 / (d_in_mm / 1000.0) / 1e5            # bar / m
    return {"velocity_ms": v, "reynolds": re_, "f": f, "dp_bar_per_100m": dp_per_m * 100.0, "dp_bar": dp_per_m * equiv_length_m,
            "erosional_ms": erosional_velocity_ms(density)}


def equivalent_length_m(points, valves, d_in_mm: float) -> float:
    import math as m
    straight = sum(m.dist(a, b) for a, b in zip(points, points[1:])) / 1000.0
    n_elb = max(len(points) - 2, 0)
    le = (n_elb * ELBOW_LE_D + sum(LE_D.get(v, 10) for v in valves)) * d_in_mm / 1000.0
    return straight + le


def two_phase(tp: dict, d_in_mm: float, equiv_length_m: float) -> dict:
    """Two-phase pressure drop by the Lockhart-Martinelli / Chisholm method (separated flow), plus the homogeneous mixture density and velocity.
    tp: flow_kg_h (total), vapor_fraction (mass), rho_l, rho_g (kg/m3), mu_l_cp, mu_g_cp.  Screening level (+-30-50 %); no flow-regime map, no elevation head."""
    W = float(tp["flow_kg_h"]) / 3600.0
    x = float(tp["vapor_fraction"])
    if not 0.0 < x < 1.0:
        raise ValueError("vapor_fraction must be between 0 and 1 (exclusive)")
    rl, rg = float(tp["rho_l"]), float(tp["rho_g"])
    ml, mg = float(tp.get("mu_l_cp", 1.0)) * 1e-3, float(tp.get("mu_g_cp", 0.012)) * 1e-3
    D = d_in_mm / 1000.0
    A = math.pi / 4 * D * D

    def single(Wp, rho, mu):
        v = Wp / (rho * A)
        re_ = rho * v * D / mu
        f = friction_factor(re_, d_in_mm)
        return v, re_, f * rho * v * v / 2.0 / D                           # Pa / m
    vl, rel, dpl = single(W * (1 - x), rl, ml)
    vg, reg, dpg = single(W * x, rg, mg)
    X = math.sqrt(dpl / dpg) if dpg > 0 else 1e9
    C = 20.0 if (rel > 2000 and reg > 2000) else (12.0 if rel < 2000 <= reg else (10.0 if reg < 2000 <= rel else 5.0))
    phi2 = 1.0 + C / X + 1.0 / (X * X)
    dp_per_m = phi2 * dpl / 1e5                                            # bar / m
    rho_m = 1.0 / (x / rg + (1 - x) / rl)
    v_m = W / (rho_m * A)
    return {"X": X, "C": C, "phi_l2": phi2, "dp_bar_per_100m": dp_per_m * 100.0, "dp_bar": dp_per_m * equiv_length_m, "rho_mix": rho_m, "velocity_ms": v_m,
            "erosional_ms": erosional_velocity_ms(rho_m), "rho_v2": rho_m * v_m * v_m, "re_liquid": rel, "re_gas": reg}


def rho_v2(density: float, velocity: float) -> float:
    return density * velocity * velocity
