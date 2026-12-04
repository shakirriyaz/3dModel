"""Design-rule profiles. ALL VALUES ARE PLACEHOLDERS (validated=False).

They must be replaced by the owner's piping design basis (company spec, ASME B31.3
project requirements, NORSOK/Shell DEP etc.) before any output is used for design.
Custom profiles can be supplied as JSON with the same keys.
"""
from __future__ import annotations
from pydantic import BaseModel


from typing import Optional


class Profile(BaseModel):
    name: str
    description: str = ""
    validated: bool = False
    pipe_gap: float = 150.0          # min surface-to-surface gap between pipes (mm)
    equip_clearance: float = 300.0   # min pipe surface to equipment (mm)
    equip_spacing: float = 3000.0    # min gap between equipment (layout)
    weld_gap: float = 100.0          # min straight pipe between fittings (mm)
    headroom: float = 2200.0         # no horizontal pipes between grade_band and headroom
    grade_band: float = 400.0
    grade_clearance: float = 150.0   # min pipe soffit above grade (mm)
    bend_penalty: float = 1500.0     # routing cost per bend (mm-equivalent)
    max_bends_per_line: int = 12
    # --- pipe supports (all PLACEHOLDER engineering defaults; set your own design basis)
    supports_enabled: bool = True
    span_stress_mpa: float = 15.86             # bending stress limit for span (2,300 psi, ASME B31.1 water-filled basis)
    span_deflection_mm: float = 2.5            # sag limit
    span_safety: float = 0.9                   # factor on the calculated span
    span_use_reference_table: bool = True      # never allow more than the published water-filled steel-pipe spacing
    youngs_modulus_mpa: float = 200000.0
    content_density: dict = {"gas": 15.0, "vapor": 15.0, "vapour": 15.0, "steam": 8.0, "air": 1.2, "flare": 5.0,
                             "crude": 850.0, "oil": 850.0, "hydrocarbon": 700.0, "condensate": 700.0, "water": 1000.0}
    default_content_density: float = 1000.0    # unknown service: water-filled (conservative)
    hydrotest_governs: bool = True             # span uses the heavier of operating and water-filled
    insulation_thickness_mm: float = 0.0
    insulation_density: float = 150.0
    nozzle_support_max_mm: float = 2000.0      # first support at most this far from an equipment nozzle (and <= 0.5 span)
    valve_support_max_mm: float = 600.0        # target: support within this distance of a valve (NPS >= 3)
    valve_support_check_mm: float = 1500.0     # QC tolerance when short legs leave no room for the target
    elbow_support_max_factor: float = 0.5      # elbow within this fraction of the span from a support
    riser_guide_spacing_mm: float = 6000.0
    guide_every_n_supports: int = 3
    anchor_min_run_mm: float = 30000.0         # long straight run gets one anchor (confirm with stress analysis)
    friction_coefficient: float = 0.3
    stanchion_max_height_mm: float = 3000.0
    stanchion_section_mm: float = 250.0        # stanchion footprint used for clash checks
    # --- pipe stress (preliminary; all PLACEHOLDER defaults - set your design basis)
    stress_enabled: bool = True
    default_design_temp_c: Optional[float] = None    # applied to lines with no temperature of their own; None -> no thermal case
    default_design_pressure_bar: float = 0.0
    cycle_factor: float = 1.0                        # f in the B31.3 expansion allowable (<= 7000 cycles -> 1.0)
    sag_limit_mm: float = 2.5
    expansion_include_axial: bool = True             # add the thermal axial stress range to SE (conservative; strict B31.3 omits it)
    nozzle_force_limit_n: Optional[float] = None     # resultant force limit per nozzle (set from your equipment vendor / API 610 basis)
    nozzle_moment_limit_nm: Optional[float] = None
    stress_loop_max_iterations: int = 8
    nozzle_allow_per_nps: dict = {}                  # equipment kind -> [N per NPS inch, N*m per NPS inch]; empty = no kind-based allowable (set from API 610 / vendor data)
    flange_g_factor: float = 1.13                    # gasket reaction diameter G = factor x pipe OD (placeholder; use your flange / gasket dimensions)
    ej_default_capacity_mm: float = 25.0             # axial movement capacity of an expansion joint when none is given
    ej_lateral_capacity_fraction: float = 0.4        # lateral movement capacity as a fraction of the axial one
    # --- spring / constant supports and dynamic restraints (PLACEHOLDER defaults)
    spring_variability_limit: float = 0.25           # above this a constant-effort support is selected (common practice, MSS SP-58 style)
    spring_travel_margin: float = 1.2                # selected spring must cover this x the calculated travel
    spring_min_travel_mm: float = 5.0                # below this a rigid rest is fine
    spring_min_hot_load_n: float = 1000.0            # lighter points keep a rigid rest (a spring would be absurd for the load)
    occasional_factor: float = 1.33                  # SL + SOCC <= k Sh  (B31.3 302.3.6, events < 10 % of the time)
    seismic_vertical_ratio: float = 0.667            # vertical / horizontal seismic acceleration
    psv_dynamic_factor: float = 2.0                  # dynamic load factor on the relief-valve thrust
    snubber_stroke_mm: float = 100.0                 # free movement of the snubber each way; thermal travel must stay within 80 % of it
    snubber_max_per_line: int = 4
    th_cutoff_hz: float = 150.0                      # time-history / water hammer: modes included (higher ones by static correction)
    wh_damping: float = 0.03                         # fraction of the surge amplitude lost per reflection (friction); 0 = undamped
    fluid_bulk_modulus_mpa: float = 2000.0           # liquid bulk modulus (water ~2200, crude oil ~1500) unless the event gives one
    surge_pressure_factor: float = 1.33              # design pressure + surge must stay below this x design pressure (B31.3 302.2.4)
    rs_cutoff_hz: float = 33.0                       # modes above this are rigid: covered by the missing-mass (ZPA) correction
    rs_min_frequency_hz: float = 3.0                 # QC warning when the fundamental frequency of a network is below this
    rs_min_mass_fraction: float = 0.9                # QC warning when the modes up to the cut-off carry less of the mass than this (before missing-mass)
    # --- pressure design and line sizing (PLACEHOLDER defaults)
    default_corrosion_mm: float = 1.5                # when neither the line nor the spec gives an allowance
    joint_quality_factor: float = 1.0                # E in B31.3 304.1.2 (1.0 seamless; 0.85 ERW)
    max_velocity_liquid_ms: float = 3.0
    max_velocity_gas_ms: float = 30.0                # and never above the API RP 14E erosional velocity
    max_dp_liquid_bar_100m: float = 0.5
    max_dp_gas_fraction: float = 0.1                 # of the absolute line pressure over the whole line
    min_velocity_ms: float = 0.3                     # sedimentation / slugging warning for liquids
    # --- pipework design rules (PLACEHOLDER defaults)
    vent_drain_nps_small: float = 0.75               # vents / drains for lines up to NPS 6 (1 for up to NPS 14, 1.5 above)
    min_vent_drain_leg_mm: float = 250.0             # a high / low point leg shorter than this is reported (no room for the tapping)
    pump_suction_straight_d: float = 5.0             # straight pipe before the suction flange, in pipe diameters
    valve_stem_base_mm: float = 250.0                # stem + handwheel envelope above the valve axis: base + per-NPS
    valve_stem_per_nps_mm: float = 35.0
    handwheel_radius_base_mm: float = 150.0
    handwheel_radius_per_nps_mm: float = 12.0
    max_operable_height_mm: float = 2000.0           # handwheel centre above grade reachable without platform / chainwheel
    pump_clearance_mm: float = 1000.0                # free space in front of a pump (maintenance)
    pump_lift_clearance_mm: float = 1500.0           # free height above a pump (lifting / motor removal)
    exchanger_pull_clear: bool = True                # keep the bundle pull-out zone free: no nozzle on the pull end, spacing in the layout, blocked for routing
    exchanger_pull_factor: float = 1.0               # bundle pull-out length as a fraction of the shell length
    pipe_gap_insulated: float = 50.0                 # surface-to-surface gap between insulated pipes
    # --- supporting steel and platforms (PLACEHOLDER defaults)
    steel_design_enabled: bool = True
    steel_fy_mpa: float = 275.0                      # S275
    steel_gamma: float = 1.1                         # partial factor on the yield strength (design strength fy / gamma)
    steel_deflection_limit: float = 200.0            # beam deflection <= span / limit
    # --- steel detailing: base plates, bracing, connections (PLACEHOLDER defaults; simplified hand-calc level, NOT a code check to EN 1993 / AISC 360)
    steel_code: str = "EN1993"                       # governing steel design basis: "EN1993" or "AISC360" (autoplant.design.codes); a client choice
    steel_detail_enabled: bool = True
    concrete_fck_mpa: float = 25.0                   # pedestal / foundation concrete cylinder strength
    concrete_gamma: float = 1.5
    base_plate_beta_j: float = 0.667                 # joint coefficient, bearing under the plate (EN 1993-1-8 6.2.5, kj taken as 1.5)
    base_plate_min_thickness_mm: float = 16.0
    base_plate_edge_mm: float = 60.0                 # plate projection beyond the column section, minimum
    base_plate_grout_mm: float = 30.0
    anchor_bolt_fub_mpa: float = 800.0               # 8.8
    anchor_bolt_gamma: float = 1.25
    anchor_embed_min_mm: float = 300.0
    bolt_fub_mpa: float = 800.0                      # structural bolts, class 8.8
    brace_every_bays: int = 5                        # vertical X-bracing in the end bays and in every n-th bay of the pipe rack
    brace_notional_fraction: float = 0.01            # notional horizontal force on a braced line, as a fraction of its vertical load (placeholder; wind / seismic by the project)
    brace_slenderness_limit: float = 250.0           # L / i_min of a tension-only diagonal
    platforms_enabled: bool = True
    platform_live_load_kpa: float = 5.0
    platform_dead_load_kpa: float = 1.0
    platform_horizontal_kn: float = 5.0              # horizontal load on a platform (handrail / wind), shared by its columns
    platform_min_height_mm: float = 2600.0           # handwheels between max_operable_height and this get a chainwheel recommendation, not a platform
    platform_stand_below_hw_mm: float = 1100.0       # deck this far below the handwheel centre
    platform_min_size_mm: float = 1200.0             # smallest deck dimension
    platform_margin_mm: float = 900.0                # deck extends this far beyond the valves it serves
    platform_headroom_mm: float = 2100.0
    ladder_max_height_mm: float = 3000.0             # above this a stair is used
    stair_angle_deg: float = 38.0
    stair_width_mm: float = 900.0
    # --- process checks (PLACEHOLDER defaults)
    npsh_margin_m: float = 1.0
    fiv_rho_v2_screen: float = 5000.0                # kg/(m s2): above this the gas / mixture line is screened for flow-induced vibration (rule of thumb)
    fiv_rho_v2_high: float = 15000.0
    two_phase_max_dp_bar_100m: float = 0.5
    # --- hydrotest and wind (PLACEHOLDER defaults)
    hydro_pressure_factor: float = 1.5               # test pressure = factor x design pressure (B31.3 345.4.2, before the temperature correction)
    hydro_stress_factor: float = 1.35                # hydro stress limit = factor x cold allowable Sc (proxy for 90 % yield, which is not in the material table)
    wind_drag_coefficient: float = 0.7               # circular cylinders (ASCE 7 style, subcritical); use your code's value
    wind_air_density: float = 1.225                  # kg/m3
    wind_reference_height_mm: float = 10000.0        # speed given at this height; (z/ref)^(2/7) profile, never below 0.7


PROFILES = {
    "generic": Profile(name="generic", description="Generic oil & gas placeholder rules"),
    "compact_skid": Profile(name="compact_skid", description="Tighter skid-mounted placeholder rules",
                            pipe_gap=100, equip_clearance=200, equip_spacing=1800, headroom=2100),
}


def get_profile(name_or_path: str) -> Profile:
    if name_or_path in PROFILES:
        return PROFILES[name_or_path]
    import json, os
    if os.path.isfile(name_or_path):
        with open(name_or_path) as f:
            return Profile(**json.load(f))
    raise ValueError(f"Unknown standard profile {name_or_path!r}; available: {sorted(PROFILES)}")
