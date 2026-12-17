// SPDX-License-Identifier: AGPL-3.0-only
// SPDX-FileCopyrightText: 2026 OpenConstructionDesign Contributors
//! Geometry-only replay of one timber pilot; millimetres, no engineering rules.

pub const MIN_X: i32 = 150;
pub const MAX_X: i32 = 3150;

#[derive(Clone, Debug)]
pub struct Board {
    pub role: &'static str,
    pub group: &'static str,
    pub slot: usize,
    pub index: usize,
    pub at: [i32; 3],
    pub size: [i32; 3],
    pub along_x: bool,
}

impl Board {
    pub fn volume_mm3(&self) -> i64 {
        self.size.iter().map(|&v| i64::from(v)).product()
    }

    pub fn native_name(&self) -> String {
        format!(
            "OCD_DEMO_{:04}_{} {}x{}",
            self.index, self.role, self.size[0], self.size[1]
        )
    }
}

pub fn panel(x: i32) -> Option<Vec<Board>> {
    if !(MIN_X..=MAX_X).contains(&x) {
        return None;
    }
    const T: i32 = 50;
    const D: i32 = 150;
    const TOP: i32 = 2900;
    const W: i32 = 900;
    const SILL_UNDER: i32 = 850;
    const HEAD: i32 = 2100;
    const HEADER_H: i32 = 150;
    fn between(lo: i32, hi: i32) -> impl Iterator<Item = i32> {
        let span = hi - lo;
        let n = (span + 599) / 600;
        (1..n).map(move |i| lo + span * i / n)
    }
    let mut boards = Vec::new();
    let mut add = |group, role, slot, at, size, along_x| {
        let index = boards.len() + 1;
        boards.push(Board {
            role,
            group,
            slot,
            index,
            at,
            size,
            along_x,
        });
    };
    add(
        "bottom_plate",
        "bottom_plate",
        0,
        [0, 0, 0],
        [4200, D, T],
        true,
    );
    for p in 0..2 {
        add(
            "top_plate",
            "top_plate",
            p,
            [0, 0, TOP + p as i32 * T],
            [4200, D, T],
            true,
        );
    }
    macro_rules! stud {
        ($group:literal, $role:literal, $slot:expr, $x:expr, $lo:expr, $hi:expr) => {
            add($group, $role, $slot, [$x, 0, $lo], [T, D, $hi - $lo], false)
        };
    }
    let l = x - 2 * T;
    let r = x + W + T;
    stud!("end_stud", "end_stud", 0, 0, T, TOP);
    for (i, p) in between(0, l).enumerate() {
        stud!("left_field", "stud", i, p, T, TOP);
    }
    stud!("king", "king", 0, l, T, TOP);
    stud!("king", "king", 1, r, T, TOP);
    stud!("jack", "jack", 0, x - T, T, HEAD);
    stud!("jack", "jack", 1, x + W, T, HEAD);
    add(
        "header",
        "header",
        0,
        [x - T, T, HEAD],
        [W + 2 * T, T, HEADER_H],
        true,
    );
    for (i, p) in std::iter::once(x - T)
        .chain(between(x - T, x + W))
        .chain([x + W])
        .enumerate()
    {
        stud!("upper_cripple", "upper_cripple", i, p, HEAD + HEADER_H, TOP);
    }
    add("sill", "sill", 0, [x, 0, SILL_UNDER], [W, D, T], true);
    for (i, p) in std::iter::once(x)
        .chain(between(x, x + W - T))
        .chain([x + W - T])
        .enumerate()
    {
        stud!("lower_cripple", "lower_cripple", i, p, T, SILL_UNDER);
    }
    for (i, p) in between(r, 4150).enumerate() {
        stud!("right_field", "stud", i, p, T, TOP);
    }
    stud!("end_stud", "end_stud", 1, 4150, T, TOP);
    Some(boards)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn moved_window_matches_published_native_pilot() {
        for (x, count, volume) in [(650, 21, 343_125_000), (1350, 22, 364_500_000)] {
            let b = panel(x).expect("one valid panel");
            assert_eq!(b.len(), count);
            assert_eq!(b.iter().map(Board::volume_mm3).sum::<i64>(), volume);
            assert_eq!(
                b.iter()
                    .filter(|b| b.role == "jack")
                    .map(|b| b.at[0])
                    .collect::<Vec<_>>(),
                [x - 50, x + 900]
            );
            assert_eq!(b.iter().find(|b| b.role == "sill").unwrap().at, [x, 0, 850]);
            let h = b.iter().find(|b| b.role == "header").unwrap();
            assert_eq!(h.at, [x - 50, 50, 2100]);
            assert_eq!(h.size, [1000, 50, 150]);
        }
    }

    #[test]
    fn pilot_width_limits() {
        for x in [i32::MIN, 149, 3151, i32::MAX] {
            assert!(panel(x).is_none());
        }
        for x in [MIN_X, MAX_X] {
            assert!(panel(x).is_some());
        }
    }
}
