# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 OpenConstructionDesign Contributors
import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from lintel_check import evaluate
from beam_reference import simply_supported_udl


def spec():
    return {
        "member_id": "benchmark", "clear_opening_mm": 900, "width_mm": 150,
        "depth_mm": 150, "left_bearing_mm": 50, "right_bearing_mm": 50,
        "elastic_modulus_mpa": 9000,
        "load_cases": [
            {"id": f"trial-{p}", "source": "sensitivity, not project load",
             "uniform_load_kn_per_m": 0.1103248125,
             "point_loads": [{"x_mm": 600, "force_kn": p}]}
            for p in (10, 25)
        ],
    }


class LintelCheckTest(unittest.TestCase):
    def test_sensitivity_matches_external_solver(self):
        r = evaluate(spec())
        self.assertEqual(r["status"], "SCREENING_ONLY")
        self.assertFalse(r["construction_ready"])
        self.assertEqual(r["normative_result"], "NOT_EVALUATED")
        expected = ((0.4316308954, 3.7366, 6.36819, 2.22211),
                    (1.0744727089, 9.26293, 15.84188, 5.53790))
        for case, (d, rl, rr, m) in zip(r["cases"], expected, strict=True):
            # External solver values were sampled every 25 mm.
            self.assertAlmostEqual(case["deflection_mm"], d, delta=0.002)
            self.assertAlmostEqual(case["reaction_left_kn"], rl, delta=0.00002)
            self.assertAlmostEqual(case["reaction_right_kn"], rr, delta=0.00002)
            self.assertAlmostEqual(case["moment_kn_m"], m, delta=0.00002)
            self.assertAlmostEqual(case["bearing_right_mpa"], rr * 1000 / 7500,
                                   delta=0.00002)

    def test_missing_empty_null_and_zero_are_distinct(self):
        for value in (None, []):
            s = spec()
            s["load_cases"] = value
            r = evaluate(s)
            self.assertEqual(r["status"], "BLOCKED_MISSING_LOADS")
            self.assertEqual(r["cases"], [])
            self.assertFalse(r["construction_ready"])
        s = spec()
        del s["load_cases"]
        self.assertEqual(evaluate(s)["status"], "BLOCKED_MISSING_LOADS")
        s["load_cases"] = [{"id": "zero", "source": "zero-load verification",
                            "uniform_load_kn_per_m": 0, "point_loads": []}]
        r = evaluate(s)
        self.assertEqual(r["status"], "SCREENING_ONLY")
        self.assertEqual(r["cases"][0]["deflection_mm"], 0)

    def test_udl_and_equilibrium(self):
        r = simply_supported_udl(950, 150, 150, 9000, 1000)
        s = spec()
        s["load_cases"][0].update(uniform_load_kn_per_m=1, point_loads=[])
        a = evaluate(s)["cases"][0]
        self.assertAlmostEqual(a["deflection_mm"], float(r["max_deflection_mm"]), places=10)
        self.assertAlmostEqual(a["reaction_left_kn"], 0.475, places=12)
        self.assertAlmostEqual(a["reaction_right_kn"], 0.475, places=12)
        self.assertAlmostEqual(a["moment_kn_m"], float(r["max_bending_N_mm"]) / 1e6)

    def test_rejects_bad_assumptions(self):
        for field in ("source", "point_loads", "uniform_load_kn_per_m"):
            s = spec()
            del s["load_cases"][0][field]
            with self.assertRaises(ValueError):
                evaluate(s)
        for value in (float("nan"), -1, 950, True):
            s = spec()
            s["load_cases"][0]["point_loads"][0]["x_mm"] = value
            with self.assertRaises(ValueError):
                evaluate(s)

    def test_asymmetric_seats_and_point_loads(self):
        s = spec()
        s.update(left_bearing_mm=40, right_bearing_mm=80)
        s["load_cases"] = [{"id": "two-points", "source": "equilibrium benchmark",
                            "uniform_load_kn_per_m": 2,
                            "point_loads": [{"x_mm": 230, "force_kn": 4},
                                            {"x_mm": 710, "force_kn": 7}]}]
        report = evaluate(s)
        a = report["cases"][0]
        self.assertEqual(report["geometry"]["support_axis_span_mm"], 960)
        rr = (4*230 + 7*710)/960 + 0.96
        self.assertAlmostEqual(a["reaction_right_kn"], rr)
        self.assertAlmostEqual(a["reaction_left_kn"], 12.92-rr)
        self.assertAlmostEqual(a["bearing_right_mpa"], rr*1000/(150*80))
        self.assertAlmostEqual(a["balance_residual_kn"], 0)
        s["elastic_modulus_mpa"] = None
        r = evaluate(s)
        self.assertEqual(r["status"], "BLOCKED_MISSING_ELASTIC_MODULUS")
        self.assertEqual(r["cases"], [])


    def test_actual_cli_contract(self):
        cli = Path(__file__).with_name("lintel_check.py")
        with tempfile.TemporaryDirectory() as d:
            inp = Path(d) / "in.json"
            s = spec()
            for cases, status, code in ((s["load_cases"], "SCREENING_ONLY", 0),
                                         (None, "BLOCKED_MISSING_LOADS", 2)):
                payload = copy.deepcopy(s)
                payload["load_cases"] = cases
                inp.write_text(json.dumps(payload), encoding="utf-8")
                p = subprocess.run([sys.executable, str(cli), "--input", str(inp)],
                                   capture_output=True, encoding="utf-8", check=False)
                self.assertEqual(p.returncode, code, p.stderr)
                result = json.loads(p.stdout)
                self.assertEqual(result["status"], status)
                self.assertFalse(result["construction_ready"])


if __name__ == "__main__":
    unittest.main()
