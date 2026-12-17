<!-- SPDX-License-Identifier: AGPL-3.0-only -->
# Russian light-frame wall pilot

**Preview only — not for construction or material procurement.**

This is an experimental, standalone Python companion generator that produces OCD Lua geometry. It does not modify the existing timber generator, normative pack, FEM solver or graphical interface. The first supported case is a single straight wall with optional rectangular window and floor-level rough door openings. The pilot uses ordinary nominal 50 × 100, 50 × 150 and 50 × 200 mm boards. These sections and input stud spacing are project constraints, not normative design recommendations.

## Run

From the repository root, with Python 3.10+ and no third-party Python packages:

```sh
python3 tools/light_frame_ru/generator.py --input tools/light_frame_ru/example.json --out frame-preview
python3 -m unittest discover -s tools/light_frame_ru -v
python3 tools/light_frame_ru/beam_reference.py
```

The example is synthetic; it is not a designed wall for an actual house. It yields 31 separate board solids and a gross geometric timber volume of 0.414375 cubic metres, including full-length top plates, studs, explicit proposed headers and rough opening framing. All geometry is in integer millimetres; output Lua converts to metres. The output folder must not already exist. Unknown input keys and unsupported geometry are rejected.

- `preview_report.json`: geometry, member IDs, dimensions, quantities and pending normative checks.
- `preview_not_for_construction.lua`: a script for OCD's existing Lua API.
- `cut_list_preview.csv`: theoretical part dimensions for debugging only, explicitly marked as not for construction. It has no tolerances, saw kerf, waste, purchasing lengths or fabrication approval.

## Native integration (not yet verified)

With a separately built and compatible OCD CLI, attempt the native smoke test:

```sh
ddc run --new frame-preview/preview_not_for_construction.lua --out panel-preview.ddc
ddc info panel-preview.ddc --verify --json
```

The recipe uses the existing rectangular-profile extrusion and IFC-member APIs. The tests execute emitted Lua against a mock host using Lua 5.4 if available; they do not prove native geometry, IFC export or editable analytical beam behaviour. Native CLI and GUI checks remain required. Do not treat geometric integrity as structural adequacy.

## Normative boundary

The requirements manifest records SP 352.1325800.2017, its observed amendment 1, clause 5.2 and the referenced SP 20.13330, SP 22.13330 and SP 64.13330. Exact applicable editions, amendments, provisions and calculation methods still require independent confirmation. No partial check is labelled a normative pass. All engineering checks remain `not_evaluated`. The output always has `construction_ready: false`, and the CLI refuses `--require-construction-ready` without creating output.

The geometry generator does not select or calculate recommended header plies, board sizes or stud spacing from loads. They are explicit concept inputs. The preview generator itself does not analyse strength, bearing, stability, deflection, sheathing, connections, anchorage, uplift, fire, moisture, enclosure, roof/floor interaction, corners or foundation. It cannot provide a whole-building design. Do not use any generated output to build, cut or purchase materials.

## Verification roadmap

1. Confirm normative applicability, editions, amendment dates, and clause-by-clause requirements with a qualified structural engineer.
2. Add non-overridable calculation rules for loads and combinations, timber grades, actual dimensions, material properties, support conditions and limit states, with traceable normative references and regression cases.
3. Compare the native FEM solver and independent SCAD calculations on analytical benchmarks, then on representative members, connections and complete panels. The separate `beam_reference.py` is an exact-arithmetic, synthetic simply-supported uniformly loaded beam benchmark, not an SP compliance calculation. The independent lintel screening check is described below; it does not verify the native FEM solver.
4. Verify native geometry and model persistence, then extend to wall joints, wall systems, bracing, floors, roofs and foundations. Release for actual construction requires independently checked engineering calculations and applicable professional review.

The Russian standards source URLs and specific missing checks are recorded in `requirements.json`.

## Lintel screening (separate CLI)

```sh
python3 tools/light_frame_ru/lintel_check.py --input tools/light_frame_ru/lintel_example.json
```

This optional companion command screens one **solid rectangular** lintel on two simple
supports. It uses the clear opening plus half of each bearing length as the span
between support centers. Point load positions are measured from the left support
axis; uniform load acts over the whole modeled span. Input uses mm, MPa, kN, and kN/m
as named. Full-width bearing and a supplied elastic modulus are assumed. The user
supplies the loads and their source for each case, including any lintel self-weight.
It reports support reactions, elastic bending stress and instantaneous deflection,
and mean contact pressure. It does not infer a roof load from geometric contact or
from the absence of a roof support right above the opening.

Missing, null, or empty load cases give `BLOCKED_MISSING_LOADS`; no elastic modulus
gives `BLOCKED_MISSING_ELASTIC_MODULUS` when cases are present. Blocking and invalid
inputs return exit code 2. A successful numerical run returns exit code 0 and
`SCREENING_ONLY`, never approval. In all reports, `construction_ready` stays false.
This command does not change generator geometry, wall preview checks, or the OCD GUI.

The example uses test loads, not a design combination. The tests compare the elastic
solution to the closed-form uniform load case and to independently modeled
concentrated-load displacement samples. They do not establish conformity.
Local bearing resistance, strength/stability, stiffness over time, fasteners, and
the project load path and combinations under SP 64 and SP 20 are outside the command.

## Read a lintel and its seats from a panel IFC

The optional IFC mode needs IfcOpenShell (verified with 0.9.0.post1). It does not
use or require the desktop application or change the IFC.

```sh
python3 tools/light_frame_ru/lintel_check.py --ifc panel.ifc --member "HEADER-01"
python3 tools/light_frame_ru/lintel_check.py --ifc panel.ifc --member "HEADER-01" --loads loads.json
```

Select the beam by its exact IFC name or GlobalId. Supply a panel-only IFC (up to
500 represented beams, members, columns, or building-element proxies). The program
reads tessellated geometry in world coordinates and checks the six exterior faces.
It supports rectangular members aligned to project X/Y, with one full-width
rectangular geometric seat at each end. It stops for missing, ambiguous, partial,
penetrating or intermediate seats in this supported geometry; the tolerance is
0.05 mm for coordinate comparisons only. The opening is measured between the inner
faces of the seats; left and right are defined by increasing longitudinal coordinate.
Each report includes the detected elements and the source IFC fingerprint.

Without a loads file the command still reports the extracted geometry, but returns
exit code 2 with `BLOCKED_MISSING_LOADS`. The optional loads JSON can contain only
`elastic_modulus_mpa` and `load_cases`; copy those keys from the example. There is
no manual geometry override in IFC mode. Invalid model geometry has status
`BLOCKED_MODEL_GEOMETRY`. A detected seat is not proof of actual load transfer,
wood grade or capacity. This is not a direct PLN or DDC reader or a GUI feature.

## Optional comparison against bearing resistance

```sh
python3 tools/light_frame_ru/lintel_check.py --input tools/light_frame_ru/lintel_example.json --bearing tools/light_frame_ru/lintel_bearing_example.json
```

The optional bearing file supplies effective contact length and width at each
end, not larger than the geometry. Provide an explicit reaction and final
design resistance across grain per end and combination, with their sources.
The command compares mean pressure (reaction divided by effective area) against
the supplied resistance. It does not choose resistance or factors under SP 64,
derive project reactions from trial loads, check splitting, extrapolate load
combinations or approve a connection. A project case tied to IFC must supply the
exact `model_ifc_sha256` from the geometry report. The member ID must match.

A `trial` remains `TRIAL_ONLY` even if both contacts are below the supplied
values. Missing bearing cases block the comparison. With `project_uls` the
output flags numerical exceedance (exit 3); otherwise it reports only that
there is no exceedance in the supplied cases. This is not a compliance
decision, including when all provided cases come from a project model. The
existing beam analysis retains its original status and fail-closed behavior.
