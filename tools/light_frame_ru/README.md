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

## Native panel round-trip (headless)

With a separately built OCD CLI, run the native preview:

```sh
ddc run --new frame-preview/preview_not_for_construction.lua --out panel-preview.ddc
ddc info panel-preview.ddc --verify --json
```

The recipe uses the existing rectangular-profile extrusion and IFC-member APIs. To
generate two synthetic panel revisions, reopen both as native projects, compare
quantities and show that the old lintel case is refused for the new model:

```sh
python3 tools/light_frame_ru/native_panel_smoke.py --ddc target/debug/ddc --out panel-round-trip
```

This is headless automation on new files, not interactive editing of an existing
window, a native analytical-frame generator, or structural approval. The Python
unit tests also exercise emitted Lua against a mock host when Lua is available.


## Native window move (one isolated pilot panel)

Use the `before/panel.ddc` from the native round-trip above. Open it in OCD, open
the project/File menu, then choose **Timber pilot: move window**. The editor
recognizes the complete `OCD_DEMO` panel geometry, not just its name. In the
**Left edge of opening, mm** field, change 650 to 1350. **Preview** updates the
proposed board list without changing the model. **Apply** moves the opening,
updates the framing, and records one undoable operation. **Copy cut list CSV**
copies the currently shown (proposed or current) preview list with the
`PREVIEW_NOT_FOR_CONSTRUCTION` status. Use Save As for the reviewed model.

This command supports only this isolated pilot (4200 × 3000 × 150 mm, one
900 × 1200 mm rough opening at a 900 mm sill height). It does not edit general
BIM windows or TF-01. It will refuse a preview from a changed model or a different
open document. After Apply, old revision-bound lintel cases are stale; run a
new trial for the saved revision. The cut list and all checks remain previews,
not verified engineering or fabrication documents.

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
500 represented physical elements; beams, members, columns, or building-element proxies are eligible as supports). The program
reads tessellated geometry in world coordinates and checks the six exterior faces.
It supports rectangular members aligned to project X/Y, with one full-width
rectangular geometric seat at each end. It stops for missing, ambiguous, partial,
penetrating or intermediate seats in this supported geometry. An underside contact
from another represented physical element also blocks screening instead of counting
as a seat. The tolerance is 0.05 mm for coordinate comparisons only. The opening is
measured between the inner faces of the seats; left and right are defined by
increasing longitudinal coordinate.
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

A `trial` remains `TRIAL_ONLY` and reports the numerical comparison of the
supplied pressures and resistances. Missing bearing cases block the comparison.
`project_uls` is blocked (exit 2) until the tool can bind the case and reactions
to verified analysis results for the same model revision. An IFC fingerprint
identifies the geometry, not the calculation. The beam screening status is
independent of this bearing check.

## Panel transfer and integrated verification

```sh
python3 tools/light_frame_ru/transfer_panel.py --input panel-local-mm.json --out transfer
ddc run --new transfer/transfer_preview.lua --out panel.ddc
ddc info panel.ddc --verify --json
ddc open panel.ddc --export ifc panel.ifc --export obj panel.obj
python3 tools/light_frame_ru/transfer_panel.py --verify-report transfer/transfer_report.json --obj panel.obj
python3 tools/light_frame_ru/lintel_check.py --ifc panel.ifc --member "AF_TRANSFER_0004 1000x150" --loads loads.json
```

The example member name is illustrative; use the manifest's `native_id` and the
exported IFC member name or GlobalId. Supply explicit millimetre geometry in the
transfer schema; arbitrary rotations, positive board overlaps, and blocked
openings are not supported. Use a documented local origin for export; verify the
native output rather than assuming it preserved coordinates. No project fixtures
are needed for the unit tests or published with this tool.

Both inputs use the same case-sensitive ID rule: start with a letter or digit;
use letters, digits or `._:-` in Unicode NFKC form. Spaces and invisible/control
characters are rejected rather than stripped. For the same case ID, the bearing
comparison uses the beam's calculated reaction. A difference greater than 0.001 kN
on either end blocks the comparison (exit 2); the external value cannot replace the
calculation. A different ID or a source label is not evidence that a case came from
the project analysis. Separately supplied reactions are permitted only as trials.
The IFC check blocks on a
possible whole-lintel interference with any represented physical element in the
panel export, not just the seats. This is a conservative box check, not a clash
analysis of the entire building; complex bounding boxes may require manual
review, and face contact within coordinate tolerance does not count as overlap.

## Native implementation direction

Permanent product capabilities belong in the existing Rust crates. Keep this
Python suite as an independent reference, transfer tool and regression harness.
Use the existing native FEM library rather than starting a separate solver.

- Generation: `ddc-gen`, based on validated native BIM elements in `ddc-model`.
- Model extraction and collision checks: reuse `ddc-model` and `ddc-geom`.
- Structural inputs, provenance and result storage: `ddc-calc`; use `ddc-fem`
  for mechanics and compare external project results with SCAD independently.
- Verified normative rules, quantities, schedules and drawings: add alongside
  the existing Rust model and application tools; expose through the app and MCP
  only after reproducible tests link inputs, model revision and results.

The native pilot uses the existing FEM solver and reads the saved panel directly:

```sh
ddc lintel-screen panel.ddc case.json
```

```json
{
  "lintel": "header",
  "left_support": "left_stud",
  "right_support": "right_stud",
  "e_pa": 9000000000,
  "uniform_n_per_m": 0,
  "points": [{"x_m": 0.6, "downward_n": 10000}]
}
```

Names must identify exactly one solid each. Left and right are in positive model
X or Y order, and point offsets start at the left bearing centroid. This command
accepts an isolated panel of straight, uncut boxes with two full-width contacting
end seats. It refuses overlapping lintels or unexpected contact below, reads a
private copy, never writes the model, and does not infer a material grade, loads,
strength or code compliance. It always reports `construction_ready: false`.
Reports include a `model_revision` for the private snapshot used. Pass that
value in a future case to reject stale geometry. An omitted revision produces an
explicitly unbound trial. A matching snapshot does **not** authenticate the load
or turn the result into a project check.
Use the independent reference tests for numerical checks and retain the separate
structural model for design verification. GUI selection, slanted or compound
members, and automatic load take-down are outside this pilot.
