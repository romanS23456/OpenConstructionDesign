# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 OpenConstructionDesign Contributors
import unittest

from lintel_ifc import ModelGeometryError, derive_geometry, mesh


def box(name, lo, hi, *, swap=False, missing_face=False):
    a, b, c = lo
    d, e, f = hi
    corners = ((a,b,c),(d,b,c),(d,e,c),(a,e,c),(a,b,f),(d,b,f),(d,e,f),(a,e,f))
    if swap:
        corners = [(y, x, z) for x, y, z in corners]
    tris = [(0,1,2),(0,2,3),(4,5,6),(4,6,7),(0,1,5),(0,5,4),
            (1,2,6),(1,6,5),(2,3,7),(2,7,6),(0,3,7),(0,7,4)]
    if missing_face:
        tris = tris[2:]
    return mesh(name, name + "-guid", corners, tris)


def example(swap=False, gap=0, right_width=150):
    return [box("H01", (100, 0, 2300), (1100, 150, 2450), swap=swap),
            box("L", (100, 0, 0), (150, 150, 2300-gap), swap=swap),
            box("R", (1040, 0, 0), (1100, right_width, 2300), swap=swap),
            box("U", (600, 0, 2450), (650, 150, 3000), swap=swap),
            box("K", (50, 0, 0), (100, 150, 3000), swap=swap)]


class LintelIfcGeometryTest(unittest.TestCase):
    def test_derives_dimensions_and_supports_on_either_horizontal_axis(self):
        for swap in (False, True):
            g, evidence = derive_geometry(example(swap), "H01-guid")
            self.assertEqual(g, {
                "member_id": "H01", "clear_opening_mm": 890., "width_mm": 150.,
                "depth_mm": 150., "left_bearing_mm": 50., "right_bearing_mm": 60.,
            })
            self.assertEqual(evidence["left_support"]["name"], "L")
            self.assertEqual(evidence["right_support"]["name"], "R")
            self.assertEqual(evidence["longitudinal_axis"], ("Y" if swap else "X"))

    def test_blocks_embedded_conflict_but_keeps_face_contact(self):
        m = example()
        contact = box("TOUCH",(350,150,2300),(700,165,2450))
        self.assertEqual(derive_geometry(m+[contact], "H01")[0]["clear_opening_mm"], 890)
        for obj in (box("INSIDE",(425,25,2320),(575,125,2420)),
                    box("FROM-SIDE",(425,140,2310),(575,180,2440)),
                    box("FROM-TOP",(425,10,2440),(575,80,2520))):
            with self.assertRaisesRegex(ModelGeometryError,"interference"):
                derive_geometry(m+[obj], "H01")

    def test_gap_partial_width_and_duplicate_are_blocked(self):
        for model in (example(gap=1), example(right_width=130),
                      example()+[box("L2",(100,0,0),(150,150,2300))],
                      example()+[box("MID",(600,0,0),(650,150,2300))]):
            with self.assertRaises(ModelGeometryError):
                derive_geometry(model, "H01")

    def test_unclosed_header_and_support_are_blocked(self):
        for i in (0,1):
            m = example()
            old = m[i]
            m[i] = box(old.name, old.lo, old.hi, missing_face=True)
            with self.assertRaises(ModelGeometryError):
                derive_geometry(m, "H01")

    def test_short_tapered_or_penetrating_support_is_not_guessed(self):
        m = example()
        m[1] = box("L",(110,0,0),(150,150,2300))
        with self.assertRaises(ModelGeometryError):
            derive_geometry(m, "H01")
        m[1] = box("L",(100,0,0),(150,150,2301))
        with self.assertRaises(ModelGeometryError):
            derive_geometry(m, "H01")

    def test_cli_reads_an_ifc_in_metres_or_millimetres(self):
        try:
            import ifcopenshell
        except ImportError:
            self.skipTest("IfcOpenShell not installed")
        import json
        from pathlib import Path
        import subprocess
        import sys
        import tempfile

        for prefix, coefficient in ((None, 0.001), ("MILLI", 1.0)):
            with self.subTest(prefix=prefix), tempfile.TemporaryDirectory() as td:
                f = ifcopenshell.file(schema="IFC4")
                unit = f.createIfcSIUnit(UnitType="LENGTHUNIT", Prefix=prefix, Name="METRE")
                origin = f.createIfcCartesianPoint((0., 0., 0.))
                context = f.createIfcGeometricRepresentationContext(
                    ContextType="Model", CoordinateSpaceDimension=3, Precision=1e-8,
                    WorldCoordinateSystem=f.createIfcAxis2Placement3D(origin))
                f.createIfcProject(GlobalId=ifcopenshell.guid.new(), Name="Synthetic example",
                                   RepresentationContexts=[context],
                                   UnitsInContext=f.createIfcUnitAssignment([unit]))
                for m in example():
                    coords = f.createIfcCartesianPointList3D(
                        [[float(x*coefficient) for x in p] for p in m.vertices])
                    geometry = f.createIfcTriangulatedFaceSet(
                        Coordinates=coords, Closed=True, CoordIndex=[[i+1 for i in t] for t in m.triangles])
                    shape = f.createIfcShapeRepresentation(context, "Body", "Tessellation", [geometry])
                    f.createIfcBuildingElementProxy(GlobalId=ifcopenshell.guid.new(),
                                                    Name=m.name,
                                                    Representation=f.createIfcProductDefinitionShape(
                                                        Representations=[shape]))
                model = Path(td)/"test.ifc"
                f.write(str(model))
                cli = Path(__file__).with_name("lintel_check.py")
                p = subprocess.run([sys.executable, str(cli), "--ifc", str(model), "--member", "H01"],
                                   capture_output=True, encoding="utf-8", check=False)
                self.assertEqual(p.returncode, 2, p.stderr)
                result = json.loads(p.stdout)
                self.assertEqual(result["status"], "BLOCKED_MISSING_LOADS", result)
                self.assertEqual(result["geometry"]["support_axis_span_mm"], 945)
                self.assertEqual(result["geometry_evidence"]["right_support"]["name"], "R")
                self.assertFalse(result["construction_ready"])


if __name__ == "__main__":
    unittest.main()
