#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 OpenConstructionDesign Contributors
"""Elastic screening only: a solid rectangular lintel with two simple supports."""
import argparse
import json
import math
from pathlib import Path
import sys
from unicodedata import normalize


def fields(obj, required, optional=()):
    if not isinstance(obj, dict) or set(required) - obj.keys() or obj.keys() - set((*required, *optional)):
        raise ValueError(f"expected fields {', '.join(required)}; optional: {', '.join(optional)}")
    return obj


def number(value, name, maximum, *, positive=False):
    minimum = 0.001 if positive else 0
    if type(value) not in (int, float) or not minimum <= value <= maximum:
        raise ValueError(f"{name}: expected a number in [{minimum}, {maximum}]")
    return float(value)


def label(value, name):
    if not isinstance(value, str) or not value.strip() or len(value) > 250:
        raise ValueError(f"{name}: expected a nonempty string, up to 250 characters")
    return value


def case_id(value):
    """Validate a canonical, case-sensitive ID without silently renaming it."""
    if (not isinstance(value, str) or not 1 <= len(value) <= 250
            or not value[0].isalnum() or normalize("NFKC", value) != value
            or not all(c.isalnum() or c in "._:-" for c in value)):
        raise ValueError("case ID: use a canonical identifier with letters/digits or ._:-, without spaces")
    return value


def solve_case(c, l, w, h, e, left, right):
    fields(c, ("id", "source", "uniform_load_kn_per_m", "point_loads"))
    identifier = case_id(c["id"])
    source = label(c["source"], "source")
    q = number(c["uniform_load_kn_per_m"], "uniform_load_kn_per_m", 10000)
    # Numerically, kN/m is N/mm. Point loads and all internal forces use N.
    if not isinstance(c["point_loads"], list) or len(c["point_loads"]) > 100:
        raise ValueError("point_loads: expected a list of up to 100 loads")
    points = []
    for p in c["point_loads"]:
        fields(p, ("x_mm", "force_kn"))
        x = number(p["x_mm"], "x_mm", l, positive=True)
        if x >= l:
            raise ValueError("point load must be strictly between the support axes")
        points.append((x, 1000 * number(p["force_kn"], "force_kn", 10000)))
    points.sort()
    total = q * l + sum(p for _, p in points)
    rl = q*l/2 + sum(p*(l-x)/l for x, p in points)
    rr = q*l/2 + sum(p*x/l for x, p in points)

    def moment(x):
        return rl*x - q*x*x/2 - sum(p*max(0., x-a) for a, p in points)

    breaks = sorted({0., l, *(a for a, _ in points)})
    critical = breaks.copy()
    if q:
        for a, b in zip(breaks, breaks[1:]):
            x = (rl - sum(p for xp, p in points if xp <= a))/q
            if a < x < b:
                critical.append(x)
    m = max(map(moment, critical))
    inertia = w*h**3/12
    # Macaulay integration of M(x), enforcing zero vertical movement at both supports.
    c1 = rl*l*l/6 - q*l**3/24 - sum(p*(l-a)**3 for a, p in points)/(6*l)

    def slope_scaled(x):
        return c1 - rl*x*x/2 + q*x**3/6 + sum(p*max(0., x-a)**2/2 for a, p in points)

    lo, hi = 0., l
    for _ in range(60):
        mid = (lo + hi)/2
        if slope_scaled(mid) > 0:
            lo = mid
        else:
            hi = mid
    at = (lo + hi)/2 if total else None
    d = 0.
    if at is not None:
        x = at
        d = (c1*x - rl*x**3/6 + q*x**4/24
             + sum(p*max(0., x-a)**3/6 for a, p in points))/(e*inertia)
    return {
        "id": identifier, "source": source,
        "uniform_load_kn_per_m": q,
        "point_loads": [{"x_mm": x, "force_kn": p/1000} for x, p in points],
        "total_load_kn": total/1000, "reaction_left_kn": rl/1000,
        "reaction_right_kn": rr/1000, "balance_residual_kn": (rl+rr-total)/1000,
        "moment_kn_m": m/1e6, "bending_stress_mpa": m/(w*h*h/6),
        "bearing_left_mpa": rl/(w*left), "bearing_right_mpa": rr/(w*right),
        "deflection_mm": d, "deflection_at_mm": at,
    }


def evaluate(s):
    geometry = ("clear_opening_mm", "width_mm", "depth_mm", "left_bearing_mm", "right_bearing_mm")
    fields(s, ("member_id", *geometry), ("elastic_modulus_mpa", "load_cases"))
    clear, w, h, left, right = (number(s[k], k, 20000, positive=True) for k in geometry)
    e = s.get("elastic_modulus_mpa")
    if e is not None:
        e = number(e, "elastic_modulus_mpa", 100000, positive=True)
    l = clear + (left+right)/2
    cases = s.get("load_cases")
    if cases is not None and (not isinstance(cases, list) or len(cases) > 100):
        raise ValueError("load_cases: expected null or a list of up to 100 cases")
    status = "SCREENING_ONLY" if cases and e else (
        "BLOCKED_MISSING_LOADS" if not cases else "BLOCKED_MISSING_ELASTIC_MODULUS")
    missing = (["load_cases"] if not cases else []) + (["elastic_modulus_mpa"] if not e else [])
    results = [solve_case(c, l, w, h, e or 1, left, right) for c in (cases or [])]
    if len({c["id"] for c in results}) != len(results):
        raise ValueError("load case IDs must be unique")
    return {
        "schema": "ocd.light_frame_ru.lintel_screening.v1",
        "member_id": label(s["member_id"], "member_id"), "status": status,
        "normative_result": "NOT_EVALUATED", "construction_ready": False,
        "missing": missing, "geometry": {**{k: s[k] for k in geometry},
                                         "support_axis_span_mm": l,
                                         "elastic_modulus_mpa": e},
        "assumptions": [
            "Solid rectangle; simple supports at centers of full-width bearing seats.",
            "Only downward point loads between axes and uniform load over the axis span.",
            "Loads are supplied by the caller, including any self-weight; no overhang loads.",
            "Instantaneous bending deflection only; no shear deformation or creep.",
            "Mean contact pressure, not a local timber bearing resistance check.",
        ],
        "not_evaluated": ["project_load_path", "normative_load_combinations",
                          "timber_resistance_and_stability", "connections", "construction_release"],
        "cases": results if status == "SCREENING_ONLY" else [],
    }


def reject_duplicate_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--input", type=Path, help="manual geometry and loads JSON")
    source.add_argument("--ifc", type=Path, help="read geometry from a panel IFC")
    parser.add_argument("--member", help="exact IFC name or GlobalId of the lintel")
    parser.add_argument("--loads", type=Path, help="optional JSON with only stiffness and load cases")
    parser.add_argument("--bearing", type=Path, help="optional JSON with contact, reactions and resistance")
    args = parser.parse_args()
    if args.ifc is not None and not (args.member and args.member.strip()):
        parser.error("--ifc requires --member")
    if args.input is not None and (args.member is not None or args.loads is not None):
        parser.error("--member and --loads are only used with --ifc")

    def read_json(path):
        return json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=reject_duplicate_keys)

    try:
        if args.ifc is not None:
            from lintel_ifc import read_ifc
            loads = fields(read_json(args.loads), (), ("elastic_modulus_mpa", "load_cases")) if args.loads else {}
            try:
                geometry, evidence = read_ifc(args.ifc, args.member)
            except (OSError, ValueError, RuntimeError) as exc:
                print(json.dumps({"schema": "ocd.light_frame_ru.lintel_screening.v1",
                                  "status": "BLOCKED_MODEL_GEOMETRY", "reason": str(exc),
                                  "normative_result": "NOT_EVALUATED",
                                  "construction_ready": False, "cases": []}, indent=2))
                return 2
            report = evaluate({**geometry, **loads})
            report["geometry_evidence"] = evidence
        else:
            report = evaluate(read_json(args.input))
        if args.bearing is not None:
            from lintel_bearing import check_bearing
            report["bearing_check"] = check_bearing(report, read_json(args.bearing))
    except (ValueError, OSError) as exc:
        print(f"Invalid lintel input: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2, allow_nan=False))
    bearing_status = report.get("bearing_check", {}).get("status")
    if bearing_status and bearing_status.startswith("BLOCKED"):
        return 2
    return 0 if report["status"] == "SCREENING_ONLY" else 2


if __name__ == "__main__":
    raise SystemExit(main())
