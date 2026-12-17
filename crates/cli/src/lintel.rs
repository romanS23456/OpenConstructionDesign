// SPDX-License-Identifier: AGPL-3.0-only
// SPDX-FileCopyrightText: 2026 OpenConstructionDesign Contributors
//! Read-only lintel screening on a native .ddc panel made from rectangular extrusions.

use std::path::{Path, PathBuf};

use ddc_fem::lintel_screen::{self, Lintel, PointAction, ScreeningCase};
use ddc_geom::gsolid::Form;
use ddc_model::{Model, SolidSpec};
use serde::Deserialize;
use serde_json::{json, Value};

const SCHEMA: &str = "ddc-lintel-screen/1";
// CAD contact tolerance, not a construction or engineering allowance.
const EPS: f64 = 0.00005;
const SAMPLE_COUNT: usize = 39;

#[derive(Debug)]
pub struct Args {
    pub panel: PathBuf,
    pub case: PathBuf,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Case {
    lintel: String,
    left_support: String,
    right_support: String,
    e_pa: f64,
    uniform_n_per_m: f64,
    points: Vec<Point>,
    model_revision: Option<String>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Point {
    x_m: f64,
    downward_n: f64,
}

type Failure = (&'static str, String);
type Result<T> = std::result::Result<T, Failure>;

#[derive(Clone, Copy)]
struct Box3 {
    lo: [f64; 3],
    hi: [f64; 3],
}

impl Box3 {
    fn overlap(self, b: Self, i: usize) -> f64 {
        self.hi[i].min(b.hi[i]) - self.lo[i].max(b.lo[i])
    }
    fn len(self, i: usize) -> f64 {
        self.hi[i] - self.lo[i]
    }
}

fn cuboid(model: &Model, id: i64, spec: &SolidSpec) -> Result<Box3> {
    let bad = || {
        (
            "unsupported_geometry",
            format!("solid {id} is not an uncut axis-aligned rectangular extrusion"),
        )
    };
    let Form::Extrusion { profile, .. } = &spec.form else {
        return Err(bad());
    };
    if spec.void
        || !profile.holes.is_empty()
        || profile.outer.pts.len() != 4
        || profile.outer.bulges.iter().any(|b| *b != 0.0)
    {
        return Err(bad());
    }
    // Corner test, not just bounding box dimensions: angled and notched members are unsupported.
    let mesh = model.solid_mesh(id).map_err(|_| bad())?;
    if mesh.positions.len() != 8 || mesh.triangles.len() != 12 {
        return Err(bad());
    }
    let mut bounds = Box3 {
        lo: [f64::INFINITY; 3],
        hi: [f64::NEG_INFINITY; 3],
    };
    for p in &mesh.positions {
        for (i, v) in [p.x, p.y, p.z].into_iter().enumerate() {
            if !v.is_finite() {
                return Err(bad());
            }
            bounds.lo[i] = bounds.lo[i].min(v);
            bounds.hi[i] = bounds.hi[i].max(v);
        }
    }
    if (0..3).any(|i| bounds.len(i) <= 2.0 * EPS) {
        return Err(bad());
    }
    let mut corners = 0u8;
    for p in mesh.positions {
        let mut bit = 0;
        for (i, v) in [p.x, p.y, p.z].into_iter().enumerate() {
            if (v - bounds.hi[i]).abs() <= EPS {
                bit |= 1 << i;
            } else if (v - bounds.lo[i]).abs() > EPS {
                return Err(bad());
            }
        }
        corners |= 1 << bit;
    }
    if corners != u8::MAX {
        return Err(bad());
    }
    Ok(bounds)
}

struct Part<'a> {
    id: i64,
    name: &'a str,
    bounds: Box3,
}

fn select<'a>(parts: &'a [Part<'a>], name: &str) -> Result<&'a Part<'a>> {
    let mut exact = parts.iter().filter(|p| p.name == name);
    let Some(part) = exact.next() else {
        return Err(("missing_member", format!("no solid named {name:?}")));
    };
    if exact.next().is_some() {
        return Err((
            "ambiguous_member",
            format!("multiple solids named {name:?}"),
        ));
    }
    Ok(part)
}

fn bearing(header: Box3, l: Box3, r: Box3, axis: usize) -> Option<(f64, f64, f64)> {
    let cross = 1 - axis;
    let left = header.overlap(l, axis);
    let right = header.overlap(r, axis);
    if [l, r].into_iter().any(|s| {
        (s.hi[2] - header.lo[2]).abs() > EPS || s.overlap(header, cross) < header.len(cross) - EPS
    }) || left <= EPS
        || right <= EPS
        || l.lo[axis] > header.lo[axis] + EPS
        || r.hi[axis] < header.hi[axis] - EPS
    {
        return None;
    }
    let clear = r.lo[axis].max(header.lo[axis]) - l.hi[axis].min(header.hi[axis]);
    (clear > EPS).then_some((clear, left, right))
}

fn evaluate(path: &Path, case: &Case) -> Result<Value> {
    if crate::load::ext_of(path) != "ddc" {
        return Err(("unsupported_input", "use a native .ddc panel".into()));
    }
    // Existing loader opens a private copy and never changes the source model.
    let loaded = crate::load::load(path).map_err(|e| ("model_read_failed", e))?;
    let m = &loaded.model;
    let counts = ddc_model::category_counts(m);
    if counts.iter().any(|(name, n)| {
        *n != 0 && !matches!(*name, "level" | "wall_type" | "solid" | "grid" | "sheet")
    }) {
        return Err((
            "unsupported_geometry",
            "use an isolated solids-only panel".into(),
        ));
    }
    // Fingerprint the actual private copy being screened, not the input filename
    // or the published release. This is a stale-result guard, not provenance or approval.
    let model_revision = format!(
        "ddc-content/1:{:016x}",
        m.content_hash()
            .map_err(|e| ("model_read_failed", e.to_string()))?
    );
    let case_binding = match case.model_revision.as_deref() {
        Some(revision) if revision != model_revision => {
            return Err((
                "stale_model_revision",
                format!("load case belongs to {revision:?}, current model is {model_revision}"),
            ));
        }
        Some(_) => "snapshot_matched_trial",
        None => "unbound_trial",
    };
    let expected = counts
        .iter()
        .find(|(k, _)| *k == "solid")
        .map_or(0, |(_, n)| *n);
    let solids = m
        .solids(None)
        .map_err(|e| ("model_read_failed", e.to_string()))?;
    if expected != solids.len() as i64 {
        return Err((
            "model_read_failed",
            "one or more solids could not be read".into(),
        ));
    }
    let parts: Vec<_> = solids
        .iter()
        .map(|(id, s)| {
            Ok(Part {
                id: *id,
                name: &s.name,
                bounds: cuboid(m, *id, s)?,
            })
        })
        .collect::<Result<_>>()?;
    let h = select(&parts, &case.lintel)?;
    let l = select(&parts, &case.left_support)?;
    let r = select(&parts, &case.right_support)?;
    if h.id == l.id || h.id == r.id || l.id == r.id {
        return Err((
            "unsupported_bearing",
            "lintel and two supports must be distinct".into(),
        ));
    }
    let hbox = h.bounds;
    for other in parts.iter().filter(|p| p.id != h.id) {
        if (0..3).all(|i| hbox.overlap(other.bounds, i) > EPS) {
            return Err((
                "geometry_intersection",
                format!("lintel intersects solid {} ({:?})", other.id, other.name),
            ));
        }
    }
    let (axis, (clear, left, right)) = match (
        bearing(hbox, l.bounds, r.bounds, 0),
        bearing(hbox, l.bounds, r.bounds, 1),
    ) {
        (Some(g), None) => (0, g),
        (None, Some(g)) => (1, g),
        _ => {
            return Err((
                "unsupported_bearing",
                "need two touching full-width end seats in positive X or Y order".into(),
            ))
        }
    };
    for p in parts
        .iter()
        .filter(|p| p.id != h.id && p.id != l.id && p.id != r.id)
    {
        let b = p.bounds;
        if (b.hi[2] - hbox.lo[2]).abs() <= EPS && (0..2).all(|i| hbox.overlap(b, i) > EPS) {
            return Err((
                "unsupported_bearing",
                format!("unselected contact below lintel: solid {}", p.id),
            ));
        }
    }
    let geometry = Lintel {
        clear_opening_m: clear,
        left_bearing_m: left,
        right_bearing_m: right,
        width_m: hbox.len(1 - axis),
        depth_m: hbox.len(2),
        e_pa: case.e_pa,
    };
    let points: Vec<_> = case
        .points
        .iter()
        .map(|p| PointAction {
            x_m: p.x_m,
            downward_n: p.downward_n,
        })
        .collect();
    let load = ScreeningCase {
        uniform_n_per_m: case.uniform_n_per_m,
        points: &points,
    };
    let report = lintel_screen::screen(geometry, Some(&load), SAMPLE_COUNT)
        .map_err(|e| ("screening_failed", e.to_string()))?;
    Ok(json!({
        "schema": SCHEMA, "status": "preliminary", "construction_ready": false,
        "model_revision": model_revision, "case_binding": case_binding,
        "geometry_source": "native_ddc_solids",
        "members": {"lintel": {"id":h.id,"name":h.name}, "left_support": {"id":l.id,"name":l.name}, "right_support": {"id":r.id,"name":r.name}},
        "geometry": {"axis":if axis == 0 {"X"} else {"Y"}, "clear_opening_m":clear,
            "left_bearing_m":left,"right_bearing_m":right,
            "width_m":geometry.width_m,"depth_m":geometry.depth_m},
        "load_source": "explicit_user_case",
        "loads": {"e_pa": case.e_pa, "uniform_n_per_m":case.uniform_n_per_m,
            "points":points.iter().map(|p|json!({"x_m":p.x_m,"downward_n":p.downward_n})).collect::<Vec<_>>()},
        "model_warnings": loaded.warnings,
        "screening": {"span_m":report.span_m,"left_reaction_n":report.left_reaction_n,
            "right_reaction_n":report.right_reaction_n,"max_bending_moment_nm":report.max_bending_moment_nm,
            "sampled_max_down_m":report.sampled_max_down_m,"sample_count":report.samples.len(),"equilibrium_relative":report.equilibrium_relative},
        "limitations": ["isolated axis-aligned solid panel only","no automatic loads, code checks or strength verification","no construction release"]
    }))
}

pub fn run(args: &Args) -> (String, i32) {
    let result = crate::read_json_text(&args.case)
        .map_err(|e| ("case_read_failed", e.to_string()))
        .and_then(|s| serde_json::from_str::<Case>(&s).map_err(|e| ("invalid_case", e.to_string())))
        .and_then(|case| evaluate(&args.panel, &case));
    match result {
        Ok(v) => (v.to_string(), crate::EXIT_OK),
        Err((code, detail)) => (
            json!({
                "schema": SCHEMA, "status": "blocked", "construction_ready": false,
                "error": code, "detail": detail
            })
            .to_string(),
            crate::EXIT_FAILED,
        ),
    }
}
