"""Neutral project model (what the pipeline consumes and produces). Units: mm."""
from __future__ import annotations
from typing import Literal, Optional
from typing import Any
from pydantic import BaseModel, Field, ConfigDict, PrivateAttr
from .spec import PipeSpec, SpecView, Dims
from .drawing.standard import DrawingStandard

Vec = tuple[float, float, float]
DIRS = {"+x": (1, 0, 0), "-x": (-1, 0, 0), "+y": (0, 1, 0), "-y": (0, -1, 0),
        "+z": (0, 0, 1), "-z": (0, 0, -1)}


class Nozzle(BaseModel):
    id: str
    direction: Optional[Literal["+x", "-x", "+y", "-y", "+z", "-z"]] = None
    offset: Optional[Vec] = None      # from equipment base centre (x,y at centre, z at elevation)
    nps: Optional[float] = None
    allow_force_n: Optional[float] = None      # allowable resultant force the piping may put on this nozzle (vendor / API 610 / WRC); None -> design-rule table or global limit
    allow_moment_nm: Optional[float] = None


class Level(BaseModel):
    """One deck of the multi-storey structure (a tower of steel decks carrying equipment). elevation = top of deck (mm above grade); 0 = grade."""
    id: str
    elevation: float
    name: str = ""


class Equipment(BaseModel):
    id: str
    description: str = ""             # free note (source, vendor items such as agitator / motor / platform)
    level: Optional[str] = None       # Level.id the equipment stands on (its base is the deck top); None = grade / free elevation
    kind: str = "generic"
    shape: Optional[Literal["box", "cylinder_v", "cylinder_h"]] = None
    size: Optional[Vec] = None        # bounding box sx, sy, sz
    elevation: Optional[float] = None
    area: Optional[str] = None        # unit/area tag; areas are laid out one after another along X
    position: Optional[tuple[float, float]] = None   # fixed centre x,y (else auto-placed)
    operating_pressure_bar: Optional[float] = None   # barg in the vessel (NPSH source pressure); None -> atmospheric
    liquid_level_mm: Optional[float] = None          # liquid level above grade (NPSH); None -> half the vessel height (ASSUMED)
    npshr_m: Optional[float] = None                  # pump required NPSH (m) from the datasheet
    sis: Optional[bool] = None                       # safety instrumented function on this vessel (None: yes when the operating pressure is >= 10 bar)
    category: str = ""                               # safety-spacing category override (see autoplant/process/spacing.py)
    nozzles: list[Nozzle] = []

    def box(self) -> tuple[Vec, Vec]:
        assert self.position is not None and self.size is not None and self.elevation is not None
        (x, y), (sx, sy, sz), z = self.position, self.size, self.elevation
        return (x - sx / 2, y - sy / 2, z), (x + sx / 2, y + sy / 2, z + sz)

    def nozzle_pos(self, n: Nozzle) -> Vec:
        (x, y), z = self.position, self.elevation
        ox, oy, oz = n.offset
        return (x + ox, y + oy, z + oz)


class Line(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    id: str
    from_: str = Field(alias="from")      # "EQUIP.NOZZLE" or "EQUIP"
    to: str
    nps: float
    spec: str = "A1"
    service: str = ""
    valves: list[str] = []                # e.g. ["gate", "check"]
    design_temp_c: Optional[float] = None        # for stress analysis; None -> project default / no thermal case
    design_pressure_bar: Optional[float] = None  # barg
    relief: Optional[dict] = None                # relief-valve data for the valve on this line (see autoplant/process/relief.py)
    two_phase: Optional[dict] = None             # {flow_kg_h, vapor_fraction, rho_l, rho_g, mu_l_cp, mu_g_cp} for two-phase pressure drop
    vapor_pressure_bar: Optional[float] = None   # liquid vapour pressure (bara) at the pumping temperature, for NPSH
    flow_m3h: Optional[float] = None             # actual volumetric flow (m3/h) for line sizing; None -> not sized
    expansion_joints: list[dict] = []            # axial bellows: {s, length_mm, rate_n_mm, lateral_rate_n_mm, capacity_mm, area_mm2}
    insulation_mm: Optional[float] = None        # insulation thickness (adds to the clash radius and the weight); None -> none for routing, the design-rule default for weights
    slope_pct: Optional[float] = None            # required fall along the flow (%), realised by the support heights
    heat_trace_c: Optional[float] = None         # electrical heat tracing: maintain this temperature (C) at the minimum ambient; None = not traced
    corrosion_mm: Optional[float] = None         # corrosion / erosion allowance override (else the spec's, else the design-rule default)
    supports_manual: bool = False         # True: supports on this line were edited by hand and are not regenerated
    # `to` may be "@FREE" (stub to the plant boundary) or "@<line id>" (branch: tee into that line)

    @property
    def branch_of(self):
        return self.to[1:] if self.to.startswith("@") and self.to != "@FREE" else None

    @property
    def is_stub(self):
        return self.to == "@FREE"


class RackSpec(BaseModel):
    """Pipe rack running along X. enabled=None -> auto (on for plants with >= 10 equipment)."""
    enabled: Optional[bool] = None
    width: float = 6000.0
    tiers: int = 3
    tier_spacing: float = 1000.0
    bay: float = 6000.0
    long_threshold: float = 12000.0   # lines whose nozzles are further apart in X use the rack
    y_center: float = 0.0
    bay_auto: bool = True            # size the bay from the allowable spans of the lines the rack carries (never above `bay_max`)
    bay_max: float = 0.0             # requested bay (0 -> `bay` at first use)
    bay_min: float = 3000.0
    # runtime (set by the pipeline)
    active: bool = False
    x0: float = 0.0
    x1: float = 0.0
    extra_beams: list[tuple[float, float]] = []   # (x, tier z) intermediate beams added where a support falls between two bays


class Support(BaseModel):
    """One pipe support on one line. `s` = distance along the routed line from its start (mm)."""
    id: str
    line: str
    s: float
    pos: Vec
    kind: Literal["rest", "guide", "anchor", "riser_guide", "hanger", "spring", "constant", "snubber"] = "rest"
    mounting: str = "stanchion"          # rack_beam | stanchion | sleeper | needs_steel
    height: float = 0.0                  # stanchion height, grade to pipe underside (mm)
    load_op_n: float = 0.0               # preliminary vertical load, operating (N)
    load_hydro_n: float = 0.0            # preliminary vertical load, hydrotest (N)
    lateral_n: float = 0.0               # preliminary guide/anchor load (N), friction-based
    code: str = ""
    description: str = ""
    weight_kg: float = 0.0
    auto: bool = True
    note: str = ""
    # spring (variable) / constant-effort supports - designed by autoplant.stress.springs
    hot_load_n: float = 0.0              # support force in the operating (hot) position
    cold_load_n: float = 0.0             # installed (cold) setting
    spring_rate_n_mm: float = 0.0
    travel_mm: float = 0.0               # vertical thermal movement of the pipe at the support (+ up)
    variability: float = 0.0             # spring rate x travel / hot load
    # snubber (dynamic restraint: free for slow thermal movement, rigid for seismic / relief-valve thrust)
    axis: str = ""                       # global restraint direction: x | y | z
    capacity_n: float = 0.0
    stroke_mm: float = 0.0
    steel_section: str = ""              # stanchion section from the steel design (autoplant.design.steel)
    steel_util: float = 0.0
    steel_member: str = ""                # support-steel frame carrying this support (autoplant.support_steel); "" = none
    shim_mm: float = 0.0                 # height change for the line's slope (negative = lower)


class Project(BaseModel):
    name: str = "project"
    standard: str = "generic"
    steel_code: str = ""                    # "" = the standard profile's default; "EN1993" or "AISC360" overrides it (client choice)
    grid_pitch: float = 250.0
    rack_elevation: Optional[float] = 4500.0
    max_height: float = 12000.0
    margin: float = 6000.0
    rack: RackSpec = RackSpec()
    notes: list[str] = []
    specs: dict[str, PipeSpec] = {}          # imported piping classes; empty -> built-in generic catalogue
    spec_source: dict = {}                   # {name, sha1, imported_at, warnings: [...]}
    supports: list[Support] = []
    install_temp_c: float = 20.0
    min_ambient_c: float = -5.0             # design minimum ambient (heat tracing)
    cycles: int = 7000                      # full thermal cycles over the life (B31.3 stress range reduction factor f = 6 N^-0.2, 1.0 up to 7000)
    joints_auto: bool = False               # when loops cannot fix an expansion overstress, try an axial expansion joint with main anchors
    spacing_table: dict = {}                # overrides of the safety-distance table (m): {"a|b": distance}
    levels_auto: bool = False               # derive the decks and the deck of each item from the process (gravity flow, pumps at grade) - see autoplant.levels.auto_assign
    level_basis: list[dict] = []            # runtime: why each item is where it is (auto level assignment)
    levels: list[Level] = []                # multi-storey structure: deck levels (see autoplant.levels)
    tower_width: float = 8000.0             # plan width (short side) of the multi-storey structure (mm); grows if one item is wider
    tower_bay: float = 6000.0               # max column spacing along the structure perimeter (mm)
    tower: dict = {}                        # runtime: plan extent of the multi-storey structure {x0,x1,y0,y1}
    level_decks: list[dict] = []            # generated decks of the multi-storey structure (columns, beams, rails, stairs) - autoplant.levels
    platforms: list[dict] = []              # generated access platforms / ladders / stairs (autoplant.structure)
    platforms_auto: bool = True
    steel_detail: dict = {}                # base plates, bracing, stringers, connections (autoplant.steel_detail)
    chainwheels: list[dict] = []           # valves operated by chainwheel instead of a platform (autoplant.structure)
    services: dict = {}                    # instruments, electrical, cable trays, HVAC, underground (autoplant.services)
    services_auto: bool = True
    support_steel: list[dict] = []         # generated steel under off-grade supports (autoplant.support_steel)
    nozzle_allow_per_nps: dict = {}         # equipment kind -> [N, N*m] per NPS inch (overrides the design-rule table)
    stress_code: str = "B31.3"              # B31.3 | B31.1 | EN13480 | B31.4 | B31.8 (see autoplant.stress.code.Rule)
    smys_mpa: float = 245.0                 # specified minimum yield strength for the pipeline codes (placeholder: grade B)
    design_factor: float = 0.72             # B31.8 design factor F
    stress_autoloops: bool = True            # when supports cannot fix an expansion overstress, re-route the line with an expansion loop
    springs_auto: bool = True               # lift-off / nozzle-load problems are solved with spring or constant supports
    snubbers_auto: bool = True              # occasional-load overstress is solved with snubbers
    seismic_g: float = 0.0                  # static-equivalent horizontal seismic acceleration (g); 0 = not evaluated
    wind_speed_ms: float = 0.0              # design wind speed at 10 m (m/s); 0 = no wind case
    hydrotest: bool = False                 # check the water-filled test condition (weight + test pressure, springs pinned)
    pt_ratings: dict = {}                   # {"300": [[temp C, bar], ...]} overrides of the built-in flange rating table
    transients: list = []                   # time-history events (water hammer valve closure, force history, base acceleration) - see autoplant.stress.transient
    response_spectrum: bool = False         # replace the static seismic cases by a modal response-spectrum analysis
    rs_damping: float = 0.05                # critical damping ratio of the spectrum and of the CQC combination
    rs_spectrum: list = []                  # [[frequency Hz, acceleration g], ...]; empty -> generic broad-band shape x seismic_g (PGA)
    rs_combination: str = "cqc"             # cqc | srss
    psv_thrust: bool = False                # evaluate relief-valve discharge thrust (screening estimate) on lines with relief valves ending open
    stress_autofix: bool = True              # remediation loop adjusts auto supports when stress checks fail
    stress_external: dict = {}               # imported results from an external stress tool (CAESAR II, AutoPIPE, ...)
    drawing: DrawingStandard = DrawingStandard()   # isometric / GA drawing standard (title block, sheet, conventions)
    equipment: list[Equipment]
    lines: list[Line]

    _steel: Any = PrivateAttr(default=None)        # runtime: steel schedule rows of the last build
    _stems: Any = PrivateAttr(default=None)        # runtime: valve stem choices of the last build
    _stress: Any = PrivateAttr(default=None)       # runtime: (StressResult, loop log) of the last build - not saved

    def spec_view(self, code: str) -> SpecView:
        """Dimension source for a class code. With imported specs an unknown code falls back to the
        built-in values so the pipeline keeps running - QC then reports it as an error."""
        return SpecView(self.specs.get(code)) if self.specs else SpecView(None)

    def dims(self, ln: "Line") -> Dims:
        return Dims(self.spec_view(ln.spec), ln.nps, ln.insulation_mm or 0.0)

    def eq(self, eid: str) -> Equipment:
        for e in self.equipment:
            if e.id == eid:
                return e
        raise KeyError(eid)


class Route(BaseModel):
    line_id: str
    status: Literal["routed", "failed"]
    points: list[Vec] = []
    valve_positions: list[tuple[str, Vec]] = []
    note: str = ""
    vents_drains: list[dict] = []          # high-point vents / low-point drains (see autoplant/pipework.py)
    valve_stems: list[str] = []            # stem direction chosen for each valve (up | +x | -x | +y | -y), in valve_positions order
    loops: list[dict] = []                 # automatic expansion loops added to this route (see stress/flex.py)


class QCItem(BaseModel):
    check: str
    severity: Literal["error", "warning"]
    subject: str
    message: str
    at: Optional[Vec] = None          # location of the finding (mm), when known
    key: str = ""                      # stable id (check|subject|message) for status/waivers


class QCReport(BaseModel):
    passed: bool
    errors: int
    warnings: int
    checks_run: list[str]
    items: list[QCItem]
    standard: str
    standard_validated: bool


def split_ref(ref: str) -> tuple[str, Optional[str]]:
    if "." in ref:
        e, n = ref.split(".", 1)
        return e, n
    return ref, None
