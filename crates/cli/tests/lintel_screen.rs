// SPDX-License-Identifier: AGPL-3.0-only
// SPDX-FileCopyrightText: 2026 OpenConstructionDesign Contributors
use serde_json::{json, Value};
use std::process::Command;

fn run(collision: bool, gap: bool, duplicate: bool, wrong_support: bool) -> (i32, Value) {
    let tick = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let dir = std::env::temp_dir().join(format!(
        "ddc-lintel-{}-{tick}-{collision}-{gap}-{duplicate}-{wrong_support}",
        std::process::id()
    ));
    std::fs::create_dir_all(&dir).unwrap();
    let lua = dir.join("panel.lua");
    let ddc = dir.join("panel.ddc");
    let input = dir.join("case.json");
    let cli = env!("CARGO_BIN_EXE_ddc");
    let mut parts = String::new();
    let mut part = |name, w, x, z0, z1| {
        parts.push_str(&format!(
            "part(\"{name}\", extrude(profile.rect({w},0.15), vec3({x},0.075,{z0}), vec3({x},0.075,{z1})), {{material=\"Timber\", ifc=\"IfcMember\", predefined=\"MEMBER\"}})\n"
        ));
    };
    part("header", 1.0, 0.5, 2.0, 2.15);
    part("west", 0.05, 0.025, 0.0, if gap { 1.999 } else { 2.0 });
    part("east", 0.05, 0.975, 0.0, 2.0);
    part("outside", 0.05, 1.025, 0.0, 2.5);
    if collision {
        part("clash", 0.05, 0.5, 2.01, 2.10);
    }
    if duplicate {
        part("header", 1.0, 2.5, 2.0, 2.15);
    }
    std::fs::write(&lua, parts).unwrap();
    let result = Command::new(cli)
        .args(["run", "--new"])
        .arg(lua)
        .arg("--out")
        .arg(&ddc)
        .output()
        .unwrap();
    assert!(
        result.status.success(),
        "{}",
        String::from_utf8_lossy(&result.stdout)
    );
    std::fs::write(
        &input,
        json!({
            "lintel": "header 1000x150", "left_support": "west 50x150",
            "right_support": if wrong_support { "outside 50x150" } else { "east 50x150" },
            "e_pa": 9e9, "uniform_n_per_m": 0.0,
            "points": [{"x_m": 0.6, "downward_n": 10000.0}]
        })
        .to_string(),
    )
    .unwrap();
    let before = std::fs::read(&ddc).unwrap();
    let out = Command::new(cli)
        .arg("lintel-screen")
        .arg(&ddc)
        .arg(input)
        .output()
        .unwrap();
    assert_eq!(before, std::fs::read(ddc).unwrap());
    std::fs::remove_dir_all(dir).unwrap();
    let v = serde_json::from_slice(&out.stdout)
        .unwrap_or_else(|_| panic!("{}", String::from_utf8_lossy(&out.stdout)));
    (out.status.code().unwrap(), v)
}

#[test]
fn actual_ddc_provides_geometry_and_solver_reactions() {
    let (code, v) = run(false, false, false, false);
    assert_eq!(code, 0, "{v}");
    assert_eq!(v["construction_ready"], false);
    for (got, expected) in [
        (&v["geometry"]["clear_opening_m"], 0.9),
        (&v["geometry"]["left_bearing_m"], 0.05),
        (&v["geometry"]["right_bearing_m"], 0.05),
        (&v["geometry"]["width_m"], 0.15),
        (&v["geometry"]["depth_m"], 0.15),
        (&v["screening"]["span_m"], 0.95),
        (&v["screening"]["right_reaction_n"], 10000.0 * 0.6 / 0.95),
    ] {
        assert!(
            (got.as_f64().unwrap() - expected).abs() < 1e-5,
            "{got} != {expected}"
        );
    }
}

#[test]
fn cannot_screen_a_gapped_misidentified_ambiguous_or_intersecting_lintel() {
    for (flags, reason) in [
        ((true, false, false, false), "geometry_intersection"),
        ((false, true, false, false), "unsupported_bearing"),
        ((false, false, true, false), "ambiguous_member"),
        ((false, false, false, true), "unsupported_bearing"),
    ] {
        let (code, v) = run(flags.0, flags.1, flags.2, flags.3);
        assert_eq!(code, 2);
        assert_eq!(v["error"], reason, "{v}");
        assert_eq!(v["construction_ready"], false);
        assert!(v.get("screening").is_none());
    }
}
