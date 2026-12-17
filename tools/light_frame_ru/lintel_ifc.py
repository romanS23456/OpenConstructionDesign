# SPDX-License-Identifier: AGPL-3.0-only
# SPDX-FileCopyrightText: 2026 OpenConstructionDesign Contributors
"""Read geometry for a selected rectangular lintel in a small panel IFC export."""
from dataclasses import dataclass
from hashlib import sha256
from itertools import product
from math import isfinite

EPS = 0.05  # Coordinate tolerance in mm, not an accepted construction gap.
ELEMENTS = {"IfcBeam", "IfcMember", "IfcColumn", "IfcBuildingElementProxy"}


class ModelGeometryError(ValueError):
    pass


@dataclass(frozen=True)
class Mesh:
    name: str
    guid: str
    lo: tuple
    hi: tuple
    vertices: tuple
    triangles: tuple
    support_candidate: bool


def mesh(name, guid, vertices, triangles, *, support_candidate=True):
    vs, ts = tuple(vertices), tuple(triangles)
    if not vs or any(len(p) != 3 or not all(isfinite(x) for x in p) for p in vs):
        raise ModelGeometryError(f"{name or guid}: invalid vertices")
    lo = tuple(min(p[i] for p in vs) for i in range(3))
    hi = tuple(max(p[i] for p in vs) for i in range(3))
    return Mesh(name, guid, lo, hi, vs, ts, support_candidate)


def rectangular(m):
    """Require eight box corners and six covered faces, even for duplicated triangles."""
    if any(b-a <= 2*EPS for a, b in zip(m.lo, m.hi)):
        return False
    mapped = []
    for p in m.vertices:
        key = []
        for i, x in enumerate(p):
            if abs(x-m.lo[i]) <= EPS:
                key.append(0)
            elif abs(x-m.hi[i]) <= EPS:
                key.append(1)
            else:
                return False
        mapped.append(tuple(key))
    if len(set(mapped)) != 8:
        return False
    faces = {(i, b): set() for i, b in product(range(3), range(2))}
    for t in m.triangles:
        if len(t) != 3 or any(not 0 <= j < len(mapped) for j in t):
            return False
        points = {mapped[j] for j in t}
        if len(points) != 3:
            return False
        face = next(((i, b) for i,b in faces if all(p[i] == b for p in points)), None)
        if face is None:
            return False
        faces[face].add(next(p for p in product(range(2), repeat=3)
                             if p[face[0]] == face[1] and p not in points))
    # Two triangles cover a face exactly when their omitted corners are opposite.
    return all(any(sum(x != y for x,y in zip(p,r)) == 2 for p in omitted for r in omitted)
               for omitted in faces.values())


def derive_geometry(meshes, selector):
    matches = [m for m in meshes if m.support_candidate and selector in (m.name, m.guid)]
    if len(matches) != 1:
        raise ModelGeometryError("member selector must match exactly one IFC element")
    h = matches[0]
    if not rectangular(h):
        raise ModelGeometryError("lintel must have six complete axis-aligned rectangular faces")
    sizes = [h.hi[i] - h.lo[i] for i in range(3)]
    axis = 0 if sizes[0] > sizes[1] else 1
    transverse = 1-axis
    if sizes[axis] <= max(sizes[transverse], sizes[2]) + EPS:
        raise ModelGeometryError("cannot identify a unique horizontal lintel span axis")
    # Conservative box contact check against the entire lintel volume, not just
    # the underside. AABB overlap alone does not establish an exact collision
    # for complex neighbors, but it must block this screening.
    for m in meshes:
        if m is h:
            continue
        overlap = [min(u,v)-max(a,b) for u,v,a,b in zip(h.hi,m.hi,h.lo,m.lo)]
        if min(overlap) > EPS:
            raise ModelGeometryError(f"{m.name or m.guid}: possible interference in lintel volume")
    supports = [[], []]
    for m in meshes:
        if m is h or m.lo[2] >= h.lo[2]-EPS or m.hi[2] < h.lo[2]-EPS:
            continue
        a, b = max(h.lo[axis],m.lo[axis]), min(h.hi[axis],m.hi[axis])
        y0, y1 = max(h.lo[transverse],m.lo[transverse]), min(h.hi[transverse],m.hi[transverse])
        if b-a <= EPS or y1-y0 <= EPS:
            continue
        # An unrecognized underside contact invalidates the two-seat assumption.
        if not m.support_candidate:
            raise ModelGeometryError(f"{m.name or m.guid}: unsupported IFC element contacts the lintel underside")
        if m.hi[2] > h.lo[2]+EPS:
            raise ModelGeometryError(f"{m.name or m.guid}: geometry penetrates the lintel seat")
        if not rectangular(m) or sizes[transverse]-(y1-y0) > EPS:
            raise ModelGeometryError(f"{m.name or m.guid}: seat is not a full-width rectangular contact")
        end_l, end_r = abs(a-h.lo[axis]) <= EPS, abs(b-h.hi[axis]) <= EPS
        if end_l == end_r:
            raise ModelGeometryError(f"{m.name or m.guid}: intermediate or continuous support is unsupported")
        supports[0 if end_l else 1].append((m,a,b))
    if any(len(side) != 1 for side in supports):
        raise ModelGeometryError("expected one unambiguous end support on each side")
    (lm, la, lb), (rm, ra, rb) = supports[0][0], supports[1][0]
    if ra-lb <= EPS:
        raise ModelGeometryError("no positive clear opening between seats")
    result = {
        "member_id": h.name or h.guid,
        "clear_opening_mm": round(ra-lb, 3),
        "width_mm": round(sizes[transverse], 3),
        "depth_mm": round(sizes[2], 3),
        "left_bearing_mm": round(lb-la, 3), "right_bearing_mm": round(rb-ra, 3),
    }
    evidence = {"longitudinal_axis": "XY"[axis], "coordinate_tolerance_mm": EPS,
                "lintel": {"name": h.name, "ifc_guid": h.guid},
                "left_support": {"name": lm.name, "ifc_guid": lm.guid},
                "right_support": {"name": rm.name, "ifc_guid": rm.guid},
                "support_detection": "geometric contact, not verified load transfer"}
    return result, evidence


def read_ifc(path, selector):
    try:
        import ifcopenshell
        import ifcopenshell.geom
    except ImportError as exc:
        raise ModelGeometryError("IFC mode requires IfcOpenShell") from exc
    if path.suffix.lower() != ".ifc" or path.stat().st_size > 32*1024*1024:
        raise ModelGeometryError("expected a panel-level .ifc file of at most 32 MiB")
    digest = sha256(path.read_bytes()).hexdigest()
    model = ifcopenshell.open(str(path))
    projects = model.by_type("IfcProject")
    if len(projects) != 1 or not projects[0].UnitsInContext:
        raise ModelGeometryError("IFC must have one project with declared units")
    length_units = [u for u in projects[0].UnitsInContext.Units
                    if getattr(u, "UnitType", None) == "LENGTHUNIT"]
    if len(length_units) != 1:
        raise ModelGeometryError("IFC must declare exactly one length unit")
    elements = [e for e in model.by_type("IfcElement") if e.Representation
                and not e.is_a("IfcFeatureElement") and not e.is_a("IfcVirtualElement")]
    if len(elements) > 500:
        raise ModelGeometryError("use a panel-only IFC export with no more than 500 represented physical elements")
    settings = ifcopenshell.geom.settings()
    settings.set("use-world-coords", True)
    settings.set("convert-back-units", False)  # IfcOpenShell world-space output is in metres.
    result = []
    for e in elements:
        name, guid = e.Name or "", e.GlobalId
        try:
            shape = ifcopenshell.geom.create_shape(settings, e)
            coords, triangles = shape.geometry.verts, shape.geometry.faces
            vs = [tuple(1000*x for x in coords[n:n+3]) for n in range(0,len(coords),3)]
            ts = [triangles[n:n+3] for n in range(0,len(triangles),3)]
            result.append(mesh(name, guid, vs, ts, support_candidate=e.is_a() in ELEMENTS))
        except (ValueError, RuntimeError) as exc:
            raise ModelGeometryError(f"{name or guid}: IFC geometry could not be read") from exc
    if sha256(path.read_bytes()).hexdigest() != digest:
        raise ModelGeometryError("IFC was modified during extraction; rerun with a stable copy")
    geometry, evidence = derive_geometry(result, selector)
    evidence.update({"source_kind": "IFC", "source_file": path.name, "source_sha256": digest,
                     "ifc_schema": model.schema})
    return geometry, evidence
