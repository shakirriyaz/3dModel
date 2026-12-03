# AutoPlant

Automated plant 3D design: give inputs, pick outputs; layout, routing and QC run without manual modelling.
Engineers can then review and edit in a web workspace. Internal tool (CLI + web). **Status: MVP - not for design use
until the design rules are replaced with your own and the output is validated against your standards.**

## Quick start
```bash
pip install -e ".[dev]"
autoplant examples/separator_skid.json -o out        # CLI; exit code 2 if QC fails
autoplant path/to/pid.xml -o out                      # DEXPI Proteus XML P&ID
python -m autoplant.web.app                           # web UI on http://localhost:8000
pytest
```
Environment: `AUTOPLANT_DATA` (team database + project files, default: temp dir), `PORT`, `HOST`,
`AUTOPLANT_STEP_PYTHON` (see STEP below).

## Pipeline
`input -> size-aware templates -> area/rack-aware layout -> nozzles -> 3D routing -> QC gates -> outputs`

| Stage | Module | Notes |
|---|---|---|
| Input | `io_neutral.py` (JSON), `io_dexpi.py` (DEXPI Proteus XML) | DEXPI reader tested on public examples (below) |
| Piping spec | `spec.py` | **Piping classes + component catalogue import** (CSV folder/.zip, .xlsx, .json): pipe OD/wall/schedule/weight, elbows, valves (face-to-face), flanges/gaskets/bolting, branch table (tee/olet by header x branch). Validated on import (row-level errors, nothing changes if any error). Drives routing (OD, elbow take-off, valve length), QC, BOM/MTO and IFC/STEP/isometrics |
| Layout | `layout.py` | process-flow layers per area along a pipe-rack lane; equipment sized from the pipes it carries; nozzles spaced by pipe size |
| Routing | `routing.py`, `_astar.py` | compiled (numba) windowed A*; bend penalty; min leg between elbows; clearances; grade/headroom; **pipe-rack-first routing** for long lines; **tees/branches**; boundary stubs; congestion-tolerant rip-up & reroute |
| QC | `qc.py` | independent re-check of the final geometry: completeness, nozzle connectivity, orthogonality, min leg, equipment/pipe/rack-steel/self clash, spacing, headroom, valve fit, tee geometry, input assumptions. Failed QC stamps outputs `DRAFT - QC FAILED` |
| Drawings | `drawing/` | **One drawing engine -> SVG, PDF and DXF.** Fabrication isometrics (framed A3 sheet, title block, true-iso projection, aligned dimensions, flow arrows, valve symbols, numbered shop/field welds, bolted-joint marks, spools with field welds at a configurable max length, item balloons, material/cut/weld/spool lists, end coordinates, north arrow, QC status stamp) and general arrangement sheets (plan + 2 elevations, standard scale, grid, tags, line numbers). Everything that differs between companies is a **drawing standard** JSON |
| Outputs | `export/` | IFC4, STEP (solids + torus elbows + names), DXF, isometrics (SVG per line + PDF), BOM CSV + **material take-off (`mto.csv`, grouped by commodity code)**, QC report, **clash report (CSV/HTML)**, 3D viewer, `scene.json` |
| Editing | `editing.py` | move equipment / change elevation, line size/spec/valves, add/delete lines & equipment, force re-route. Only affected lines are re-routed, **QC always re-runs**, undo supported |
| Team | `db.py`, `web/projects.py` | SQLite: users (admin/editor/viewer), project members, numbered **revisions with conflict detection (409)**, restore, markups (anchored to elements/points, threaded, resolve), clash waivers (soft clashes only, comment required, audited), audit log |
| Web | `web/` | Workspace: model explorer, 3D view with picking, properties + edit panel, Review/Clashes/Markups/History/Spec/Output panels, live "new revision available" banner |

## Pipe supports (automatic first pass, span-checked, load-scheduled)

**What the market does (public sources, details below):** AVEVA E3D uses a *preliminary supports -> Support Designer* workflow with vendor catalogues
(Lisega, Carpenter & Paterson, Pipe Supports Ltd) and produces fabrication drawings + MTO; Hexagon's CADWorx Support Modeler feeds Isogen and CAESAR II;
Bentley's OpenPlant Support Engineering has a 22,000+ item vendor catalogue and AutoPIPE adds an AI "Support Optimizer"
(genetic algorithm) on the stress side. In everything I found, *placement itself is still largely manual* and checked later by a stress engineer;
academic work (e.g. GA-based support optimisation) treats it as a stress-driven optimisation problem. **AutoPlant's angle:** do the whole
first pass automatically - where, what type, what load, what steel, what it costs - with checks that cannot be skipped, then hand over to
structural/stress/procurement (support schedule, MTO, PCF) instead of starting from nothing.

* **Span** = min( beam formula x safety factor, published water-filled steel-pipe spacing ), or your company table (`max_span_mm` in the spec).
  Beam formula: continuous beam `L = sqrt(10 S Z / w)` (S = 15.86 MPa, the ASME B31.1 2,300 psi basis) and sag `L = (384 E I d / 5w)^(1/4)` (d = 2.5 mm),
  `w` = pipe + water/operating content + insulation. Hydrotest (water-filled) governs by default. Calculated spans track the published table within
  7-22% on the generous side, which is why the table caps them (4" = 14 ft and 12" = 23 ft are confirmed by public sources).
* **Placement rules** (all configurable in the design-rule profile): within a nozzle-distance of every equipment nozzle; near every valve (valve groups
  share supports; a stool under the valve when no pipe is free); near every elbow and branch tee; guides on long runs and on risers; an anchor on very long runs;
  even spacing otherwise. Supports never stand in a fitting, on the rack they sit on **beams**, off the rack they get a stanchion that must not run through
  equipment or another line (else the support is flagged "needs steel"). Vertical pipe counts half in the span (a stated simplification).
* **Rack bay is designed from the pipes**: the bay is set from the shortest allowable span of the lines that use the rack (default 3-6 m, `rack.bay_auto`),
  so small-bore lines do not end up with 6 m between beams. Where a beam still does not fit, the support is flagged "ADD INTERMEDIATE RACK BEAM".
* **Loads**: preliminary vertical load per support (operating and hydrotest, tributary length + valves) - verified to add up to the line's actual weight;
  guide/anchor lateral loads are *friction estimates*. **Not a stress analysis**: no thermal movement, no code stress, no nozzle loads.
* **Catalogue**: smallest adequate support from the imported class (`supports` table: kind, NPS range, rated kN, code); without one, a generic placeholder
  catalogue is used and overloads are warnings. With an imported catalogue an overload is a QC error.
* **QC (independent re-check)**: span, end overhang, supports inside fittings, valve support, rack-beam alignment, stanchion clash, catalogue load, steel needed.
* **Outputs**: `supports.csv` schedule, supports + stanchion steel in `mto.csv`, symbols and a SUPPORTS table on every isometric, markers on the GA sheets,
  IfcDiscreteAccessory + stanchion columns in the IFC, solids in the STEP, 3D view/table in the workspace, and **PCF** files (`pcf/<line>.pcf`) with
  SUPPORT records for Isogen / CAESAR II / AutoPIPE import (**test with your receiving tool and mapping** - PCF dialects differ).
* **Manual editing**: add / move / delete a support, or hand a line back to the generator; QC re-runs every time and cannot be bypassed;
  manual supports are dropped if their line is re-routed.

Sources: [AVEVA multi-discipline supports](https://www.vizio.cz/eng/download/AVEVA_Multi-Discipline_Supports.pdf) - [Hexagon CADWorx/CAESAR II support data transfer](https://aliresources.hexagon.com/cadworx-analysis-solutions/efficient-pipe-supports-data-transfer-with-caesar-ii) -
[Bentley OpenPlant Support Engineering](https://www.bentley.com/en/products/openplant-support-engineering/) - [Bentley AutoPIPE](https://www.bentley.com/en/products/autopipe/) -
[GA-based support arrangement (Chiba 1996)](https://www.osti.gov/biblio/404350) - [pipe support spacing tables](https://blog.projectmaterials.com/quick-answers/pipes/pipe-support-spacing-span-tables/) -
[PCF SUPPORT record notes](https://www.sstusa.com/downloads/ReadmeSupplement_v730.pdf) - [MSS SP-58 overview](https://blog.ansi.org/ansi/ansi-mss-sp-58-2025-pipe-hangers-supports/?amp=1).
The secondary sources disagree on some stress/deflection bases, so confirm the span criteria against your governing code.

## Stress analysis loop (preliminary, with its own validated solver)

CAESAR II / AutoPIPE cannot run here and are proprietary, so the loop has two layers: **(1) a built-in preliminary pipe stress solver** that lets AutoPlant close
the loop by itself, and **(2) import of results from your real stress tool** so the layout follows the analysis you trust.

* **Solver** (`autoplant/stress/solver.py`): 3D Euler-Bernoulli beam frame, 6 DOF per node, with one-way rests (lift-off detected), guides, anchors and rigid
  equipment nozzles. **Validated** against closed-form solutions - cantilever bending in all three planes (incl. reaction sign), simply-supported deflection and
  midspan moment, fully restrained thermal force `E A a dT`, free growth `a dT L`, torsion `TL/GJ`, guided-cantilever stiffness `12EI/L^3`, rotation invariance,
  3D equilibrium, lift-off - and **cross-checked against PyNite**, an independent open-source FE package, on a 3D frame.
* **Pipe model + code checks** (`stress/analysis.py`, `code.py`): load cases SUS (weight: pipe + content + insulation + valves, pressure stress `Pd/4t`), OPE (+ thermal),
  EXP = OPE - SUS. Elbow flexibility factor and SIFs and tee SIFs per ASME B31.3 Appendix D (hand-checked: NPS 4 LR elbow h = 0.313, io = 1.95, ii = 1.63);
  sustained `SL <= Sh`, expansion `SE <= SA = f[1.25(Sc+Sh) - SL]`; sag between supports; nozzle loads; support loads (weight case, operating, lateral, lift-off).
  Inputs: design temperature / pressure per line (or a default in the design rules); material data are **indicative** unless you import a `materials` table
  (`material, temp_c, e_mpa, alpha, sh_mpa, sc_mpa`) with your spec.
* **The loop** (`stress/loop.py`): when a line fails, targeted support changes are tried and the whole network is re-analysed each time; a change is kept only if it lowers
  the worst ratio. Sustained overstress / sag -> a rest is added in the worst gap. Expansion overstress or nozzle overload -> anchors/guides are released. Every action
  is logged (workspace Stress tab, `stress_report.md`). Lines whose supports you edited by hand are never touched. What supports cannot fix (a line anchored at both
  ends with too little flexibility) is reported as a QC error with the **recommended expansion-offset length** (guided cantilever `L = sqrt(3 E D d / SA)`).
* **External results** (`stress/external.py`): import a CSV from CAESAR II/AutoPIPE (`type,id,load_op_n,load_hydro_n,lateral_n,sustained_ratio,expansion_ratio,note`):
  support rows replace the preliminary loads (and re-select the catalogue support), line rows above 1.0 become QC errors. Export the model to those tools with the PCF files.
* **Workspace**: Stress tab - set design conditions, stress colours on the pipes, deformed shape, auto-fix on/off, import external results, report; bottom Stress panel with ratios,
  loop log and highest nozzle loads. CLI: `--temp 250 --pressure 20 [--no-autofix] [--stress-results ext.csv]`.
* **Conservative choices**: expansion stress includes the thermal axial stress range (strict B31.3 omits it; profile option `expansion_include_axial`); cold modulus
  throughout. **Not modelled / not claimed**: occasional (wind, seismic), hydrotest, surge, fatigue/cycles beyond the `f` factor, support friction and gaps, nozzle/equipment
  flexibility and growth (equipment is a rigid anchor), spring hangers and snubbers, soil/buried pipe. This is screening for supports and flexibility, **not a certified stress analysis**.

## Automatic expansion loops (re-routing for flexibility)
After supports and the stress loop, any line still over its expansion allowable gets an expansion loop in its routing
(`autoplant/stress/flex.py`). A loop is inserted into a straight horizontal leg: out by L, across by W, back by L (adds 2L of pipe).
* L is sized from the guided-cantilever formula and grown (1.0-3.0x) until the line passes; at most 2 loops per line.
* Candidates: up, sideways (either side) or down; on the pipe rack the loop sits sideways/up within the lane and both loop legs land on beams, so supports fit with no extra steel.
* Each candidate is checked for clashes (grade, equipment, steel, other pipes, itself), valve/tap zones and minimum leg lengths; supports are regenerated for that line and the whole network is re-analysed. A loop is kept only if the line passes and no other line gets worse.
* If nothing fits, the line stays failing and a note gives the recommended leg length so the engineer can make room.
* Lines with manual supports are never changed. Switch off with the Stress tab button or `{"op":"set_stress","autoloops":false}`; `{"op":"remove_loops","line":"L-008"}` re-routes one line. Loops are saved with the model and shown as a note on the isometric.
* Limits: horizontal straight legs only, rigid nozzle assumption, preliminary analysis (see stress limits above).

## Spring hangers, constant supports and snubbers
**Springs / constant-effort supports** (`autoplant/stress/springs.py`)
* Where: rests that lift off when the line is hot (the pipe rises away from them) and, when nozzle limits are set, the rest closest to an overloaded nozzle. A change is kept only if the network does not get worse (lift-off) or gets better (nozzle load). Manual lines are never touched; you can also place one by hand (`add_support` kind `spring` / `constant`).
* Design (two passes, as stress tools do): hot load = reaction of a rigid support under weight; travel = vertical thermal movement with that support replaced by the hot load as a constant force; cold (installed) load = hot + rate x travel. Then a variable spring is chosen whose load range covers both loads, travel capacity >= 1.2 x travel and variability (rate x travel / hot load) <= 25 %; otherwise a constant-effort support. Points that carry < 1 kN or move < 5 mm stay rigid rests (and say so in the support's note).
* The solver models the support as `preload - k x u` (spring) or a constant force; the sustained case uses the hot load, the operating case the real spring.
* The catalogue is a **generic parametric series**, not any manufacturer's data - replace `VARIABLE/CONSTANT` in `springs.py` with your vendor's table before ordering. The supports schedule, PCF, scene, GA/isometric symbols and stress report carry hot / cold load, rate and travel.

**Occasional loads and snubbers** (`autoplant/stress/dynamic.py`) - off by default, set `seismic_g` and / or `psv_thrust` (Stress tab: *Seismic g...*, *PSV thrust*, or op `set_dynamic`)
* Cases: static-equivalent seismic (horizontal +-X and +-Y at the given g, plus a vertical share of `seismic_vertical_ratio`) on pipe, content, insulation and valve weights; screening relief-valve thrust on lines that end open and have a relief valve (F = DLF x 1.26 x P_abs x A, DLF 2 - a placeholder, replace it with your relief-system calculation).
* Check: sustained + occasional stress <= 1.33 x Sh at every node (B31.3 302.3.6 style), nozzle limits x 1.33.
* Snubbers are free for slow thermal growth and rigid in the occasional cases; static results are unchanged by them (tested). For each failing line the tool tries a snubber (X, Y or Z) at the supports nearest the worst node, keeps the one that reduces the worst ratio most, up to 4 per line, and rejects any whose thermal movement along its axis exceeds 80 % of its stroke. On the rack a snubber sits only at a beam. Size comes from the load (generic series 3-250 kN, placeholder); QC reports idle snubbers, binding, over-capacity and snubbers that need steel not in the model.
* Not covered: dynamic (response-spectrum / time-history) analysis, wind, water hammer, user-defined load cases, spring hangers hung from overhead steel (springs are base-mounted, like rests).

## Hydrotest and wind cases
Both are off by default (Stress tab: *Hydrotest (on/off)*, *Wind speed...*, or op `set_dynamic` with `hydrotest` / `wind_speed`).
* **Hydrotest:** water-filled weight (pipe + water + insulation + valves), test pressure = 1.5 x design (`hydro_pressure_factor`), ambient, no thermal, spring / constant supports pinned (treated as rigid; QC lists them as needing travel stops), snubbers free. Limit: `hydro_stress_factor` (1.35) x cold allowable Sc - a **proxy for 90 % yield**, because yield strength is not in the material table; import your material data and set the factor from it. Per-support hydrotest reactions are in the stress report data.
* **Wind:** static drag on the pipe, q = 0.5 rho V^2, force per length = q x Kz x Cd x (OD + insulation) with Kz = (z/10 m)^(2/7) (not below 0.7), only the wind component normal to each pipe axis, four horizontal directions (+-X, +-Y), combined with weight and pressure and checked like the other occasional cases (<= 1.33 x Sh). Wind and seismic are separate cases (not combined). Automatic snubbers also work against wind.
* Not covered: gusts / vortex shedding, shielding by equipment or neighbouring pipes, wind on valves and insulation jackets beyond the diameter increase, vertical wind.

## Response-spectrum analysis
Switch on with *Response spectrum (on/off)* (Stress tab) or op `set_dynamic` `{"response_spectrum": true}`; it **replaces the static seismic cases** (`seismic_g` then means the peak ground acceleration of the generic spectrum). Code: `autoplant/stress/modal.py`.
* **Model:** the static beam model with every support held both ways (rests, guides, anchors, springs with their rate, snubbers on their axis; friction and gaps ignored). Mass = pipe + content + insulation + valves, lumped at the nodes, rotations condensed out. Thermal movement is not part of it.
* **Method:** eigenproblem -> participation factors in X, Y, Z -> modal response per direction -> mode combination **CQC** (equal damping) or SRSS -> **missing-mass correction** with the zero-period acceleration for modes above the cut-off (33 Hz) -> SRSS of the three directions (vertical = horizontal x `seismic_vertical_ratio`). Member forces are combined as magnitudes, converted to stress with the same SIFs, and **added to the sustained stress** at the node; the limit is the same 1.33 x Sh as the other occasional cases.
* **Spectrum:** your own table of (frequency Hz, acceleration g) at the stated damping (`rs_spectrum`, *Spectrum table...*; log-frequency interpolation, last point = ZPA), or the generic broad-band placeholder shape x `seismic_g`. Damping default 5 % (`rs_damping`).
* **Snubbers** act in the modal model, so adding one changes frequencies and mode shapes; automatic placement now tries X, Y and **Z** (vertical) snubbers at the supports nearest the worst node.
* **QC / outputs:** modal table (frequencies, mass participation per direction) in the stress report, scene data and viewer; warnings for a fundamental frequency below 3 Hz and for modes up to the cut-off carrying < 90 % of the mass (the rest is covered by the missing-mass term).
* **Checked against:** cantilever frequencies (beam theory, 1 %), first-mode effective mass 61.3 % and base shear = effective mass x Sa, missing-mass reaction = ZPA x weight, linearity in the spectrum, CQC correlation properties.
* **Not covered:** time-history analysis, different spectra at different supports (single-support excitation only), nonlinear gaps / friction, soil-structure or rack-structure interaction (the rack is rigid ground), spectrum broadening, closely-spaced-mode rules beyond CQC, Newmark / ASME Code Case N-411 damping.

## Time-history analysis and water hammer
Events live in the project (`transients`) and are added with op `add_transient` / removed with `remove_transient` (Stress tab: *Water hammer (selected line)...*, *Remove transients*). Code: `autoplant/stress/transient.py`. Each event is analysed on its own; results are the **maximum over time** of the dynamic stress (added to the sustained stress, limit 1.33 x Sh like the other occasional cases) and of the support reactions, so snubbers are placed against them automatically.
* **valve_closure** (water hammer): line, velocity before closure, linear closure time, valve (index or position). Wave speed by Korteweg, surge rise by Joukowsky (rho a v), reflected between the start nozzle (constant-pressure end, -1) and the closed valve (+1) with a per-pass damping, so slow closure lowers the peak automatically (peak = full surge x 2L/a / closure time). Unbalanced pressure forces act on every bend upstream of the valve (p A (d_in - d_out)) and on the closed valve.
* **force_history**: a force-time table at a point of a line (slug flow, relief thrust ramp, ...). **base_acceleration**: ground-motion table in g.
* **Method:** modal superposition with Newmark integration of each mode (damping `rs_damping`), modes to 150 Hz, **mode-acceleration static correction** for the modes above, so the quasi-static limit is exact. Checked against: SDOF step response (amplification 2 and the damped overshoot formula), quasi-static ramp = static solution (base shear and moment), ground acceleration ramp = mass x acceleration, the square wave and critical time of the surge, Korteweg wave speed, equilibrium of an axial force shared by two anchors.
* **QC:** `surge_pressure` error when design pressure + surge exceeds 1.33 x design pressure (B31.3 302.2.4 style) with the fix options in the message; the dynamic stress is reported as `stress_occasional`.
* **Not modelled:** fluid-structure interaction, column separation / cavitation, branches and pumps in the surge model, the downstream (negative) wave, nonlinear valve closure curves, friction other than the damping constant, gaps / friction at supports (all supports are held in the dynamic model), time-varying temperature. Use a surge program (AFT Impulse, Pipenet, Flowmaster) for the pressure history of a real network and import it as a force history.

## Pressure design, flange ratings and line sizing
`autoplant/design/` - checked in QC for every line that has a design pressure (set it per line, or in the design rules):
* **Wall thickness** (ASME B31.3 304.1.2: t = P D / 2(S E W + P Y) + corrosion, 12.5 % mill tolerance), S from the material table at the design temperature (import yours), Y by temperature, E from `joint_quality_factor`; error with the lightest sufficient schedule (Sch 40/80/160 table of B36.10M values - verify) or "even Sch 160 is not enough"; MAWP of the chosen wall is reported.
* **Flange class** from the spec's `rating` (150-2500): built-in ASME B16.5 group 1.1 (carbon steel) table as commonly tabulated - **verify it**, and override per class with `project.pt_ratings`; stainless / alloy lines are not covered by the built-in table (warning).
* **Line sizing** for lines with `flow_m3h`: velocity, API RP 14E erosional velocity, Darcy-Weisbach pressure drop (Swamee-Jain) with equivalent lengths of the routed pipe, fittings and valves; limits per phase in the design rules; recommended NPS; op `autosize` applies it (re-routes). Fluid properties come from the service name (placeholder tables).
* Output `design_report.csv`; per-line values in the viewer. Not covered: two-phase flow, compressible-flow pressure drop beyond the fractional limit, relief-valve sizing, pump head / NPSH, line-by-line pressure-temperature rating of valves and fittings (only the flange class).

## Pipework design rules
`autoplant/pipework.py` (post-processing of the routed model; nothing changes the routes):
* **Vents and drains:** high points of liquid lines get a vent, every low point a drain (NPS from the line size), at the middle of the extreme horizontal leg; shown in the MTO as assemblies; QC when the leg is too short.
* **Valves:** stem direction chosen (up, else sideways) from the handwheel envelope against equipment, steel and other pipes; `valve_access` warning when none is clear; `valve_operability` for handwheels above 2 m (chainwheel) - above 2.6 m a platform is generated (below).
* **Pump suction:** straight length >= 5 D before the suction flange. **Maintenance zones:** pump front and lifting space, exchanger bundle pull-out - warnings when something stands in them (checked, not yet avoided by the router).
* **Slope:** `slope_pct` per line, realised by support heights (`shim_mm`, stanchion height / shim plates); **insulation:** `insulation_mm` enlarges the clash radius in routing and QC and the weights; insulated surface gap check.

## Stress completions: codes, nozzles, flanges, expansion joints
* **Codes** (`set_stress code`): B31.3 (default), B31.1 (0.75 i M/Z, k = 1.15), EN 13480 (same formulas, your design stresses as Sh/Sc), B31.4 and B31.8 (pipelines: SL <= 0.75 x 0.72 SMYS / 0.75 F SMYS, SE <= 0.72 SMYS, occasional <= 0.8 SMYS; SMYS and F are project inputs, placeholder 245 MPa / 0.72). The formulas are standard hand-calculation level; the SIF / flexibility factors are B31.3 App. D for all codes. Allowable stresses for B31.1 / EN come from the material table - import yours.
* **Nozzle allowables:** per nozzle (`allow_force_n`, `allow_moment_nm`), per equipment kind (N and N*m per NPS inch, op `set_nozzle_allowables`) or global; used by the QC, the support loop and the spring selection. Screening check on resultants, **not** the API 610 / 617 / 661 sum rules and not a local shell stress (WRC 107 / 297 / FEA).
* **Flange leakage** at the equipment nozzle flanges: equivalent pressure P + 16 M / pi G^3 + 4 F / pi G^2 against the class rating at the design temperature (G = 1.13 x OD placeholder).
* **Expansion joints:** axial bellows on a line (`add_expansion_joint`: position, rate, capacity): modelled as a flexible element with the pressure thrust applied to both ends; the movement (axial / lateral) is checked against the capacity; warning when a thrust > 1 kN has no main anchor on the line. The tool does not place joints by itself (loops first); the expansion-failure message now tells you the capacity a joint would need.

## Inputs: Excel lists and vector P&ID drawings
* **DEXPI** `.xml`: both the older Proteus 4.x schema and the current **DEXPI 2.x** generic object model (`io_dexpi2.py`, flow direction taken from the file). Verified on the DEXPI 2.0.1 reference P&ID (5 equipment, 11 lines, 17 valves, all routed, QC clean) - the file is not redistributed here; set `DEXPI2_REFERENCE_PID` to run that test.
* **Excel** (`.xlsx`): sheets `Equipment`, `Nozzles` (optional), `Lines`; flexible headers and units in brackets (m, mm, bar, kPa, psi, F, C, m3/h, l/s, gpm); line numbers like 6"-P-1001-A1A-IH give size / service / class when columns are missing; template: `/api/lists-template` or `autoplant.io_lists.template_xlsx()`. Imported as a new project, or **merged** into an existing one (workspace Spec ribbon: *Import lists*): new items added, existing ones updated, affected lines re-routed.
* **P&ID drawings** (`autoplant/io_pid.py`): vector PDF or DXF -> a DRAFT project from the geometry and text (no OCR, no machine learning): equipment from tags (P-101A, V-201, E-105 ...) attached to their symbols, piping networks from the thick orthogonal lines, valves from small symbols on the pipe (type from a nearby tag), sizes / service / class from line numbers. A review overlay (`pid_review.svg`) and an import report list everything uncertain. **Limits:** flow direction is not read (assumed by equipment type, then left to right), no instruments / control loops, scanned images and DWG are rejected with a message (export DXF or vector PDF), tested on synthetic drawings in the common conventions - real drawings from your CAD system will need tuning, so always review the overlay.
* `autoplant.io_any.load_any` is the single entry point (CLI, web upload, API).

## External verification
* **NRC / Brookhaven benchmark** (`tests/test_benchmark_nrc.py`): NUREG/CR-1677 Vol. 1 Problem 1 (Hovgaard bend, two anchors, nine lumped masses) is rebuilt from the published report (https://www.osti.gov/biblio/6403318) and the modal solver reproduces the five published natural frequencies to within 0.4-2.7 % (28.65 / 56.64 / 82.52 / 145.0 / 167.1 Hz against 28.53 / 55.77 / 81.50 / 141.7 / 162.8 Hz) with a Karman flexibility factor on the bends. * **Problem 2 (coffee table)** from the same report (eighteen straight elements, fourteen lumped masses, branched frame): natural frequencies within 0.14-0.65 % of the report (8.749 / 8.858 / 17.53 / 40.62 / 41.90 Hz against 8.712 / 8.806 / 17.51 / 40.37 / 41.63 Hz); modal participation factors within 1-3 %; response-spectrum displacements of solution 2a (spectrum of Figure 2.2, X 1.0 / Y 0.6667 / Z 1.0) within 0.6-2.7 %. Only displacements and participation factors are compared - the member force tables, the grouping combination method and the thermal and transient modules are checked by closed-form tests, not by this benchmark. * **Problem 3** (21-node piping run with five bends, a lumped mass, eight boundary springs, read from the report's boundary-element table): the ten published frequencies are reproduced within 0.1-3.9 % (7.19 / 12.58 / 15.97 / 17.14 / 21.46 / 25.49 / 28.55 / 37.56 / 41.52 / 50.61 Hz against 7.118 / 12.65 / 15.80 / 17.19 / 21.39 / 25.01 / 28.59 / 36.41 / 40.67 / 48.73 Hz); the remaining spread does not change with a finer bend mesh. Two supports are cross-tied to ground points beside each other at 1e4 lb/in (printed `.1000E+05`; I first misread that as 1e5 and got modes up to 31 % off). **Open discrepancy:** the printed modal participation factors do not line up with mine mode by mode (the report's 12.65 Hz mode carries the 1.83 vertical participation, mine carries it at 7.2 Hz), so the frequencies agree but the mode shapes/ordering of the first two modes are not confirmed. * **Problem 4** (two-loop plant model: 97 nodes, 80 pipe elements, 20 boundary springs, 23 lumped masses, 30 reference frequencies) is transcribed in `tests/test_benchmark_nrc4.py`. The geometry check passes (every bend's tangent length equals R/tan(half-angle), which validates the transcribed coordinates and tangent-intersection points). **The frequencies are only partly reproduced**: after correcting a coordinate typo of mine, all 30 modes come out high by +2.5 % to +33 % (mean 13.6 %); the lowest steam-generator modes are 7.8 Hz against 6.1-6.6 Hz and the highest 50 Hz modes against 40 Hz. Neither bend flexibility, the reactor support springs, E, mass nor section thickness alone fixes the spectrum, and the cause is not identified. The test is marked `xfail`. * **Problem 5** (39 nodes, 32 pipe elements, two heavy valves with offset operators, three materials, six supports; `tests/test_benchmark_nrc5.py`): the eleven published frequencies are reproduced within 0.3-6.0 % (4.05 / 4.28 / 9.17 / 11.26 / 17.43 / 18.55 / 23.1 / 28.2 / 28.7 / 39.4 / 43.4 Hz against 4.036 / 4.257 / 9.116 / 11.19 / 17.11 / 18.17 / 22.38 / 27.19 / 28.01 / 37.98 / 40.97 Hz); the lowest six modes are within 2.1 %. The Karman flexibility factor is confirmed by this problem: scaling it by 0.7 or 1.4 raises the mean error from 2.3 % to 13 % / 7.7 %. * **Problem 6** (30/32 in. line, 41 pipe nodes, 40 elements, ten springs, 22 lumped masses; `tests/test_benchmark_nrc6.py`): the first ten published frequencies are within 1.2-2.4 % (6.47 / 10.17 / 13.50 / 14.74 / 15.55 / 17.86 / 19.37 / 20.10 / 21.86 / 29.35 Hz against 6.391 / 9.993 / 13.27 / 14.49 / 15.33 / 17.50 / 19.09 / 19.62 / 21.44 / 28.71 Hz) and all 28 legible ones within 9.3 %; the error grows with frequency, a trend shared by Problems 3 and 5 and not yet explained. * **Problem 7** (4 in / 3 in line with stiff valves, 54 pipe elements, 13 bends, anchors and vertical supports, 23 lumped masses; `tests/test_benchmark_nrc7.py`): all 22 published frequencies are reproduced within 0.2-1.4 % (5.04 / 7.84 / 8.21 / 9.00 / 9.33 / 9.92 / 13.3 / 15.06 / 15.15 / 17.82 ... 48.69 Hz against 5.034 / 7.813 / 8.193 / 8.977 / 9.312 / 9.895 / 13.22 / 14.96 / 15.07 / 17.75 ... 48.09 Hz), with no tuning. All seven benchmark problems are now transcribed; Problem 4 remains the one that is only partly reproduced.
* **Closed-form checks** (`tests/test_handcheck.py`): B31.3 304.1.2 thickness, API 520 gas (choked-flow equation) and liquid (orifice equation) relief areas, cantilever / simply supported deflection, restrained thermal force, guided-cantilever moment, Euler-Bernoulli natural frequencies.
* **As-built comparison** with a real Plant 3D model: see the `Piping.dcf` reader and `scripts/compare_dcf*.py` below.

## Plant 3D files: specs and PCF
* **Specs** (`autoplant/io_plant3d.py`): `.pspx` (an OPC zip of XML) and `.pspc` (the compiled spec, a plain SQLite database) are read as data files - through the normal spec import (file, zip of a `Spec_Sheets` folder, or a folder path). The `.pspc` gives, per size, the pipe (OD, schedule -> wall by B36.10M), 90 degree elbow centre-to-end, valve face-to-face / rating / ends / type, flange rating and type, reducer length, tees, the material and the pressure class; the `.pspx` adds the **branch table** (header x branch -> tee / reducing tee / olet / stub-in). With only a `.pspx` the schedules and valve list come from the part-family names and the dimensions are generic (reported). Not stored in these files: corrosion allowance, pressure-temperature tables, tee run / branch dimensions. Instrumentation, support and placeholder specs are skipped. Verified on the 17 spec files of the Autodesk sample project (set `PLANT3D_SPEC_DIR` to run that test).
* **PCF reader** (`autoplant/io_pcf.py`): isometric component files (Plant 3D, Isogen, CADWorx, AVEVA ...): units converted to mm, components with end / centre / branch points, the main run as a polyline (elbow CENTRE-POINT = bend vertex), and a summary (pipe length, elbows, tees, valves with type and position, flanges, supports, terminal points) for comparing against a model. Round-trips with this tool's own PCF export on the example plants. The PCF export now starts / ends the pipe behind the nozzle flange so the chain is continuous.
* **Data Manager P&ID export -> model** (`autoplant/io_plant3d_pid.py`): the Lines / Equipment / Nozzles / Instrumentation workbooks exported from Plant 3D's Data Manager become a project (`convert(lines, equipment, nozzles, instrumentation, specs)`). Line tags (`4"-CS300-P-1001`) give size / spec / service; segment From/To give the terminals; repeated segments are merged, extra terminals become branches (tees) and unknown references are reported. Equipment kinds come from the class name, vessel sizes from Height/Diameter. Not in the export (reported, assumed): design pressure / temperature, insulation, flow, in-line valves, nozzle-to-equipment links, positions and elevations. Sample project result: 14 equipment, 31 lines, all routed, 0 QC errors with the real CS300 spec (set `PLANT3D_DM_DIR` + `PLANT3D_SPEC_DIR` for that test).
* **3D model database** (`autoplant/io_plant3d_dcf.py`): a Plant 3D project's `Piping.dcf` (a SQLite file) gives every equipment item with its real position, nozzles (position, size, rating) and the piping networks (end equipment, pipe length, fittings, sizes, spec) in mm - the as-built reference for comparing generated routes (`PLANT3D_DCF` runs the real-file test).
* **Generated-vs-built comparison** (`scripts/compare_dcf.py Piping.dcf [spec_dir] [--max-tees N] [--verbose]`): for every network joining exactly two equipment items it gives the generator the real equipment / nozzle positions and compares pipe length and bend count with what Plant 3D built. Equipment sizes are not in the database, so a box around the nozzles is used - clash errors there can be artefacts of that box.
* **Per-line comparison** (`scripts/compare_dcf_lines.py Piping.dcf [spec_dir] [--drawing 1-PE-001.dwg]`): the database tags every component with its line number, so each line between two equipment items is compared individually (real pipe length, elbows, valves, tees vs the generated route between the same nozzles). The reader's `lines` list gives drawing, tag, size, spec, pipe length, fittings, end equipment and tapped lines.
* DWG files (the 3D models and P&IDs of a Plant 3D project) cannot be read here: use the PCF, IFC / STEP and Data Manager exports.

## Dimensioned GA drawings, supporting steel and platforms
* **GA sheets** carry dimension chains between equipment centres and overall dimensions (plan), a vertical chain of the main elevations, EL labels on the longest horizontal run of every line, and an equipment coordinate table (`ga_dimensions` in the drawing standard; the full list is `equipment_schedule.csv`).
* **Steel design** (`autoplant/design/steel.py`, simplified hand-calculation level, S275 placeholder): rack tier beams (point loads from the pipes, bending + deflection), rack columns (axial + bending, column curve b), pipe-support stanchions (HEB, cantilever) and platform framing; sections in `steel_schedule.csv`, on the supports, in the MTO; QC for members that nothing in the section list carries; the rack geometry in the 3D model stays at its nominal 300 mm members (warning with the size the loads need). Not covered: connections, lateral-torsional buckling, braced-bay design, foundations, seismic frame action.
* **Platforms** (`autoplant/structure.py`): decks, handrails, columns (none over the rack lane), ladder (<= 3 m) or stair with the footprint on the first clear side, for hand valves whose handwheel is above 2.6 m; in the IFC / DXF / STEP / viewer / GA, `platform_schedule.csv`, MTO (grating, handrail, access); QC for clashes and obstructed access. Not covered: platforms for instruments / manways, landings above 12 m, davits.

## Process checks: relief valves, NPSH, two-phase, vibration screening, spacing
`autoplant/process/` + `design/check.process_check` (all QC; inputs are per line / equipment, set in the data or with the ops `set_line` (`relief`, `two_phase`, `vapor_pressure`), `set_equipment_process`, `set_spacing`):
* **Relief valve sizing** (API 520 Part I, conventional valve, single phase: gas critical / sub-critical, steam, liquid with viscosity correction) -> required area, API 526 orifice letter (D..T), error when the specified orifice is too small, inlet-size warning. The area formulas were checked against the US-unit form of the equations; the inlet sizes per orifice are typical values - verify. **Discharge reaction force** of an open gas / steam stub from the momentum balance (subsonic or choked exit) now drives the PSV thrust case of the stress analysis when relief data is given. Not included: two-phase / flashing relief, balanced bellows Kb curves, fire-case heat input, relief network back-pressure and inlet-loss calculations.
* **Valve and flange rows** of the spec are checked against the design pressure / temperature (B16.5 group 1.1 table, override `pt_ratings`).
* **Pump NPSH available** on lines ending at a pump: pressure head + static head - friction - entrance loss, against the pump's `npshr_m` + margin; the liquid level defaults to half the vessel height (flagged as assumed).
* **Two-phase pressure drop** (Lockhart-Martinelli / Chisholm, with the homogeneous mixture density for the erosional check) from `two_phase` data; screening level, no flow-regime map.
* **Vibration screening:** rho v^2 of gas / mixture lines against two rule-of-thumb thresholds - a screening flag, not an Energy Institute assessment.
* **Fatigue:** `project.cycles` sets the B31.3 stress-range reduction factor f = 6 N^-0.2.
* **Automatic expansion joint** (`joints_auto`, off by default): when no loop fits, an axial joint at the middle of the longest straight run, capacity from the growth x 1.3; the nozzles act as main anchors (checked against their allowables, flagged by QC); logged in the stress log.
* **Safety spacing** (`process/spacing.py`): categories (pump, vessel, exchanger, storage, compressor, fired, flare, building) and a distance table - **placeholder values**, replace through `project.spacing_table`; warnings only (the layout engine does not use the table yet).

## Deployment
* `Dockerfile` and `docker-compose.yml` (data volume `/data`, health check `/api/health`, runs as a non-root user). Put it behind your HTTPS reverse proxy.
* **Single sign-on through the proxy:** set `AUTOPLANT_TRUSTED_USER_HEADER` (e.g. `X-Forwarded-User`) **and** `AUTOPLANT_TRUSTED_PROXIES` (the proxy's client address(es)); the header is honoured only from those addresses. Users are created on first sight with an unusable password and the role `AUTOPLANT_SSO_DEFAULT_ROLE` (default viewer) or the value of `AUTOPLANT_TRUSTED_ROLE_HEADER` (viewer | editor | admin). OIDC / SAML itself is the proxy's job (oauth2-proxy, Keycloak gatekeeper, Apache mod_auth_openidc ...).
* **Backup / restore:** `autoplant-backup backup <data_dir> <name-{date}.zip> --keep N` (consistent SQLite online backup + project folders, safe while the server runs), `autoplant-backup restore <zip> <empty dir>` (integrity check, rejects unsafe paths).
* Still single-node: SQLite on one server and in-process jobs (no job queue, no horizontal scaling).

## Drawings and the drawing standard
```bash
autoplant plant.xml -o out --outputs iso_pdf,iso_svg,iso_dxf,ga_pdf,ga_dxf --drawing-standard my_standard.json
```
Outputs: `isometrics.pdf` (one sheet per line), `iso/*.svg`, `iso_dxf/*.dxf`, `general_arrangement.pdf/.dxf`. Workspace -> **Draw** tab:
*Drawing standard...* uploads a JSON (company, project no., doc-number patterns, revision, sheet sizes, text/line sizes, switches for
dimensions/welds/balloons/coordinates/spools, spool max length, weld/spool numbering, general notes); *Standard template (JSON)* downloads the
built-in `iso_generic` to start from. A standard change keeps the geometry and regenerates all drawings (team projects: a revision, undoable).

**What "matching E3D format" means here:** the sheets follow widely used piping-isometric conventions and are fully configurable, but
nothing is copied from AVEVA (no AVEVA layouts, symbols, fonts or code, and no reverse engineering). To match *your* company's
E3D/ISODRAFT output exactly, send one finished isometric + one GA drawing (PDF/DXF) from a past project and the standard's fields
and symbol set can be tuned to it. Known limits: dimension placement is heuristic (a dimension can land on pipe in a congested loop);
isometrics are one sheet per line (no continuation sheets / spool-per-sheet yet); a very long plant is drawn on a single GA sheet
(no match-lines); no insulation/painting/tracing symbols, pipe supports or instrument tags yet.

## Piping spec import
```bash
autoplant plant.xml -o out --spec examples/spec_sample          # folder/.zip of CSVs, .xlsx or .json
```
Web: workspace -> **Spec** tab -> *Import spec...*, *Map class codes...* (map the plant's own class codes to your spec's),
*Spec template (zip)*, *Export spec (JSON)*. Tables (CSV file or workbook sheet): `classes, pipe, fittings, valves, flanges, branches`;
column names are flexible (`nps` inches or `dn` mm; see `autoplant/spec.py` for the aliases). `examples/spec_sample/` is a
**SAMPLE, not a real piping class** (pipe walls are ASME B36.10M, LR elbow = 1.5 x NPS, class-150 bolt counts; valve lengths and all
commodity codes are placeholders) - replace it with your company class.

Once a spec is imported it is **binding**: QC errors for a line class that is not in the spec, a size the class does not offer,
a valve type/size the class does not list, or a branch that the class's branch table forbids or omits. Without an imported spec the
built-in generic catalogue is used and QC says so. Changing the spec re-routes only lines whose pipe OD, elbow take-off or valve
length actually changed; spec import is a team revision and can be undone/restored like any edit.

STEP uses OpenCASCADE (`cadquery-ocp`), which is kept out of the main process (it can conflict with IfcOpenShell):
```bash
python -m venv .stepenv && .stepenv/bin/pip install cadquery-ocp
export AUTOPLANT_STEP_PYTHON=$PWD/.stepenv/bin/python
```
Without it, STEP is skipped with a clear message; everything else still runs.

## Verified so far (what was actually run)
* Unit/integration tests: 91 pass (STEP-with-OCP test runs when `AUTOPLANT_TEST_STEP_PYTHON` is set).
* **Public pilot data** (`scripts/fetch_pilot_data.sh`, then `python scripts/run_corpus.py pilot_data`):
  * Equinor DISC example P&ID (12 equipment, 29 piping segments incl. tees and boundary connections): reads, routes, QC passes in <1 s.
  * 100 of 259 public DEXPI example files produce a plant model; **all 100 route completely and pass QC**. The other 159 are
    not plant layouts (instrument/label/audit demos with no equipment or no piping) and are declined with a clear message.
* Drawings: all 791 isometric sheets for the 100 public P&ID models generate without errors (<2 s each); fabrication breakdown is checked for consistency (cut pieces + fittings = line length; spools sum to line length; no spool over the limit unless flagged).
* Supports: all 100 public P&ID models pass QC with supports; an 84-equipment / 97-line plant gets 1,177 supports in ~11 s with no support errors; support loads on every line add up to its weight; spans never exceed the allowable (or QC says why).
* Synthetic scale tests (not real plants): 170 lines on 120 equipment routed in ~50 s with 0 QC errors using the rack.
* Real browser test of the whole team flow with two users: create project, edit, markup, history, live revision banner.
* STEP read back with OpenCASCADE: solid count and bounding box match the model; tag names present.

## Known limitations (read before relying on it)
* **Design rules are placeholders** (`standards.py`, `validated=False`). Replace with your design basis (company spec,
  ASME B31.3 project reqs, NORSOK/DEP...); profiles can be JSON. All outputs are stamped accordingly.
* The AVEVA E3D "standard" is not defined anywhere in this repo: matching it needs your drawing/isometric standards and a
  reference deliverable set from a past project. Nothing here copies AVEVA code, formats, icons or screens (clean-room).
* P&ID files rarely contain equipment sizes, line lengths or supports, so sizes/geometry are **assumed** (flagged as QC warnings).
  Pipe size from the P&ID is used when present, otherwise NPS 4 (warned); branch sizes are assumed.
* No HVAC, cable trays, foundations or structural analysis beyond the simplified member checks; the stress analysis is preliminary (spring/snubber catalogues are generic; valve weights are estimated unless your spec gives them); P&ID recognition reads vector PDF / DXF only (no scans, no DWG).
* Pipe-rack: one straight rack along X, pipes up to ~NPS 14; rack steel is sized in the schedule but drawn at nominal members.
* Spec import reads our open table format. It does **not** read AVEVA's proprietary spec databases (no reverse engineering) - export your spec to CSV/Excel in this layout. Not yet modelled: spec breaks inside a line, tee run/branch dimensions unless you supply them, valve / fitting pressure-temperature ratings, per-class support/vent/drain rules.
* Auth is simple (scrypt passwords, session tokens, roles). Put it behind HTTPS and your SSO/reverse proxy for real use.
* The team database is SQLite on one server (fine for a small team, not a multi-node deployment).

## Roadmap
1. **Validate on a real project** (your P&ID, line list, spec, equipment data, an engineer-built model and a stress report to compare) - nothing here has been checked against real project data yet; design rules, material tables, catalogues, spacing table and the drawing standard are placeholders until then.
2. Reference-deliverable matching: drawing / isometric / BOM formats to your standard (needs your reference set).
3. API 610 / 617 / 661 nozzle rules and local shell stress (WRC 107 / 297) - need the standards' tables; buried pipe; fluid-structure interaction and cavitation in the surge model; two-phase / flashing relief; relief-network calculations.
4. Layout engine that uses the spacing table and the maintenance zones; PDF recognition with symbol detection for scanned drawings.
5. Cable trays, HVAC, instruments, electrical, underground; structural analysis beyond the member checks.
6. Multi-node deployment (job queue, PostgreSQL), desktop / mobile packaging.
