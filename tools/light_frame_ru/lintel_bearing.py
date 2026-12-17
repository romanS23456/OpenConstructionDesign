# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 OpenConstructionDesign Contributors
"""Compare supplied end reactions with supplied timber bearing resistance."""

from lintel_check import fields, label, number


def check_bearing(report, inputs):
    fields(inputs, ("member_id", "basis", "contact"), ("cases", "model_ifc_sha256"))
    if inputs["member_id"] != report["member_id"]:
        raise ValueError("bearing inputs identify a different member")
    basis = inputs["basis"]
    if basis not in ("trial", "project_uls"):
        raise ValueError("bearing basis must be trial or project_uls")
    actual_sha = report.get("geometry_evidence", {}).get("source_sha256")
    specified_sha = inputs.get("model_ifc_sha256")
    if (specified_sha is not None and (not actual_sha or specified_sha != actual_sha)
            or actual_sha and basis == "project_uls" and specified_sha is None):
        raise ValueError("bearing inputs must identify the matching IFC export SHA-256")

    sides = ("left", "right")
    seats = fields(inputs["contact"], sides)
    geometry = report["geometry"]
    contact = {}
    for side in sides:
        seat = fields(seats[side], ("width_mm", "length_mm", "source"))
        w = number(seat["width_mm"], "effective contact width", geometry["width_mm"], positive=True)
        l = number(seat["length_mm"], "effective contact length", geometry[f"{side}_bearing_mm"],
                   positive=True)
        contact[side] = {"width_mm": w, "length_mm": l, "area_mm2": w*l,
                         "source": label(seat["source"], "contact source")}

    raw = inputs.get("cases")
    cases = []
    if raw is not None and (not isinstance(raw, list) or len(raw) > 100):
        raise ValueError("bearing cases must be null or a list of up to 100 cases")
    for item in raw or []:
        c = fields(item, ("id", "reaction_source", "resistance_source", *sides))
        row = {name: label(c[name], name) for name in ("id", "reaction_source", "resistance_source")}
        for side in sides:
            side_input = fields(c[side], ("reaction_kn", "design_resistance_mpa"))
            force = number(side_input["reaction_kn"], "compressive reaction kN", 10000)
            resistance = number(side_input["design_resistance_mpa"], "bearing resistance MPa", 1000,
                                positive=True)
            area = contact[side]["area_mm2"]
            capacity = resistance*area/1000
            row[side] = {
                "reaction_kn": force, "pressure_mpa": 1000*force/area,
                "design_resistance_mpa": resistance, "capacity_kn": capacity,
                "utilization": force/capacity, "exceeds_input_resistance": force > capacity,
            }
        cases.append(row)
    if len({c["id"] for c in cases}) != len(cases):
        raise ValueError("bearing case IDs must be unique")
    exceeds = any(c[s]["exceeds_input_resistance"] for c in cases for s in sides)
    if not cases:
        status = "BLOCKED_MISSING_BEARING_CASES"
    elif basis == "trial":
        status = "TRIAL_ONLY"
    elif exceeds:
        status = "INPUT_RESISTANCE_EXCEEDED"
    else:
        status = "NO_EXCEEDANCE_IN_SUPPLIED_CASES"
    return {
        "schema": "ocd.light_frame_ru.bearing_comparison.v1",
        "status": status, "input_basis": basis, "construction_ready": False,
        "member_id": report["member_id"], "model_ifc_sha256": actual_sha,
        "contact": contact, "cases": cases,
        "scope": "Mean compression across grain at supplied bearing contacts only.",
        "not_evaluated": ["validity_and_completeness_of_project_combinations",
                          "actual_effective_contact", "resistance_selection",
                          "splitting", "stability", "connections", "construction_release"],
    }
