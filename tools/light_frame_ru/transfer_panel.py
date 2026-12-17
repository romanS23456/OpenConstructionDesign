#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Copy axis-aligned rectangular boards from explicit coordinates, never redesign."""
from __future__ import annotations

import argparse
from collections import Counter
import csv
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
import io
from itertools import combinations, product
import json
from pathlib import Path
import re
import sys
import unicodedata

from generator import InputError, STATE, fields, write_new_directory

SCHEMA = "ocd.light_frame_ru.transfer.v1"
MAX_COORD = 100_000_000  # 100 m in micrometres
AXES = ("x", "y", "z")


def name(v: object) -> str:
    if (not isinstance(v, str) or not v.strip() or len(v) > 96
            or any(unicodedata.category(c).startswith("C") for c in v)):
        raise InputError("expected a non-empty label of up to 96 printable characters")
    return v


def um(v: object) -> int:
    if type(v) not in (int, str, Decimal):
        raise InputError("coordinate must be a decimal millimetre value, not a boolean or float")
    s = str(v)
    if not re.fullmatch(r"[+-]?[0-9]{1,6}(?:\.[0-9]{1,3})?", s):
        raise InputError("coordinate must have at most 0.001 mm precision")
    n = int(Decimal(s) * 1000)
    if abs(n) > MAX_COORD:
        raise InputError("coordinate exceeds 100 m range")
    return n


def triple(v: object) -> tuple[int,int,int]:
    if not isinstance(v, list) or len(v) != 3:
        raise InputError("expected [X,Y,Z]")
    return tuple(map(um, v))


def dec(x: Decimal) -> str:
    s = format(x, "f")
    return s.rstrip("0").rstrip(".") if "." in s else s


def mm(n: int) -> str:
    return dec(Decimal(n)/1000)


@dataclass(frozen=True)
class Box:
    id: str
    origin: tuple[int,int,int]
    size: tuple[int,int,int]
    role: str | None = None
    grain_axis: str | None = None

    @property
    def end(self) -> tuple[int,int,int]:
        return tuple(a+b for a,b in zip(self.origin,self.size))

    def manifest(self) -> dict:
        return dict(id=self.id, origin_mm=list(map(mm,self.origin)),
                    size_mm=list(map(mm,self.size)))


def parse_box(raw: object, board: bool) -> Box:
    keys={"id","origin_mm","size_mm"} | ({"role","grain_axis"} if board else set())
    d=fields(raw,keys,"board" if board else "opening")
    id_=name(d["id"])
    origin,size=triple(d["origin_mm"]),triple(d["size_mm"])
    if min(size)<(5000 if board else 1):
        raise InputError(f"{id_}: invalid dimension (OCD solid minimum for boards is 5 mm)")
    if any(abs(a+b)>MAX_COORD for a,b in zip(origin,size)):
        raise InputError(f"{id_}: end exceeds 100 m range")
    if board and d["grain_axis"] not in AXES:
        raise InputError(f"{id_}: grain_axis must be x/y/z")
    return Box(id_,origin,size,name(d["role"]) if board else None,d.get("grain_axis"))


def relation(a: Box,b: Box) -> str:
    delta=[min(x,y)-max(u,v) for x,y,u,v in zip(a.end,b.end,a.origin,b.origin)]
    if min(delta)<0:
        return "gap"
    if min(delta)>0:
        return "overlap"
    return ("face_contact","edge_contact","point_contact")[delta.count(0)-1]


def lua(boards: list[Box]) -> str:
    def m(n: int, divisor: int=1_000_000) -> str:
        return dec(Decimal(n)/divisor)
    lines=["-- PREVIEW ONLY: copied geometry, not an engineering calculation"]
    for i,b in enumerate(boards,1):
        x,y,z=b.origin
        dx,dy,dz=b.size
        cx,cy=m(2*x+dx,2_000_000),m(2*y+dy,2_000_000)
        lines.append(f'part("AF_TRANSFER_{i:04d}", extrude(profile.rect({m(dx)}, {m(dy)}), '
                     f'vec3({cx}, {cy}, {m(z)}), vec3({cx}, {cy}, {m(z+dz)})), '
                     '{material = "Timber", ifc = "IfcMember", predefined = "MEMBER"})')
    return "\n".join(lines)+"\n"


def build(raw: object) -> dict[str,str]:
    d=fields(raw,{"schema","units","panel_id","boards","openings"},"input")
    if (d["schema"],d["units"])!=(SCHEMA,"mm"):
        raise InputError("unsupported schema or units")
    panel_id=name(d["panel_id"])
    if not isinstance(d["boards"],list) or not 1<=len(d["boards"])<=600:
        raise InputError("boards must contain 1..600 items")
    if not isinstance(d["openings"],list) or len(d["openings"])>48:
        raise InputError("openings must contain 0..48 items")
    boards=[parse_box(v,True) for v in d["boards"]]
    openings=[parse_box(v,False) for v in d["openings"]]
    for group in (boards,openings):
        if len({x.id for x in group})!=len(group):
            raise InputError("duplicate IDs")
    tally=Counter()
    for a,b in combinations(boards,2):
        what=relation(a,b)
        if what=="overlap":
            raise InputError(f"board overlap: {a.id} / {b.id}")
        tally[what]+=1
    for b in boards:
        for v in openings:
            if relation(b,v)=="overlap":
                raise InputError(f"{b.id}: intersects opening {v.id}")
    stream=io.StringIO(newline="")
    writer=csv.writer(stream,lineterminator="\n")
    writer.writerow(["status","native_id","source_id","role","grain_axis","length_mm","section_mm"])
    entries=[]
    for i,b in enumerate(boards,1):
        token=f"AF_TRANSFER_{i:04d}"
        axis=AXES.index(b.grain_axis)
        length=mm(b.size[axis])
        section=[mm(z) for z in sorted(v for j,v in enumerate(b.size) if j!=axis)]
        # Keep the exact source ID in JSON; prevent spreadsheet formula injection in CSV.
        def cell(s: str) -> str:
            return "'"+s if s.lstrip().startswith(("=","+","-","@")) else s
        writer.writerow([STATE,token,cell(b.id),cell(b.role),b.grain_axis,length,"x".join(section)])
        entries.append(dict(b.manifest(),native_id=token,role=b.role,grain_axis=b.grain_axis,
                            length_mm=length,section_mm=section))
    report=dict(schema="ocd.light_frame_ru.transfer_report.v1",units="mm",panel_id=panel_id,
                status=STATE,construction_ready=False,norm_compliance="not_demonstrated",
                part_count=len(boards),face_contacts=tally["face_contact"],
                pair_relations=dict(tally),openings=[o.manifest() for o in openings],boards=entries)
    return {"transfer_report.json":json.dumps(report,ensure_ascii=False,indent=2)+"\n",
            "transfer_preview.lua":lua(boards),"transfer_preview.csv":stream.getvalue()}


def unique_object(items: list) -> dict:
    d=dict(items)
    if len(d)!=len(items):
        raise InputError("duplicate JSON keys")
    return d


def verify_native(report_path: Path, obj_path: Path) -> int:
    """Compare every native OBJ vertex against its expected rectangular solid."""
    report=json.loads(report_path.read_text(encoding="utf-8"))
    if report.get("schema")!="ocd.light_frame_ru.transfer_report.v1":
        raise InputError("invalid transfer report")
    if obj_path.stat().st_size>16_000_000:
        raise InputError("native model OBJ is too large")
    ref={}
    for b in report["boards"]:
        lo=triple(b["origin_mm"])
        hi=tuple(u+v for u,v in zip(lo,triple(b["size_mm"])))
        ref[b["native_id"]]=set(product(*zip(lo,hi)))
    actual={}
    vertices=None
    with obj_path.open(encoding="utf-8") as stream:
        for l in stream:
            if l.startswith("o "):
                key=re.fullmatch(r"o (AF_TRANSFER_[0-9]{4})(?:_.*)?",l.rstrip())
                if not key or key[1] in actual:
                    raise InputError("native model has unrecognized or duplicate parts")
                vertices=actual.setdefault(key[1],[])
            elif l.startswith("v "):
                if vertices is None or len(vertices)>=8:
                    raise InputError("native model does not contain expected cuboids")
                try:
                    x,z,y=map(Decimal,l.split()[1:4])
                except ValueError as e:
                    raise InputError("native model has invalid vertices") from e
                if not all(t.is_finite() for t in (x,z,y)):
                    raise InputError("native model has non-finite vertices")
                vertices.append((x*1_000_000,-y*1_000_000,z*1_000_000))
    if actual.keys()!=ref.keys():
        raise InputError(f"native model contains {len(actual)} boards, expected {len(ref)}")
    for k,points in actual.items():
        pending=set(ref[k])
        for v in points:
            nearest=min(pending,key=lambda q:max(abs(a-b) for a,b in zip(v,q)))
            if any(abs(a-b)>1 for a,b in zip(v,nearest)):
                raise InputError(f"native model changed the coordinates of {k} (>0.001 mm)")
            pending.remove(nearest)
        if pending:
            raise InputError(f"native model has missing vertices: {k}")
    return len(ref)


def main(argv: list[str] | None=None) -> int:
    cli=argparse.ArgumentParser(description=__doc__)
    mode=cli.add_mutually_exclusive_group(required=True)
    mode.add_argument("--input",type=Path)
    mode.add_argument("--verify-report",type=Path)
    cli.add_argument("--obj",type=Path,help="native OBJ export to compare against the transfer report")
    cli.add_argument("--out",type=Path,help="new output directory")
    cli.add_argument("--require-construction-ready",action="store_true")
    args=cli.parse_args(argv)
    try:
        if args.require_construction_ready:
            raise InputError("construction release is blocked: geometry-only transfer")
        if args.verify_report:
            if args.obj is None or args.out is not None:
                raise InputError("verification needs --obj and does not accept --out")
            count=verify_native(args.verify_report,args.obj)
            print(f"NATIVE_GEOMETRY_MATCH: {count} boards within 0.001 mm; {STATE}")
            return 0
        if args.out is None or args.obj is not None:
            raise InputError("transfer needs --out and does not accept --obj")
        with args.input.open("rb") as f:
            data=f.read(256001)
        if len(data)>256000:
            raise InputError("input file too large")
        outputs=build(json.loads(data,parse_float=Decimal,object_pairs_hook=unique_object))
        write_new_directory(args.out,outputs)
        print(f"{STATE}: wrote transfer to {args.out}")
        return 0
    except (OSError,ValueError,InvalidOperation) as e:
        print(f"BLOCKED: {e}",file=sys.stderr)
        return 2


if __name__=="__main__":
    raise SystemExit(main())
