#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 OpenConstructionDesign Contributors
"""Generate a geometry-only straight timber wall preview and an OCD Lua recipe.

All dimensions are exact integer millimetres. Nothing is sized by a structural
calculation; the user supplies rough openings and proposed board dimensions.
No caller can turn a preview into an approved construction document.
"""
from __future__ import annotations

import argparse
import csv
from dataclasses import asdict, dataclass
import io
import json
from pathlib import Path
import re
import sys
from typing import Any

SCHEMA = "ocd.light_frame_ru.wall.v1"
STATE = "PREVIEW_NOT_FOR_CONSTRUCTION"
THICKNESS_MM = 50
DEPTHS_MM = (100, 150, 200)  # pilot user constraint, NOT a normative minimum
MAX_OPENINGS = 24
MAX_PARTS = 600
REQUIREMENTS = Path(__file__).with_name("requirements.json")


class InputError(ValueError):
    """The pilot cannot model this input."""


class ReleaseBlocked(InputError):
    """No construction release is possible in the geometry pilot."""


@dataclass(frozen=True)
class Opening:
    id: str
    kind: str
    x_mm: int
    width_mm: int
    sill_mm: int
    height_mm: int
    header_depth_mm: int
    header_plies: int

    @property
    def right(self) -> int:
        return self.x_mm + self.width_mm

    @property
    def head(self) -> int:
        return self.sill_mm + self.height_mm


@dataclass(frozen=True)
class Wall:
    id: str
    length_mm: int
    height_mm: int
    board_depth_mm: int
    max_stud_spacing_mm: int
    top_plates: int
    openings: tuple[Opening, ...]

    @property
    def top_z(self) -> int:
        return self.height_mm - self.top_plates * THICKNESS_MM


@dataclass(frozen=True)
class Board:
    id: str
    role: str
    x_mm: int
    y_mm: int
    z_mm: int
    dx_mm: int
    dy_mm: int
    dz_mm: int
    grain_axis: str
    opening_id: str | None = None

    @property
    def length_mm(self) -> int:
        return self.dx_mm if self.grain_axis == "x" else self.dz_mm

    @property
    def section_mm(self) -> tuple[int, int]:
        cross = (self.dy_mm, self.dz_mm) if self.grain_axis == "x" else (self.dx_mm, self.dy_mm)
        return tuple(sorted(cross))

    @property
    def volume_mm3(self) -> int:
        return self.dx_mm * self.dy_mm * self.dz_mm


def fields(obj: Any, expected: set[str], context: str) -> dict:
    if not isinstance(obj, dict):
        raise InputError(f"{context}: expected an object")
    missing, extra = expected - obj.keys(), obj.keys() - expected
    if missing or extra:
        raise InputError(f"{context}: missing {sorted(missing)}, unknown {sorted(extra)}")
    return obj


def integer(value: Any, name: str, low: int, high: int) -> int:
    if type(value) is not int or not low <= value <= high:
        raise InputError(f"{name}: expected an integer in {low}..{high}")
    return value


def ident(value: Any, name: str) -> str:
    if not isinstance(value, str) or re.fullmatch(r"[A-Za-z0-9_-]{1,24}", value) is None:
        raise InputError(f"{name}: use 1..24 ASCII letters, digits, '_' or '-'")
    return value


def parse_wall(raw: Any) -> Wall:
    data = fields(raw, {"schema", "units", "wall"}, "input")
    if data["schema"] != SCHEMA or data["units"] != "mm":
        raise InputError("unsupported schema or units; exact integer mm are required")
    w = fields(data["wall"], {"id", "length_mm", "height_mm", "board_depth_mm",
                             "max_stud_spacing_mm", "top_plates", "openings"}, "wall")
    wall_id = ident(w["id"], "wall.id")
    length = integer(w["length_mm"], "wall.length_mm", 500, 12000)
    height = integer(w["height_mm"], "wall.height_mm", 500, 6000)
    depth = integer(w["board_depth_mm"], "wall.board_depth_mm", 100, 200)
    if depth not in DEPTHS_MM:
        raise InputError("board depth outside this pilot's 100/150/200 mm catalogue")
    spacing = integer(w["max_stud_spacing_mm"], "wall.max_stud_spacing_mm", 50, 1200)
    plates = integer(w["top_plates"], "wall.top_plates", 1, 2)
    if not isinstance(w["openings"], list) or len(w["openings"]) > MAX_OPENINGS:
        raise InputError("wall.openings: a list of at most 24 openings is required")
    openings: list[Opening] = []
    used: set[str] = set()
    for i, raw_opening in enumerate(w["openings"]):
        o = fields(raw_opening, {"id", "kind", "x_mm", "width_mm", "sill_mm", "height_mm",
                                 "header_depth_mm", "header_plies"}, f"opening {i}")
        oid = ident(o["id"], f"opening {i}.id")
        if oid in used:
            raise InputError(f"duplicate opening id: {oid}")
        used.add(oid)
        kind = o["kind"]
        if kind not in ("window", "door"):
            raise InputError(f"{oid}: kind must be window or door")
        opening = Opening(
            oid, kind,
            integer(o["x_mm"], f"{oid}.x_mm", 0, length),
            integer(o["width_mm"], f"{oid}.width_mm", 200, length),
            integer(o["sill_mm"], f"{oid}.sill_mm", 0, height),
            integer(o["height_mm"], f"{oid}.height_mm", 200, height),
            integer(o["header_depth_mm"], f"{oid}.header_depth_mm", 100, 200),
            integer(o["header_plies"], f"{oid}.header_plies", 1, depth // THICKNESS_MM),
        )
        if opening.header_depth_mm not in DEPTHS_MM:
            raise InputError(f"{oid}: proposed header depth must be 100/150/200 mm")
        if kind == "door" and opening.sill_mm != 0:
            raise InputError(f"{oid}: this pilot supports doors at floor level only")
        if kind == "window" and opening.sill_mm < 2 * THICKNESS_MM:
            raise InputError(f"{oid}: this pilot requires room for the bottom plate and sill")
        t = THICKNESS_MM
        if opening.x_mm < 3*t or opening.right > length - 3*t:
            raise InputError(f"{oid}: no room for end stud, king stud and jack stud")
        if opening.head + opening.header_depth_mm > height - plates*t:
            raise InputError(f"{oid}: proposed header crosses upper plate zone")
        openings.append(opening)
    openings.sort(key=lambda o: (o.x_mm, o.id))
    for a, b in zip(openings, openings[1:]):
        if b.x_mm < a.right + 4*THICKNESS_MM:
            raise InputError(f"{a.id}/{b.id}: opening framing zones overlap")
    return Wall(wall_id, length, height, depth, spacing, plates, tuple(openings))


def between(left: int, right: int, max_spacing: int) -> list[int]:
    """Stud left edges between fixed left/right edges, excluding the fixed ends."""
    gap = right - left
    if gap < THICKNESS_MM:
        raise InputError("insufficient space between separate full-height studs")
    n = (gap + max_spacing - 1) // max_spacing
    if gap // n < THICKNESS_MM:
        raise InputError("requested spacing cannot be met without overlapping studs")
    return [left + gap*i//n for i in range(1, n)]


def span_studs(lo: int, hi: int, spacing: int) -> list[int]:
    """Studs within a horizontal span, including the two ends."""
    t = THICKNESS_MM
    if hi-lo < 2*t:
        if hi-lo < t:
            raise InputError("stud span narrower than board")
        return [lo+(hi-lo-t)//2]
    return [lo, *between(lo, hi-t, spacing), hi-t]


def overlap(a: Board, b: Board) -> bool:
    """Strict volumetric overlap; contacting faces are permitted."""
    return all(x < y+dy and y < x+dx for x,dx,y,dy in (
        (a.x_mm,a.dx_mm,b.x_mm,b.dx_mm),
        (a.y_mm,a.dy_mm,b.y_mm,b.dy_mm),
        (a.z_mm,a.dz_mm,b.z_mm,b.dz_mm)))


def validate_geometry(w: Wall, boards: list[Board]) -> None:
    if not boards:
        raise InputError("empty panel geometry")
    seen: set[str] = set()
    for b in boards:
        if b.id in seen:
            raise InputError("duplicate board ID")
        seen.add(b.id)
        if min(b.dx_mm, b.dy_mm, b.dz_mm) <= 0 or min(b.x_mm,b.y_mm,b.z_mm) < 0:
            raise InputError(f"{b.id}: invalid solid dimensions")
        if b.x_mm+b.dx_mm > w.length_mm or b.y_mm+b.dy_mm > w.board_depth_mm or b.z_mm+b.dz_mm > w.height_mm:
            raise InputError(f"{b.id}: board outside panel")
        if b.section_mm not in tuple((THICKNESS_MM,d) for d in DEPTHS_MM):
            raise InputError(f"{b.id}: outside the board catalogue")
        if min(b.length_mm, b.dz_mm) < 5:
            raise InputError(f"{b.id}: below the Lua solid minimum length")
        for o in w.openings:
            void = Board("void", "void", o.x_mm, 0, o.sill_mm, o.width_mm, w.board_depth_mm, o.height_mm, "z")
            if overlap(b, void):
                raise InputError(f"{b.id}: intrudes into rough opening {o.id}")
    for i, a in enumerate(boards):
        for b in boards[i+1:]:
            if overlap(a,b):
                raise InputError(f"board overlap: {a.id}/{b.id}")


def generate(w: Wall) -> list[Board]:
    """Generate an independent, deterministic panel with explicit proposed header plies."""
    t, d, top = THICKNESS_MM, w.board_depth_mm, w.top_z
    boards: list[Board] = []

    def add(role: str, x: int, y: int, z: int, dx: int, dy: int, dz: int,
            grain: str = "z", opening: str | None = None):
        if len(boards) >= MAX_PARTS:
            raise InputError("pilot part count limit exceeded")
        boards.append(Board(f"{w.id}_{len(boards)+1:04d}_{role}",role,x,y,z,dx,dy,dz,grain,opening))

    def stud(role: str, x: int, start: int, end: int, opening: str | None = None):
        if end > start:
            add(role,x,0,start,t,d,end-start,"z",opening)

    # Bottom plate is interrupted only at floor-level rough door voids.
    cursor = 0
    for o in (o for o in w.openings if o.kind == "door"):
        if o.x_mm > cursor:
            add("bottom_plate",cursor,0,0,o.x_mm-cursor,d,t,"x")
        cursor = o.right
    if cursor < w.length_mm:
        add("bottom_plate",cursor,0,0,w.length_mm-cursor,d,t,"x")
    for p in range(w.top_plates):
        add("top_plate",0,0,top+p*t,w.length_mm,d,t,"x")

    # Full-height studs: independent spans adjacent to each opening's king studs.
    left = 0
    stud("end_stud", left, t, top)
    for o in w.openings:
        king_left, king_right = o.x_mm-2*t, o.right+t
        for x in between(left, king_left, w.max_stud_spacing_mm):
            stud("stud",x,t,top)
        stud("king",king_left,t,top,o.id)
        stud("king",king_right,t,top,o.id)
        stud("jack",o.x_mm-t,t,o.head,o.id)
        stud("jack",o.right,t,o.head,o.id)

        # Header dimensions are explicit concept inputs, not determined from loads.
        # Each ply is one 50 mm board placed on edge; the pack is centred in the wall.
        y0 = (d-o.header_plies*t)//2
        for ply in range(o.header_plies):
            add("header",o.x_mm-t,y0+ply*t,o.head,o.width_mm+2*t,t,o.header_depth_mm,"x",o.id)
        for x in span_studs(o.x_mm-t, o.right+t, w.max_stud_spacing_mm):
            stud("upper_cripple",x,o.head+o.header_depth_mm,top,o.id)
        if o.kind == "window":
            add("sill",o.x_mm,0,o.sill_mm-t,o.width_mm,d,t,"x",o.id)
            for x in span_studs(o.x_mm,o.right,w.max_stud_spacing_mm):
                stud("lower_cripple",x,t,o.sill_mm-t,o.id)
        left = king_right

    end = w.length_mm-t
    for x in between(left,end,w.max_stud_spacing_mm):
        stud("stud",x,t,top)
    stud("end_stud",end,t,top)
    validate_geometry(w, boards)
    return boards


def report(w: Wall, boards: list[Board]) -> dict:
    """Return a fail-closed report. There is intentionally no approval switch."""
    validate_geometry(w, boards)
    coverage = json.loads(REQUIREMENTS.read_text(encoding="utf-8"))
    return {
        "schema": "ocd.light_frame_ru.preview.v1", "status": STATE,
        "construction_ready": False, "norm_compliance": "not_demonstrated",
        "scope": "single straight wall geometry only; no engineering release",
        "wall": asdict(w), "part_count": len(boards),
        "volume_m3": sum(b.volume_mm3 for b in boards)/1_000_000_000,
        "geometry_checks": {"inside_wall": "pass", "rough_openings_clear": "pass",
                            "no_solid_overlap": "pass", "pilot_board_catalog": "pass"},
        "rule_provenance": "50x100/150/200 mm catalogue and requested spacing are pilot/user restrictions, not SP compliance claims",
        "normative_coverage": coverage,
        "parts": [dict(asdict(b), length_mm=b.length_mm, section_mm=list(b.section_mm)) for b in boards],
    }


def metres(mm: float) -> str:
    # mm coordinates include half-mm centres; emit exact decimal metres without exponent.
    return f"{mm/1000:.4f}".rstrip("0").rstrip(".") or "0"


def lua_preview(boards: list[Board]) -> str:
    """Create rectangular solids via the existing OCD sandbox API (metres)."""
    lines = ["-- SPDX-License-Identifier: AGPL-3.0-only",
             "-- PREVIEW_NOT_FOR_CONSTRUCTION: no structural calculations.",
             "-- Members are semantic solids, not an analytical load-path model."]
    for b in boards:
        m = metres
        x,y = m(b.x_mm+b.dx_mm/2),m(b.y_mm+b.dy_mm/2)
        lines.append(
            f'part("{b.id}", extrude(profile.rect({m(b.dx_mm)}, {m(b.dy_mm)}), '
            f'vec3({x}, {y}, {m(b.z_mm)}), vec3({x}, {y}, {m(b.z_mm+b.dz_mm)})), '
            '{material = "Timber", ifc = "IfcMember", predefined = "MEMBER"})')
    return "\n".join(lines)+"\n"


def cut_preview(boards: list[Board]) -> str:
    out = io.StringIO(newline="")
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(["status","id","role","section_mm","length_mm","opening_id"])
    for b in boards:
        writer.writerow([STATE,b.id,b.role,"x".join(map(str,b.section_mm)),b.length_mm,b.opening_id or ""])
    return out.getvalue()


def build_files(spec: Any, require_construction_ready: bool = False) -> dict[str,str]:
    if require_construction_ready:
        raise ReleaseBlocked("construction release is blocked: engineering checks are not implemented")
    w = parse_wall(spec)
    boards = generate(w)
    return {
        "preview_report.json": json.dumps(report(w,boards),ensure_ascii=False,indent=2,sort_keys=True)+"\n",
        "preview_not_for_construction.lua": lua_preview(boards),
        "cut_list_preview.csv": cut_preview(boards),
    }


def write_new_directory(path: Path, outputs: dict[str,str]) -> None:
    """Refuse an existing path and never overwrite a file."""
    path.mkdir()
    written: list[Path] = []
    try:
        for name, value in outputs.items():
            dest=path/name
            with dest.open("x", encoding="utf-8", newline="") as stream:
                written.append(dest)
                stream.write(value)
    except OSError:
        # Only clean up files we created, never a pre-existing directory.
        for p in written:
            p.unlink(missing_ok=True)
        try:
            path.rmdir()
        except OSError:
            pass
        raise


def main(argv: list[str] | None = None) -> int:
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True, help="new directory for preview files")
    parser.add_argument("--require-construction-ready", action="store_true",
                        help="fail without generating files; this pilot never releases construction documents")
    args=parser.parse_args(argv)
    try:
        raw=args.input.read_bytes()
        if len(raw) > 256_000:
            raise InputError("input file too large")
        outputs=build_files(json.loads(raw),args.require_construction_ready)
        write_new_directory(args.out,outputs)
        print(f"{STATE}: wrote preview to {args.out}")
        return 0
    except (OSError,ValueError) as e:
        print(f"BLOCKED: {e}",file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
