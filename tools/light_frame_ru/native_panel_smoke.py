# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 OpenConstructionDesign Contributors
"""Generate and independently reopen two synthetic native panel revisions."""

import argparse
import csv
import hashlib
import json
from pathlib import Path
import subprocess

from generator import build_files, write_new_directory


def call(ddc, *args, expected=0, json_result=False):
    run = subprocess.run([str(ddc), *map(str, args)], capture_output=True, text=True, check=False)
    if run.returncode != expected:
        raise RuntimeError(f"ddc {args[0]} returned {run.returncode}: {run.stdout} {run.stderr}")
    return json.loads(run.stdout) if json_result else run.stdout


def require(condition, detail):
    if not condition:
        raise RuntimeError(detail)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_json(path, value):
    with path.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, indent=2)
        stream.write("\n")


def obj_x_vertices(path):
    # The native OBJ exporter emits one group per model element, with metres in X.
    by_id, current = {}, None
    with path.open(encoding="utf-8") as lines:
        for line in lines:
            if line.startswith("g solid:"):
                current = int(line.partition(":")[2])
                by_id[current] = []
            elif line.startswith("v ") and current is not None:
                by_id[current].append(float(line.split()[1]))
    return by_id


def revision(ddc, out, stem, x_mm):
    spec = {
        "schema": "ocd.light_frame_ru.wall.v1", "units": "mm",
        "wall": {"id": "OCD_DEMO", "length_mm": 4200, "height_mm": 3000,
                 "board_depth_mm": 150, "max_stud_spacing_mm": 600, "top_plates": 2,
                 "openings": [{"id": "W01", "kind": "window", "x_mm": x_mm, "width_mm": 900,
                               "sill_mm": 900, "height_mm": 1200, "header_depth_mm": 150, "header_plies": 1}]},
    }
    folder = out / stem
    files = build_files(spec)
    write_new_directory(folder, files)
    write_json(folder / "intent.json", spec)
    model = folder / "panel.ddc"
    call(ddc, "run", "--new", folder / "preview_not_for_construction.lua", "--out", model)
    signature = digest(model)
    info = call(ddc, "info", model, "--verify", "--json", json_result=True)
    require(info["verify"]["status"] == "ok", "saved native model did not verify")
    report = json.loads(files["preview_report.json"])
    with (folder / "cut_list_preview.csv").open(newline="", encoding="utf-8") as stream:
        count = len(list(csv.DictReader(stream)))
    require(info["counts"]["solid"] == report["part_count"] == count, "native, preview and schedule counts differ")
    volume = sum(level["categories"].get("member", {}).get("volume", 0) for level in info["levels"])
    require(abs(volume - report["volume_m3"]) < 1e-8, "native and scheduled volumes differ")
    lintel, = (p for p in report["parts"] if p["role"] == "header")
    left, right = sorted((p for p in report["parts"] if p["role"] == "jack"), key=lambda p: p["x_mm"])
    # The native Lua builder's persisted name has a section-size suffix.
    case = dict(lintel=lintel["id"] + " 1000x50", left_support=left["id"] + " 50x150",
                right_support=right["id"] + " 50x150", e_pa=9e9, uniform_n_per_m=0.0,
                points=[{"x_m": 0.6, "downward_n": 10000.0}])
    trial = folder / "trial.json"
    write_json(trial, case)
    result = call(ddc, "lintel-screen", model, trial, json_result=True)
    require(result["construction_ready"] is False, "preview must never approve construction")
    require(result["case_binding"] == "unbound_trial", "fresh manual case must not claim model binding")
    for key, exact in (("clear_opening_m", 0.9), ("left_bearing_m", 0.05), ("right_bearing_m", 0.05)):
        require(abs(result["geometry"][key] - exact) < 1e-8, f"incorrect native {key}")
    expected_right = 10000.0 * 0.6 / 0.95
    require(abs(result["screening"]["right_reaction_n"] - expected_right) < 1e-5,
            "native reaction disagrees with the independent moment balance")
    obj = folder / "native_panel.obj"
    call(ddc, "open", model, "--export", "obj:m", obj)
    vertices = obj_x_vertices(obj)
    require(len(vertices) == count, "native mesh does not contain every part")
    seats = []
    for side, expected in (("left_support", left), ("right_support", right)):
        xs = vertices[result["members"][side]["id"]]
        face = min(xs) * 1000
        require(abs(face - expected["x_mm"]) < 1e-6, "native support coordinate differs from the preview")
        seats.append(round(face, 6))
    require(digest(model) == signature, "read-only check modified the model")
    write_json(folder / "native_info.json", info)
    write_json(folder / "trial_result.json", result)
    return case, {"opening_left_mm": x_mm, "jack_left_faces_mm": seats,
                  "parts": count, "timber_m3": volume, "model_revision": result["model_revision"], "sha256": signature}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ddc", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    ddc = args.ddc.resolve(strict=True)
    out = args.out.resolve()
    out.mkdir()  # evidence is never silently overwritten
    old_case, old = revision(ddc, out, "before", 650)
    new_case, new = revision(ddc, out, "after", 1350)
    require([old["parts"], new["parts"]] == [21, 22], "expected change in the preview schedule")
    require([b-a for a, b in zip(old["jack_left_faces_mm"], new["jack_left_faces_mm"])] == [700, 700],
            "expected both jack studs to move with the opening")
    require(old["model_revision"] != new["model_revision"], "different geometry must not have the same model revision")
    old_bound = {**old_case, "model_revision": old["model_revision"]}
    write_json(out / "original-bound-case.json", old_bound)
    verified = call(ddc, "lintel-screen", out / "before" / "panel.ddc",
                    out / "original-bound-case.json", json_result=True)
    require(verified["case_binding"] == "snapshot_matched_trial", "original trial binding was not recognised")
    write_json(out / "old-revision-targeting-new-members.json", {**new_case, "model_revision": old["model_revision"]})
    rejected = call(ddc, "lintel-screen", out / "after" / "panel.ddc",
                    out / "old-revision-targeting-new-members.json", expected=2, json_result=True)
    require(rejected["error"] == "stale_model_revision" and "screening" not in rejected,
            "stale case must not produce calculation results")
    write_json(out / "proof.json", {"construction_ready": False, "before": old, "after": new, "stale_case": rejected})
    print(f"Native models reopened: {old['parts']} → {new['parts']} parts. Old calculation case blocked.")


if __name__ == "__main__":
    main()
