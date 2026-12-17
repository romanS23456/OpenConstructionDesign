// SPDX-License-Identifier: AGPL-3.0-only
// SPDX-FileCopyrightText: 2026 OpenConstructionDesign Contributors
use crate::lintel_screen::{screen, Lintel, PointAction, ScreeningCase};

fn geometry() -> Lintel {
    Lintel {
        clear_opening_m: 0.900,
        left_bearing_m: 0.050,
        right_bearing_m: 0.050,
        width_m: 0.150,
        depth_m: 0.150,
        e_pa: 9.0e9,
    }
}

fn close(got: f64, expected: f64, absolute: f64) {
    assert!((got - expected).abs() <= absolute, "got {got}, expected {expected}");
}

#[test]
fn lintel_screen_matches_point_benchmark() {
    for (p, benchmark_mm) in [(10000.0, 0.42856120897413214), (25000.0, 1.0714030224353317)] {
        let case = ScreeningCase {
            uniform_n_per_m: 0.0,
            points: &[PointAction { x_m: 0.600, downward_n: p }],
        };
        let r = screen(geometry(), Some(&case), 39).unwrap();
        close(r.span_m, 0.95, 1e-12);
        close(r.left_reaction_n, p * 0.35 / 0.95, 1e-5);
        close(r.right_reaction_n, p * 0.60 / 0.95, 1e-5);
        close(r.max_bending_moment_nm, p * 0.60 * 0.35 / 0.95, 1e-5);
        close(r.sampled_max_down_m * 1000., benchmark_mm, 0.000002);
        assert!(r.equilibrium_relative < 1e-8);
        assert!(!r.construction_ready);
    }
}

#[test]
fn lintel_screen_matches_uniform_benchmark_and_rejects_missing() {
    assert!(screen(geometry(), None, 39).is_err());
    let case = ScreeningCase { uniform_n_per_m: 1000.0, points: &[] };
    let r = screen(geometry(), Some(&case), 39).unwrap();
    close(r.left_reaction_n, 475.0, 1e-6);
    close(r.right_reaction_n, 475.0, 1e-6);
    close(r.max_bending_moment_nm, 112.8125, 1e-6);
    let ei = 9.0e9 * 0.15f64.powi(4) / 12.;
    close(r.sampled_max_down_m, 5.*1000.*0.95f64.powi(4)/(384.*ei), 1e-10);
    let zero = ScreeningCase { uniform_n_per_m: 0.0, points: &[] };
    close(screen(geometry(), Some(&zero), 39).unwrap().sampled_max_down_m, 0.0, 1e-12);
    for x in [0., 1e-10, 0.95, -0.5, f64::NAN] {
        let case = ScreeningCase {
            uniform_n_per_m: 0.0,
            points: &[PointAction { x_m: x, downward_n: 25. }],
        };
        assert!(screen(geometry(), Some(&case), 39).is_err());
    }
}
