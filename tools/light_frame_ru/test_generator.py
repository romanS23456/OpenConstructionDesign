# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 OpenConstructionDesign Contributors
"""Tests of the geometry pilot and exact arithmetic beam reference."""
from copy import deepcopy
from fractions import Fraction
import ctypes
import ctypes.util
import csv
import io
import json
from pathlib import Path
import tempfile
import unittest

from generator import (InputError, ReleaseBlocked, STATE, between, build_files, generate,
                       lua_preview, main, overlap, parse_wall, report, write_new_directory)
from beam_reference import simply_supported_udl

EXAMPLE = Path(__file__).with_name("example.json")
DATA = json.loads(EXAMPLE.read_text(encoding="utf-8"))


def empty_wall():
    data = deepcopy(DATA)
    data["wall"].update(length_mm=1200, height_mm=3000, openings=[])
    return data


class GeometryTests(unittest.TestCase):
    def test_exact_simple_wall_counts_and_volume(self):
        w = parse_wall(empty_wall())
        b = generate(w)
        self.assertEqual(len(b), 6)
        self.assertEqual(sum(p.volume_mm3 for p in b), 91_125_000)
        studs = [p for p in b if p.grain_axis == "z"]
        self.assertEqual([p.x_mm for p in studs], [0,575,1150])
        self.assertTrue(all(p.length_mm == 2850 for p in studs))

    def test_window_door_and_explicit_header(self):
        w = parse_wall(DATA)
        boards = generate(w)
        self.assertEqual(len(boards),31)
        self.assertEqual(sum(b.volume_mm3 for b in boards),414_375_000)
        self.assertEqual(len([b for b in boards if b.role=="header"]),6)
        self.assertEqual(sum(b.length_mm for b in boards if b.role=="bottom_plate"),3300)
        self.assertEqual(len([b for b in boards if b.role=="sill"]),1)
        for o in w.openings:
            # Independently inspect intersection along the wall axis and vertical axis.
            for b in boards:
                wx = min(b.x_mm+b.dx_mm,o.right)-max(b.x_mm,o.x_mm)
                wz = min(b.z_mm+b.dz_mm,o.head)-max(b.z_mm,o.sill_mm)
                self.assertFalse(wx > 0 and wz > 0,b.id)
        self.assertFalse(any(overlap(a,b) for i,a in enumerate(boards) for b in boards[i+1:]))
        self.assertEqual(len({b.id for b in boards}),len(boards))

    def test_catalogue_and_spacing(self):
        for d in (100,150,200):
            for spacing in (200,400,600):
                raw=empty_wall()
                raw["wall"].update(board_depth_mm=d,max_stud_spacing_mm=spacing)
                b=generate(parse_wall(raw))
                p=sorted(x.x_mm for x in b if x.grain_axis=="z")
                self.assertTrue(all(y-x<=spacing for x,y in zip(p,p[1:])))
                self.assertTrue(all(x.section_mm==(50,d) for x in b))

    def test_determinism_and_opening_order(self):
        reversed_spec=deepcopy(DATA)
        reversed_spec["wall"]["openings"].reverse()
        self.assertEqual(build_files(DATA),build_files(reversed_spec))

    def test_bad_inputs_block_generation(self):
        changes=[
            ("units",lambda d:d.update(units="m")),
            ("unknown approval",lambda d:d.update(approved=True)),
            ("boolean",lambda d:d["wall"].update(height_mm=True)),
            ("catalogue",lambda d:d["wall"].update(board_depth_mm=250)),
            ("bad placement",lambda d:d["wall"]["openings"][0].update(x_mm=50)),
            ("overlap",lambda d:d["wall"]["openings"][1].update(x_mm=1400)),
            ("duplicate",lambda d:d["wall"]["openings"][1].update(id="W01")),
            ("header overflow",lambda d:d["wall"]["openings"][0].update(height_mm=2000)),
            ("header count",lambda d:d["wall"]["openings"][0].update(header_plies=4)),
            ("negative",lambda d:d["wall"]["openings"][0].update(width_mm=-900)),
            ("raised door",lambda d:d["wall"]["openings"][1].update(sill_mm=200)),
        ]
        for label,apply in changes:
            with self.subTest(label=label):
                raw=deepcopy(DATA)
                apply(raw)
                with self.assertRaises(InputError):
                    build_files(raw)
        with self.assertRaises(InputError):
            between(0,51,50)

    def test_no_construction_status_or_bypass(self):
        r=report(parse_wall(DATA),generate(parse_wall(DATA)))
        self.assertEqual(r["status"], STATE)
        self.assertIs(r["construction_ready"],False)
        self.assertEqual(r["norm_compliance"],"not_demonstrated")
        self.assertTrue(all(c["state"]=="not_evaluated" for c in r["normative_coverage"]["checks"]))
        with self.assertRaises(ReleaseBlocked):
            build_files(DATA, require_construction_ready=True)
        for row in csv.DictReader(io.StringIO(build_files(DATA)["cut_list_preview.csv"])):
            self.assertEqual(row["status"],STATE)

    def test_report_rechecks_geometry(self):
        w = parse_wall(DATA)
        boards = generate(w)
        with self.assertRaises(InputError):
            report(w, [])
        with self.assertRaises(InputError):
            report(w, [*boards, boards[0]])

    def test_cli_writes_new_preview_and_refuses_existing_or_release(self):
        with tempfile.TemporaryDirectory() as d:
            base=Path(d)
            out=base/"result"
            self.assertEqual(main(["--input",str(EXAMPLE),"--out",str(out)]),0)
            before={p.name:p.read_bytes() for p in out.iterdir()}
            self.assertEqual(main(["--input",str(EXAMPLE),"--out",str(out)]),2)
            self.assertEqual(before,{p.name:p.read_bytes() for p in out.iterdir()})
            blocked=base/"blocked"
            self.assertEqual(main(["--input",str(EXAMPLE),"--out",str(blocked),"--require-construction-ready"]),2)
            self.assertFalse(blocked.exists())

    def test_lua_recipe_executes_against_mock_host(self):
        """Actual Lua execution with mock API. This is not the native OCD integration."""
        name=ctypes.util.find_library("lua5.4")
        if not name:
            self.skipTest("Lua 5.4 shared library not installed")
        lua=ctypes.CDLL(name)
        lua.luaL_newstate.restype=ctypes.c_void_p
        lua.luaL_openlibs.argtypes=[ctypes.c_void_p]
        lua.luaL_loadbufferx.argtypes=[ctypes.c_void_p,ctypes.c_char_p,ctypes.c_size_t,ctypes.c_char_p,ctypes.c_char_p]
        lua.luaL_loadbufferx.restype=ctypes.c_int
        lua.lua_pcallk.argtypes=[ctypes.c_void_p,ctypes.c_int,ctypes.c_int,ctypes.c_int,ctypes.c_int64,ctypes.c_void_p]
        lua.lua_pcallk.restype=ctypes.c_int
        lua.lua_tolstring.argtypes=[ctypes.c_void_p,ctypes.c_int,ctypes.c_void_p]
        lua.lua_tolstring.restype=ctypes.c_char_p
        lua.lua_close.argtypes=[ctypes.c_void_p]
        boards=generate(parse_wall(DATA))
        stub = """
local parts = {}
profile = {rect = function(w,h) assert(w>0 and h>0); return {w,h} end}
function vec3(x,y,z) return {x,y,z} end
function extrude(p,a,b) assert(b[3]>a[3]); return {p,a,b} end
function part(name,f,opts)
  assert(not parts[name])
  assert(opts.ifc=="IfcMember" and opts.material=="Timber" and opts.predefined=="MEMBER")
  parts[name]=f
end
local function near(a,b) assert(math.abs(a-b)<0.000000001) end
"""
        checks=[]
        for b in boards:
            checks.append(
                f'local f=parts["{b.id}"]; assert(f); '
                f'near(f[1][1],{b.dx_mm/1000}); near(f[1][2],{b.dy_mm/1000}); '
                f'near(f[2][1],{(b.x_mm+b.dx_mm/2)/1000}); near(f[2][2],{(b.y_mm+b.dy_mm/2)/1000}); '
                f'near(f[2][3],{b.z_mm/1000}); near(f[3][3],{(b.z_mm+b.dz_mm)/1000})')
        script=(stub+lua_preview(boards)+"\n"+"\n".join(checks)).encode()
        state=lua.luaL_newstate()
        self.assertTrue(state)
        try:
            lua.luaL_openlibs(state)
            rc=lua.luaL_loadbufferx(state,script,len(script),b"pilot-test",b"t")
            if rc==0:
                rc=lua.lua_pcallk(state,0,0,0,0,None)
            self.assertEqual(rc,0, lua.lua_tolstring(state,-1,None) if rc else "")
        finally:
            lua.lua_close(state)


class ReferenceTests(unittest.TestCase):
    def test_closed_form_synthetic_udl(self):
        r=simply_supported_udl(4000,50,200,10000,1000)
        self.assertEqual(r["reaction_left_N"],2000)
        self.assertEqual(r["reaction_right_N"],2000)
        self.assertEqual(r["equilibrium_residual_N"],0)
        self.assertEqual(r["second_moment_mm4"],Fraction(100_000_000,3))
        self.assertEqual(r["max_bending_N_mm"],2_000_000)
        self.assertEqual(r["max_deflection_mm"],10)
        self.assertFalse(r["construction_ready"])

    def test_scaling_and_invalid_values(self):
        a=simply_supported_udl(4000,50,200,10000,1000)
        b=simply_supported_udl(4000,50,200,20000,1000)
        self.assertEqual(a["max_deflection_mm"],2*b["max_deflection_mm"])
        self.assertEqual(a["max_bending_N_mm"],b["max_bending_N_mm"])
        with self.assertRaises(ValueError):
            simply_supported_udl(0,50,200,10000,1000)
        with self.assertRaises(ValueError):
            simply_supported_udl(4000,50,200,True,1000)


if __name__ == "__main__":
    unittest.main()
