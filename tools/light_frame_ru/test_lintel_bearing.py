# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 OpenConstructionDesign Contributors
import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from lintel_bearing import check_bearing
from lintel_check import evaluate
from test_lintel_check import spec


def payload(basis="trial"):
    return {
        "member_id": "benchmark", "basis": basis,
        "contact": {side: {"width_mm": 150, "length_mm": 50, "source": "test seat"}
                    for side in ("left", "right")},
        "cases": [{"id": "test", "reaction_source": "test forces",
                   "resistance_source": "test inputs only",
                   "left": {"reaction_kn": 10, "design_resistance_mpa": 2},
                   "right": {"reaction_kn": 16, "design_resistance_mpa": 2}}],
    }


class BearingTests(unittest.TestCase):
    def setUp(self):
        self.report = evaluate(spec())

    def test_trial_never_returns_project_result(self):
        r = check_bearing(self.report, payload())
        self.assertEqual(r["status"], "TRIAL_ONLY")
        self.assertFalse(r["construction_ready"])
        c = r["cases"][0]
        self.assertAlmostEqual(c["left"]["pressure_mpa"], 10_000/7_500)
        self.assertAlmostEqual(c["right"]["capacity_kn"], 15)
        self.assertTrue(c["right"]["exceeds_input_resistance"])

    def test_same_case_cannot_override_calculated_reactions(self):
        r = evaluate(spec())
        s = payload()
        s["cases"][0]["id"] = r["cases"][1]["id"]
        s["cases"][0]["right"]["reaction_kn"] = 0
        out = check_bearing(r, s)
        self.assertEqual(out["status"], "BLOCKED_REACTION_MISMATCH")
        self.assertEqual(out["cases"], [])
        self.assertGreater(next(m["calculated_kn"] for m in out["mismatches"] if m["side"] == "right"), 15)

        for side in ("left", "right"):
            s["cases"][0][side]["reaction_kn"] = round(r["cases"][1][f"reaction_{side}_kn"], 3)
        out = check_bearing(r, s)
        self.assertEqual(out["status"], "TRIAL_ONLY")
        self.assertEqual(out["cases"][0]["right"]["reaction_kn"], r["cases"][1]["reaction_right_kn"])
        self.assertEqual(out["cases"][0]["reaction_binding"], "beam_calculation")
        s["basis"] = "project_uls"
        out = check_bearing(r, s)
        self.assertEqual(out["status"], "BLOCKED_PROJECT_CASE_IS_SCREENING")
        self.assertEqual(out["cases"], [])

    def test_cli_blocks_conflicting_same_case(self):
        cli = Path(__file__).with_name("lintel_check.py")
        with tempfile.TemporaryDirectory() as td:
            base, bearing = Path(td)/"beam.json", Path(td)/"bearing.json"
            base.write_text(json.dumps(spec()), encoding="utf-8")
            s = payload()
            s["cases"][0]["id"] = "trial-25"
            s["cases"][0]["right"]["reaction_kn"] = 0
            bearing.write_text(json.dumps(s), encoding="utf-8")
            run = subprocess.run([sys.executable, str(cli), "--input", str(base),
                                  "--bearing", str(bearing)], capture_output=True,
                                 encoding="utf-8", check=False)
            self.assertEqual(run.returncode, 2, run.stderr)
            row=json.loads(run.stdout)
            self.assertEqual(row["bearing_check"]["status"], "BLOCKED_REACTION_MISMATCH")
            self.assertFalse(row["construction_ready"])

    def test_project_comparison_exceedance_and_exact_limit(self):
        s = payload("project_uls")
        self.assertEqual(check_bearing(self.report, s)["status"], "INPUT_RESISTANCE_EXCEEDED")
        s["cases"][0]["right"]["reaction_kn"] = 15
        r = check_bearing(self.report, s)
        self.assertEqual(r["status"], "NO_EXCEEDANCE_IN_SUPPLIED_CASES")
        self.assertFalse(r["construction_ready"])
        self.assertAlmostEqual(r["cases"][0]["right"]["utilization"], 1)

    def test_missing_cases_do_not_use_the_screening_reactions(self):
        s = payload("project_uls")
        s["cases"] = []
        r = check_bearing(self.report, s)
        self.assertEqual(r["status"], "BLOCKED_MISSING_BEARING_CASES")
        self.assertEqual(r["cases"], [])

    def test_seats_resistances_and_evidence_are_required(self):
        for mut in (
            lambda p: p.update(member_id="wrong member"),
            lambda p: p["contact"]["right"].update(length_mm=51),
            lambda p: p["contact"]["right"].update(width_mm=151),
            lambda p: p["cases"][0]["left"].update(design_resistance_mpa=0),
            lambda p: p["cases"][0]["left"].update(reaction_kn=-1),
            lambda p: p["cases"][0].update(reaction_source=""),
            lambda p: p["cases"].append(copy.deepcopy(p["cases"][0])),
        ):
            s = payload()
            mut(s)
            with self.assertRaises(ValueError):
                check_bearing(self.report, s)

    def test_project_ifc_results_must_bind_to_exact_export(self):
        self.report["geometry_evidence"] = {"source_sha256": "1"*64}
        s = payload("project_uls")
        with self.assertRaises(ValueError):
            check_bearing(self.report, s)
        s["model_ifc_sha256"] = "0"*64
        with self.assertRaises(ValueError):
            check_bearing(self.report, s)
        s["model_ifc_sha256"] = "1"*64
        self.assertEqual(check_bearing(self.report, s)["status"], "INPUT_RESISTANCE_EXCEEDED")

    def test_cli_exit_codes_and_no_whole_lintel_approval(self):
        cli = Path(__file__).with_name("lintel_check.py")
        with tempfile.TemporaryDirectory() as td:
            base, bearing = Path(td)/"basic.json", Path(td)/"bearing.json"
            base.write_text(json.dumps(spec()), encoding="utf-8")
            for basis, code in (("trial", 0), ("project_uls", 3)):
                bearing.write_text(json.dumps(payload(basis)), encoding="utf-8")
                run = subprocess.run([sys.executable, str(cli), "--input", str(base),
                                      "--bearing", str(bearing)],
                                     capture_output=True, encoding="utf-8", check=False)
                self.assertEqual(run.returncode, code, run.stderr)
                result = json.loads(run.stdout)
                self.assertEqual(result["normative_result"], "NOT_EVALUATED")
                self.assertFalse(result["construction_ready"])
                self.assertIn("bearing_check", result)


if __name__ == "__main__":
    unittest.main()
