#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 OpenConstructionDesign Contributors
"""Exact arithmetic reference for a synthetic, simply supported beam with full-span UDL.

Not a design check, no code resistance, buckling, bearing, joint, load combination,
creep, shear deformation or self-weight calculation. For later solver regression only.
"""
from fractions import Fraction
import json


def simply_supported_udl(length_mm: int, width_mm: int, depth_mm: int,
                         e_mpa: int, line_load_n_per_m: int) -> dict:
    """Return elastic Euler-Bernoulli reference results in N, mm and N.mm.

    All inputs are positive integers and are synthetic benchmark values.
    """
    for n in (length_mm, width_mm, depth_mm, e_mpa, line_load_n_per_m):
        if type(n) is not int or n <= 0 or n > 10**9:
            raise ValueError("benchmark inputs must be positive bounded integers")
    q = Fraction(line_load_n_per_m, 1000)
    l = Fraction(length_mm)
    i = Fraction(width_mm*depth_mm**3, 12)
    r = q*l/2
    moment = q*l*l/8
    displacement = 5*q*l**4/(384*e_mpa*i)
    return {
        "status": "BENCHMARK_ONLY_NOT_FOR_CONSTRUCTION",
        "construction_ready": False,
        "reaction_left_N": r,
        "reaction_right_N": r,
        "total_load_N": q*l,
        "equilibrium_residual_N": 2*r-q*l,
        "max_shear_N": r,
        "max_bending_N_mm": moment,
        "max_deflection_mm": displacement,
        "second_moment_mm4": i,
    }


if __name__ == "__main__":
    # Invented verification case, not an actual or recommended building member.
    result = simply_supported_udl(4000, 50, 200, 10000, 1000)
    print(json.dumps({k: str(v) if isinstance(v, Fraction) else v for k,v in result.items()},
                     indent=2))
