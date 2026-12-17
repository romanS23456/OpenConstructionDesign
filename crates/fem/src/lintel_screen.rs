// SPDX-License-Identifier: AGPL-3.0-only
// SPDX-FileCopyrightText: 2026 OpenConstructionDesign Contributors
//! A small SI-unit lintel screening adapter for the existing frame solver.
//! No structural approval, material selection, load inference or code combinations.

use crate::{
    solve, Axes, FemError, Frame, Load, LoadCase, Material, Member, Options, Restraint, Section,
    Support,
};

#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Lintel {
    pub clear_opening_m: f64,
    pub left_bearing_m: f64,
    pub right_bearing_m: f64,
    pub width_m: f64,
    pub depth_m: f64,
    pub e_pa: f64,
}

#[derive(Clone, Copy, Debug, PartialEq)]
pub struct PointAction {
    /// Position from the left support axis, in metres.
    pub x_m: f64,
    pub downward_n: f64,
}

#[derive(Clone, Copy, Debug, PartialEq)]
pub struct ScreeningCase<'a> {
    /// Explicit load over the full support-axis span; no automatic self-weight.
    pub uniform_n_per_m: f64,
    pub points: &'a [PointAction],
}

#[derive(Clone, Debug, PartialEq)]
pub struct ScreeningReport {
    pub span_m: f64,
    pub left_reaction_n: f64,
    pub right_reaction_n: f64,
    pub max_bending_moment_nm: f64,
    /// Maximum of the sampled nodes only, not the continuous maximum.
    pub sampled_max_down_m: f64,
    pub samples: Vec<(f64, f64)>,
    pub equilibrium_relative: f64,
    pub construction_ready: bool,
}

fn interval(x: f64, lo: f64, hi: f64) -> bool {
    x.is_finite() && (lo..=hi).contains(&x)
}

fn invalid(message: &str) -> FemError {
    FemError::Input(message.into())
}

/// Solve a rectangular beam with a pin and a roller. Bending only; shear
/// deflection and creep are outside this adapter. Points become actual nodes.
/// A missing case is not silently interpreted as zero load.
pub fn screen(
    lintel: Lintel,
    case: Option<&ScreeningCase<'_>>,
    sample_count: usize,
) -> Result<ScreeningReport, FemError> {
    let c = case.ok_or_else(|| invalid("missing lintel load case"))?;
    if ![
        lintel.clear_opening_m,
        lintel.left_bearing_m,
        lintel.right_bearing_m,
        lintel.width_m,
        lintel.depth_m,
    ]
    .into_iter()
    .all(|v| interval(v, 0.000001, 20.0))
        || !interval(lintel.e_pa, 1000.0, 100e9)
        || !(3..=1025).contains(&sample_count)
    {
        return Err(invalid("invalid lintel dimensions, elastic modulus or sample count"));
    }
    let span = lintel.clear_opening_m + (lintel.left_bearing_m + lintel.right_bearing_m) / 2.0;
    let input_tol_m = 1e-10 * span.max(1.0);
    if !interval(c.uniform_n_per_m, 0.0, 10e6)
        || c.points.len() > 100
        || c.points.iter().any(|p| {
            !(p.x_m > input_tol_m && p.x_m < span - input_tol_m)
                || !interval(p.downward_n, 0.0, 10e6)
        })
    {
        return Err(invalid("invalid downward load or point outside the support axes"));
    }
    let mut x = (0..sample_count)
        .map(|j| if j + 1 == sample_count { span } else { j as f64 * span / (sample_count - 1) as f64 })
        .chain(c.points.iter().map(|p| p.x_m))
        .collect::<Vec<_>>();
    x.sort_by(f64::total_cmp);
    x.dedup_by(|a, b| (*a - *b).abs() <= input_tol_m);
    let last = x.len() - 1;
    let w = lintel.width_m;
    let h = lintel.depth_m;
    let iy = w * h.powi(3) / 12.0;
    let iz = h * w.powi(3) / 12.0;
    use Restraint::{Fixed as F, Free as O};
    let mut frame = Frame {
        nodes: x.iter().map(|&x| [x, 0., 0.]).collect(),
        members: (0..last).map(|j| Member::new(j, j + 1, 0, 0)).collect(),
        // Out-of-plane and torsional DOFs are unloaded. Shear deformation is disabled.
        materials: vec![Material { e: lintel.e_pa, g: lintel.e_pa / 20.0, density: 0.0 }],
        sections: vec![Section::new(w * h, iy, iz, iy.min(iz))],
        supports: vec![Support::new(0, [F, F, F, F, O, O]), Support::new(last, [O, F, F, O, O, O])],
        ..Frame::default()
    };
    let mut loads = Vec::new();
    if c.uniform_n_per_m > 0.0 {
        loads.extend((0..last).map(|j| Load::udl(j, [0., 0., -c.uniform_n_per_m], Axes::Global)));
    }
    for p in c.points {
        let node = x.iter().position(|&x| (x - p.x_m).abs() <= input_tol_m)
            .ok_or_else(|| invalid("could not locate point load on mesh"))?;
        loads.push(Load::Node { node, f: [0., 0., -p.downward_n, 0., 0., 0.] });
    }
    frame.cases.push(LoadCase { name: "lintel screening".into(), loads });
    let outcome = solve(&frame, &Options { stations: 5, ..Options::default() })?;
    let result = &outcome.cases[0];
    if !interval(result.equilibrium.relative, 0.0, 1e-7) {
        return Err(invalid("lintel equilibrium check failed"));
    }
    let reaction = |j| {
        result.reactions.iter().find(|r| r.0 == j).map(|r| r.1[2])
            .filter(|f| f.is_finite())
            .ok_or_else(|| invalid("missing lintel support reaction"))
    };
    let samples = x.into_iter().zip(result.disp.iter().map(|p| -p[2])).collect::<Vec<_>>();
    if samples.iter().any(|(_, d)| !d.is_finite()) || !result.summary.max_moment.is_finite() {
        return Err(invalid("non-finite lintel screening result"));
    }
    Ok(ScreeningReport {
        span_m: span,
        left_reaction_n: reaction(0)?,
        right_reaction_n: reaction(last)?,
        max_bending_moment_nm: result.summary.max_moment,
        sampled_max_down_m: samples.iter().map(|(_, d)| *d).fold(0.0, f64::max),
        samples,
        equilibrium_relative: result.equilibrium.relative,
        construction_ready: false,
    })
}
