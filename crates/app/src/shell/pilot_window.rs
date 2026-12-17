// SPDX-License-Identifier: AGPL-3.0-only
// SPDX-FileCopyrightText: 2026 OpenConstructionDesign Contributors
//! Native editor for the single, isolated OCD_DEMO timber panel.

use crate::editor::{Editor, OpFn};
use ddc_gen::light_frame_preview::{self as pilot, Board};
use ddc_geom::gsolid::{Form, Frame, Section};
use ddc_geom::{v2, v3};
use ddc_model::{Error, Model, SolidIfc, SolidSpec};
use std::collections::BTreeMap;
use std::sync::Arc;

type Key = (&'static str, usize);

fn invalid(text: &str) -> Error {
    Error::Invalid(text.into())
}

fn key(b: &Board) -> Key {
    (b.group, b.slot)
}

fn near(a: f64, b: f64) -> bool {
    (a - b).abs() <= 1e-8
}

fn solid(b: &Board, level: i64) -> SolidSpec {
    let [x, y, z] = b.at.map(|n| f64::from(n) / 1000.0);
    let [w, d, h] = b.size.map(|n| f64::from(n) / 1000.0);
    let frame = Frame {
        o: v3(x + w / 2.0, y + d / 2.0, z),
        ..Frame::default()
    };
    let w = w / 2.0;
    let d = d / 2.0;
    SolidSpec {
        level,
        name: b.native_name(),
        void: false,
        material: "Timber".into(),
        frame,
        form: Form::Extrusion {
            start: 0.0,
            end: h,
            profile: Section::polygon(vec![v2(-w, -d), v2(w, -d), v2(w, d), v2(-w, d)]),
        },
        ifc: Some(SolidIfc {
            class: "IfcMember".into(),
            predefined: "MEMBER".into(),
        }),
    }
}

fn matches(a: &SolidSpec, b: &SolidSpec) -> bool {
    if a.level != b.level
        || a.name != b.name
        || a.void != b.void
        || a.ifc != b.ifc
        || a.material != b.material
        || a.frame.x != b.frame.x
        || a.frame.y != b.frame.y
        || a.frame.z != b.frame.z
        || (a.frame.o - b.frame.o).len() > 1e-8
    {
        return false;
    }
    let Form::Extrusion {
        start,
        end,
        profile,
    } = &a.form
    else {
        return false;
    };
    let Form::Extrusion {
        start: s,
        end: e,
        profile: p,
    } = &b.form
    else {
        return false;
    };
    near(*start, *s)
        && near(*end, *e)
        && profile.holes.is_empty()
        && profile.outer.pts.len() == 4
        && profile.outer.bulges.iter().all(|&x| x == 0.0)
        && p.outer
            .pts
            .iter()
            .zip(&profile.outer.pts)
            .all(|(&x, &y)| (x - y).len() <= 1e-8)
}

struct Current {
    x: i32,
    level: i64,
    boards: Vec<Board>,
    parts: BTreeMap<Key, (i64, SolidSpec)>,
}

/// Own only the intact marks and shapes from the pilot; never assume a name prefix is ownership.
fn read(model: &Model) -> Result<Current, Error> {
    let not_pilot = || invalid("Only an unchanged, isolated OCD_DEMO timber panel is supported");
    let counts = ddc_model::category_counts(model);
    let solids = counts
        .iter()
        .find(|(cat, _)| *cat == "solid")
        .map_or(0, |(_, n)| *n);
    if !(1..=32).contains(&solids)
        || counts.iter().any(|(cat, n)| {
            *n != 0 && !matches!(*cat, "level" | "wall_type" | "solid" | "grid" | "sheet")
        })
    {
        return Err(not_pilot());
    }
    let list = model.solids(None)?;
    let (_, sill) = list
        .iter()
        .find(|(_, s)| s.name.contains("_sill 900x150"))
        .ok_or_else(not_pilot)?;
    let level = sill.level;
    let pos = (sill.frame.o.x - 0.45) * 1000.0;
    let x = pos.round() as i32;
    if !near(pos, f64::from(x)) {
        return Err(not_pilot());
    }
    let boards = pilot::panel(x).ok_or_else(not_pilot)?;
    if list.len() != boards.len() {
        return Err(not_pilot());
    }
    let names = list
        .iter()
        .map(|(id, s)| (s.name.as_str(), (*id, s)))
        .collect::<BTreeMap<_, _>>();
    if names.len() != boards.len() {
        return Err(not_pilot());
    }
    let mut parts = BTreeMap::new();
    for b in &boards {
        let expected = solid(b, level);
        let &(id, current) = names.get(expected.name.as_str()).ok_or_else(not_pilot)?;
        if !matches(current, &expected) || model.recipe_of("solid", id)?.is_some() {
            return Err(not_pilot());
        }
        parts.insert(key(b), (id, current.clone()));
    }
    Ok(Current {
        x,
        level,
        boards,
        parts,
    })
}

#[derive(Clone, Copy, PartialEq, Eq)]
struct Stamp {
    document: u64,
    changes: u64,
    content: u64,
}

fn stamp(ed: &Editor) -> Result<Stamp, Error> {
    Ok(Stamp {
        document: ed.project_id(),
        changes: ed.model.change_head(),
        content: ed.model.content_hash()?,
    })
}

/// The preview is read-only. Validate again at Apply; the operation can be safely
/// replayed by redo after undo, so the closure binds to content, not the change counter.
fn apply(ed: &mut Editor, base: Stamp, to: i32) -> Result<(), Error> {
    if stamp(ed)? != base {
        return Err(invalid(
            "The model changed after preview; review a fresh preview",
        ));
    }
    let target = pilot::panel(to).ok_or_else(|| invalid("Opening outside the pilot panel"))?;
    if read(&ed.model)?.x == to {
        return Ok(());
    }
    ed.run_op(OpFn(Arc::new(move |model| {
        if model.content_hash()? != base.content {
            return Err(invalid(
                "The pilot panel is no longer in its original state",
            ));
        }
        let current = read(model)?;
        let mut old = current.parts;
        let mut update = Vec::new();
        let mut add = Vec::new();
        for b in &target {
            let next = solid(b, current.level);
            if let Some((id, previous)) = old.remove(&key(b)) {
                if !matches(&previous, &next) {
                    update.push((id, next));
                }
            } else {
                add.push(next);
            }
        }
        // A member to be removed must be unbound. Add first, so SQLite cannot
        // recycle a deleted row id and accidentally keep a reference alive.
        for (id, _) in old.values() {
            let linked: bool = model.sql().query_row(
                "SELECT EXISTS(SELECT 1 FROM solid_comp WHERE solid=?1)
                     OR EXISTS(SELECT 1 FROM solid_host WHERE solid=?1 OR (kind='solid' AND ref=?1))",
                [id], |r| r.get(0),
            )?;
            let mut attached = linked || model.ext_guid("solid", *id)?.is_some()
                || !model.props("solid", *id)?.is_empty()
                || !model.boolean_dependents(*id)?.is_empty()
                || model.group_of("solid", *id)?.is_some();
            for p in model.params()? {
                attached |= model.param_value(p.id, "solid", *id)?.is_some();
            }
            if attached {
                return Err(invalid(
                    "A framing member to be removed has its own metadata",
                ));
            }
        }
        model.atomic("pilot_window_move", |m| {
            for spec in add {
                m.add_solid(&spec)?;
            }
            for (id, spec) in update {
                m.update_solid(id, &spec)?;
            }
            for (_, (id, _)) in old {
                m.delete_solid(id)?;
            }
            read(m)?;
            if !m.check_integrity()?.is_empty() {
                return Err(invalid(
                    "The edited pilot panel failed model integrity checks",
                ));
            }
            Ok(())
        })
    })))
}

const PREVIEW: &str = "PREVIEW_NOT_FOR_CONSTRUCTION";

pub(super) fn title(lang: ddc_ui::Lang) -> &'static str {
    if lang == ddc_ui::Lang::Ru {
        "Пробная панель: сдвиг окна"
    } else {
        "Timber pilot: move window"
    }
}

#[derive(Default)]
pub(super) struct Dialog {
    pub open: bool,
    position: String,
    proposed: Option<(Stamp, i32, Vec<Board>)>,
    message: Option<String>,
}

impl Dialog {
    pub(super) fn start(&mut self, model: &Model) {
        *self = Self {
            open: true,
            ..Self::default()
        };
        match read(model) {
            Ok(p) => self.position = p.x.to_string(),
            Err(e) => self.message = Some(e.to_string()),
        }
    }

    pub(super) fn draw(&mut self, ed: &mut Editor, ctx: &egui::Context, lang: ddc_ui::Lang) {
        if !self.open {
            return;
        }
        let ru = lang == ddc_ui::Lang::Ru;
        let tr = |a, b| if ru { b } else { a };
        let mut open = true;
        let mut close = false;
        let panel = read(&ed.model);
        egui::Window::new(title(lang))
            .id(egui::Id::new("ddc.pilot_window"))
            .open(&mut open)
            .collapsible(false)
            .default_width(430.0)
            .show(ctx, |ui| {
                ui.label(PREVIEW);
                ui.label(tr(
                    "Not for cutting or construction. Opening W01: 900 x 1200 mm.",
                    "Не для распила и стройки. Проём W01: 900 × 1200 мм.",
                ));
                if let Err(e) = &panel {
                    ui.label(e.to_string());
                    close = ui.button(tr("Close", "Закрыть")).clicked();
                    return;
                }
                let current = panel.as_ref().unwrap();
                ui.label(if ru {
                    format!("Сейчас: {} мм", current.x)
                } else {
                    format!("Current: {} mm", current.x)
                });
                ui.horizontal(|ui| {
                    let label = ui.label(tr("Left edge of opening, mm", "Левый край проёма, мм"));
                    let text = ui
                        .add(
                            egui::TextEdit::singleline(&mut self.position)
                                .id_salt("ddc.pilot_window.x_mm")
                                .desired_width(85.0),
                        )
                        .labelled_by(label.id);
                    if text.changed() {
                        self.message = None;
                        self.proposed = None;
                    }
                    if ui.button(tr("Preview", "Предпросмотр")).clicked() {
                        let position = self.position.trim().parse::<i32>().ok();
                        self.proposed = match position.and_then(|x| pilot::panel(x).map(|p| (x, p)))
                        {
                            Some((x, p)) if x != current.x => match stamp(ed) {
                                Ok(s) => Some((s, x, p)),
                                Err(e) => {
                                    self.message = Some(e.to_string());
                                    None
                                }
                            },
                            Some(_) => {
                                self.message = Some(
                                    tr(
                                        "The opening is already there.",
                                        "Проём уже на этой отметке.",
                                    )
                                    .into(),
                                );
                                None
                            }
                            None => {
                                self.message = Some(
                                    tr(
                                        "Enter a whole number from 150 to 3150 mm.",
                                        "Введите целое число от 150 до 3150 мм.",
                                    )
                                    .into(),
                                );
                                None
                            }
                        };
                    }
                });
                ui.strong(if self.proposed.is_some() {
                    tr(
                        "Proposed cut list (not applied)",
                        "Предлагаемая ведомость (изменения не внесены)",
                    )
                } else {
                    tr(
                        "Current preview cut list",
                        "Текущая предварительная ведомость",
                    )
                });
                let shown = self
                    .proposed
                    .as_ref()
                    .map(|(_, _, b)| b)
                    .unwrap_or(&current.boards);
                let vol = shown.iter().map(Board::volume_mm3).sum::<i64>() as f64 / 1e9;
                ui.label(if ru {
                    format!("{} деталей, {vol:.6} м³", shown.len())
                } else {
                    format!("{} parts, {vol:.6} m³", shown.len())
                });
                egui::ScrollArea::vertical()
                    .max_height(225.0)
                    .show(ui, |ui| {
                        for b in shown {
                            let s = cut(b);
                            ui.monospace(format!(
                                "{:02}  {:<15}  {} x {}  L={}",
                                b.index, b.role, s.0, s.1, s.2
                            ));
                        }
                    });
                let mut do_apply = false;
                ui.horizontal(|ui| {
                    do_apply = ui
                        .add_enabled(
                            self.proposed.is_some(),
                            egui::Button::new(tr("Apply", "Применить")),
                        )
                        .clicked();
                    if ui
                        .button(tr("Copy cut list CSV", "Скопировать ведомость CSV"))
                        .clicked()
                    {
                        ctx.copy_text(csv(shown));
                    }
                    close = ui.button(tr("Cancel", "Отмена")).clicked();
                });
                if do_apply {
                    if let Some((base, x, _)) = self.proposed.take() {
                        self.message = Some(match apply(ed, base, x) {
                            Ok(()) => tr(
                                "Opening moved. Previous calculation must be rerun.",
                                "Проём сдвинут. Прежний расчёт нужно запустить заново.",
                            )
                            .into(),
                            Err(e) => e.to_string(),
                        });
                    }
                }
                if let Some(message) = &self.message {
                    ui.label(message);
                }
            });
        self.open = open && !close;
        if !self.open {
            self.proposed = None;
        }
    }
}

fn cut(b: &Board) -> (i32, i32, i32) {
    let [x, y, z] = b.size;
    if b.along_x {
        (y.min(z), y.max(z), x)
    } else {
        (x.min(y), x.max(y), z)
    }
}

fn csv(parts: &[Board]) -> String {
    use std::fmt::Write as _;
    let mut result = String::from("status,mark,role,section_mm,length_mm\n");
    for b in parts {
        let (w, d, l) = cut(b);
        let _ = writeln!(
            result,
            "{PREVIEW},{},{},{w}x{d},{l}",
            b.native_name(),
            b.role
        );
    }
    result
}

#[cfg(test)]
mod tests {
    use super::*;
    fn seeded() -> Editor {
        let mut ed = Editor::new_in_memory().unwrap();
        let level = ed.level;
        ed.model
            .atomic("pilot_fixture", |m| {
                for b in pilot::panel(650).unwrap() {
                    m.add_solid(&solid(&b, level))?;
                }
                Ok(())
            })
            .unwrap();
        ed.reload().unwrap();
        ed
    }

    #[test]
    fn native_edit_is_one_undo_and_conserves_identity() {
        let mut ed = seeded();
        let start = stamp(&ed).unwrap();
        let undo = ed.undo_depth();
        let old = read(&ed.model).unwrap();
        apply(&mut ed, start, 1350).unwrap();
        let after = read(&ed.model).unwrap();
        assert_eq!((after.x, after.boards.len()), (1350, 22));
        assert_eq!(ed.undo_depth(), undo + 1);
        assert_ne!(stamp(&ed).unwrap().content, start.content);
        for slot in 0..2 {
            let k = ("jack", slot);
            assert_eq!(
                after.parts[&k].0, old.parts[&k].0,
                "native support identity retained"
            );
            assert!(near(
                after.parts[&k].1.frame.o.x - old.parts[&k].1.frame.o.x,
                0.7
            ));
        }
        let preview = csv(&after.boards);
        assert_eq!(preview.lines().count(), 23);
        assert!(preview.lines().skip(1).all(|row| row.starts_with(PREVIEW)));
        ed.undo();
        assert_eq!(stamp(&ed).unwrap().content, start.content);
        assert_eq!(read(&ed.model).unwrap().boards.len(), 21);
        ed.redo();
        assert_eq!(ed.undo_depth(), undo + 1);
        assert_eq!(read(&ed.model).unwrap().x, 1350);
    }

    #[test]
    fn invalid_noop_and_stale_preview_make_no_edit() {
        let mut ed = seeded();
        let start = stamp(&ed).unwrap();
        let before = ed.undo_depth();
        assert!(apply(&mut ed, start, 149).is_err());
        assert!(apply(&mut ed, start, 650).is_ok());
        assert_eq!(ed.undo_depth(), before);
        assert_eq!(stamp(&ed).unwrap().content, start.content);
        apply(&mut ed, start, 1350).unwrap();
        let after = stamp(&ed).unwrap().content;
        assert!(apply(&mut ed, start, 1550).is_err());
        assert_eq!(stamp(&ed).unwrap().content, after);
        assert_eq!(ed.undo_depth(), before + 1);
    }

    #[test]
    fn another_document_with_equal_content_cannot_accept_a_preview() {
        let mut ed = seeded();
        let start = stamp(&ed).unwrap();
        let pathless_copy = Model::from_bytes(&ed.model.to_bytes().unwrap()).unwrap();
        ed.replace_model(pathless_copy).unwrap();
        assert_eq!(stamp(&ed).unwrap().content, start.content);
        let before = ed.undo_depth();
        assert!(apply(&mut ed, start, 1350).is_err());
        assert_eq!(ed.undo_depth(), before);
        assert_eq!(read(&ed.model).unwrap().x, 650);
    }

    #[test]
    fn incorrect_same_named_board_is_refused() {
        let mut ed = seeded();
        let (id, mut spec) = read(&ed.model).unwrap().parts.remove(&("jack", 0)).unwrap();
        spec.frame.o.x += 0.01;
        ed.model.update_solid(id, &spec).unwrap();
        assert!(read(&ed.model).is_err());
    }
}
