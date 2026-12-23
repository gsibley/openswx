"""Geometry helpers: SOLIDWORKS-convention planes, persistent face/edge references, tessellation."""
from __future__ import annotations

import math
import threading

from build123d import Axis, Edge, Face, Plane, Shape, Vector
from nanocct.BRepBuilderAPI import BRepBuilderAPI_MakeVertex
from nanocct.BRepExtrema import BRepExtrema_DistShapeShape
from nanocct.gp import gp_Pnt

X, Y, Z = Vector(1, 0, 0), Vector(0, 1, 0), Vector(0, 0, 1)


def vec(v) -> Vector:
    return v if isinstance(v, Vector) else Vector(*v)


def tup(v) -> list[float]:
    v = vec(v)
    return [round(v.X, 9), round(v.Y, 9), round(v.Z, 9)]


def plane_for_normal(origin, normal) -> Plane:
    """Sketch plane whose in-plane axes follow SOLIDWORKS conventions.

    Front (+Z): x=+X, y=+Y.  Top (+Y): x=+X, y=-Z.  Right (+X): x=-Z, y=+Y.
    """
    n = vec(normal).normalized()
    if abs(n.dot(Y)) > 0.999:
        yd = -Z if n.dot(Y) > 0 else Z
    else:
        yd = (Y - n * Y.dot(n)).normalized()
    xd = yd.cross(n).normalized()
    return Plane(origin=vec(origin), x_dir=xd, z_dir=n)


STD_PLANES = {
    "Front": plane_for_normal((0, 0, 0), Z),
    "Top": plane_for_normal((0, 0, 0), Y),
    "Right": plane_for_normal((0, 0, 0), X),
}

STD_AXES = {"X": Axis((0, 0, 0), (1, 0, 0)), "Y": Axis((0, 0, 0), (0, 1, 0)), "Z": Axis((0, 0, 0), (0, 0, 1))}


def closest_point(shape: Shape, point) -> tuple[Vector, float]:
    p = vec(point)
    v = BRepBuilderAPI_MakeVertex(gp_Pnt(p.X, p.Y, p.Z)).Vertex()
    d = BRepExtrema_DistShapeShape(v, shape.wrapped)
    if not d.IsDone() or d.NbSolution() == 0:
        return p, float("inf")
    q = d.PointOnShape2(1)
    return Vector(q.X(), q.Y(), q.Z()), d.Value()


def face_normal(face: Face, at=None) -> Vector:
    try:
        if at is not None:
            return face.normal_at(vec(at)).normalized()
        return face.normal_at().normalized()
    except Exception:
        return face.normal_at(face.center()).normalized()


def face_ref(face: Face, body: Shape | None = None) -> dict:
    """Persistent reference: the face's name (openswx/core/naming.py), a point on the face, the normal there, and the
    surface type."""
    from openswx.core.naming import label_of_face
    p, _ = closest_point(face, face.center())
    ref = {"kind": "face", "point": tup(p), "normal": tup(face_normal(face, p)), "type": geom_name(face),
           "area": round(face.area, 6)}
    label = label_of_face(face, body)
    if label:
        ref["label"] = label
    return ref


_EDGE_FACES: dict = {}


def faces_of_edge(shape: Shape, edge: Edge) -> list:
    """The faces of `shape` that an edge bounds, in shape.faces() order. A map from each edge to its faces is
    built once per shape and kept (shapes never change), instead of scanning every face's edges per question."""
    key = (hash(shape), str(shape.wrapped.Location().Transformation().TranslationPart().Coord()))
    hit = _EDGE_FACES.get(key)
    if hit is None or not hit[0].IsSame(shape.wrapped):
        m: dict = {}
        for f in shape.faces():
            for e in f.edges():
                lst = m.setdefault(hash(e), [])
                if not any(x is f for x in lst):
                    lst.append(f)
        if len(_EDGE_FACES) > 16:
            _EDGE_FACES.clear()
        hit = _EDGE_FACES[key] = (shape.wrapped, m)
    return [f for f in hit[1].get(hash(edge), []) if any(edge.is_same(e) for e in f.edges())]


def _adjacent_signature(shape: Shape, edge: Edge) -> list[str]:
    """Describe the faces that meet at an edge (surface type + planar normal); survives most edits."""
    sig = []
    for f in faces_of_edge(shape, edge):
        t = geom_name(f)
        if t == "plane":
            n = face_normal(f)
            t += "(%.3f,%.3f,%.3f)" % (n.X + 0.0, n.Y + 0.0, n.Z + 0.0)
        sig.append(t)
    return sorted(sig)


def edge_ref(edge: Edge, shape: Shape | None = None) -> dict:
    ref = {"kind": "edge", "point": tup(edge.position_at(0.5)), "tangent": tup(edge.tangent_at(0.5)),
           "type": geom_name(edge), "length": round(edge.length, 6)}
    if ref["type"] == "circle":
        ref["radius"] = round(edge.radius, 6)
    if shape is not None:
        ref["adjacent"] = _adjacent_signature(shape, edge)
        from openswx.core.naming import edge_faces
        faces = edge_faces(shape, edge)
        if faces:
            ref["faces"] = faces
    return ref


def resolve_face(shape: Shape, ref: dict, tol: float = 1e-3) -> Face:
    """Exact match first (point lies on the face with the same normal); if the model changed, fall back
    to the nearest face of the same surface type and orientation (handles moved faces after edits). A named
    reference finds its face by name first (the name survives edits that move the face)."""
    p, n = vec(ref["point"]), vec(ref.get("normal", (0, 0, 0)))
    if ref.get("label"):
        from openswx.core.naming import find_face
        hit = find_face(shape, ref["label"], p)
        if hit is not None:
            return hit
    best, best_score, fallback, fb_d = None, float("inf"), None, float("inf")
    for f in shape.faces():
        q, d = closest_point(f, p)
        aligned = n.length == 0 or face_normal(f, q).dot(n) > 0.999
        if d <= max(tol, 1e-2):
            score = d + (0.0 if aligned else 10.0)
            if score < best_score:
                best, best_score = f, score
        same_type = ref.get("type") in (None, geom_name(f))
        if aligned and same_type and d < fb_d:
            fallback, fb_d = f, d
    if best is not None and best_score < 10.0:
        return best
    if fallback is not None:
        return fallback
    raise ValueError(f"face reference {ref['point']} no longer resolves to a face")


def resolve_edge(shape: Shape, ref: dict, tol: float = 1e-2) -> Edge:
    p = vec(ref["point"])
    if ref.get("faces"):  # named: the edge between those two faces
        from openswx.core.naming import find_edge
        hit = find_edge(shape, ref["faces"], p)
        if hit is not None:
            return hit
    t = vec(ref.get("tangent", (0, 0, 0)))
    adj = ref.get("adjacent")
    best, best_d, fallback, fb_score = None, float("inf"), None, float("inf")
    for e in shape.edges():
        q, d = closest_point(e, p)
        if d < best_d:
            best, best_d = e, d
        if ref.get("type") not in (None, geom_name(e)):
            continue
        if t.length > 0 and geom_name(e) == "line" and abs(e.tangent_at(0.5).dot(t)) < 0.999:
            continue
        score = d
        if "radius" in ref and geom_name(e) == "circle":
            score += abs(e.radius - ref["radius"]) * 10
        if score < fb_score and (adj is None or _adjacent_signature(shape, e) == adj):
            fallback, fb_score = e, score
    if best is not None and best_d <= tol and (adj is None or _adjacent_signature(shape, best) == adj):
        return best
    if fallback is not None:
        return fallback
    if best is not None and best_d <= tol:
        return best
    raise ValueError(f"edge reference {ref['point']} no longer resolves to an edge")


def geom_name(s: Shape) -> str:
    g = s.geom_type
    return getattr(g, "name", str(g)).lower()


def face_info(i: int, f: Face) -> dict:
    p, _ = closest_point(f, f.center())
    info = {"id": f"Face{i}", "type": geom_name(f), "point": tup(p), "area": round(f.area, 6)}
    info["normal"] = tup(face_normal(f, p))
    return info


def edge_info(i: int, e: Edge) -> dict:
    info = {"id": f"Edge{i}", "type": geom_name(e), "point": tup(e.position_at(0.5)), "length": round(e.length, 6)}
    if info["type"] == "circle":
        info["radius"] = round(e.radius, 6)
        info["center"] = tup(e.arc_center)
    return info


_TESS_CACHE: dict = {}  # least recently used first: key -> (shape, mesh, how many numbers the mesh holds)
_TESS_NUMBERS = 4_000_000  # the meshes kept, in coordinates and indices together (about 32 bytes each)
_NODES: dict = {}  # id(triangulation) -> (triangulation, its nodes, its triangles), oldest first
_NODES_NUMBERS = 4_000_000  # the most kept, in coordinates and indices together (8 bytes each)
_nodes_held = 0  # how many are kept now
_NODES_MU = threading.Lock()  # for the two above; nothing else is taken while it is held


def tessellate(shape: Shape | None, tol: float = 0.05, ang: float = 0.2) -> dict:
    """Triangles of every face ("Face<i>" in shape.faces() order) and a polyline per edge ("Edge<i>"), as flat
    coordinate lists rounded to 1e-5 mm. Cached per shape (shapes never change; a rebuild makes new ones), so
    showing the same body again costs nothing; callers get their own dicts and lists of them."""
    out = {"faces": [], "edges": []}
    if shape is None:
        return out
    mesh = tessellate_arrays(shape, tol, ang)
    return {"faces": [dict(f, v=f["v"].round(5).ravel().tolist(), t=f["t"].tolist()) for f in mesh["faces"]],
            "edges": [dict(e, p=e["p"].round(5).ravel().tolist()) for e in mesh["edges"]]}


def tessellate_arrays(shape: Shape, tol: float, ang: float) -> dict:
    """Shared local mesh. Keep unrounded coordinate arrays for placement of assembly instances."""
    key = (hash(shape), str(shape.wrapped.Location().Transformation().TranslationPart().Coord()), tol, ang)
    hit = _TESS_CACHE.pop(key, None)
    if hit is None or not hit[0].IsEqual(shape.wrapped):
        made = _tessellate(shape, tol, ang)
        size = sum(f["v"].size + f["t"].size for f in made["faces"]) + sum(e["p"].size for e in made["edges"])
        hit = (shape.wrapped, made, size)
        total = size + sum(h[2] for h in list(_TESS_CACHE.values()))
        for old in list(_TESS_CACHE):  # (by size, not number: an assembly has a mesh for each of its components)
            if total <= _TESS_NUMBERS:
                break
            total -= _TESS_CACHE.pop(old, (None, None, 0))[2]
    _TESS_CACHE[key] = hit
    return hit[1]


def _nodes(poly) -> tuple:
    """A face's triangulation as arrays (nodes, triangles from 0), before its placement. Kept per triangulation: the
    occurrences of a part in an assembly share it, and reading it node by node is most of the work."""
    import numpy as np
    hit = _NODES.get(id(poly))
    if hit is not None and hit[0] is poly:
        return hit[1], hit[2]
    v = np.empty((poly.NbNodes(), 3))
    for k in range(len(v)):
        p = poly.Node(k + 1)
        v[k] = (p.X(), p.Y(), p.Z())
    t = np.empty((poly.NbTriangles(), 3), int)
    for k in range(len(t)):
        t[k] = poly.Triangle(k + 1).Get()
    t -= 1
    global _nodes_held
    with _NODES_MU:  # (by size, not number: one face of an imported part can have a million triangles)
        if id(poly) not in _NODES:
            _nodes_held = (_nodes_held if _NODES else 0) + v.size + t.size
            while _NODES and _nodes_held > _NODES_NUMBERS:
                _, ov, ot = _NODES.pop(next(iter(_NODES)))
                _nodes_held -= ov.size + ot.size
            _NODES[id(poly)] = (poly, v, t)
    return v, t


def _tessellate(shape: Shape, tol: float, ang: float) -> dict:
    import numpy as np
    from nanocct.Bnd import Bnd_Box
    from nanocct.BRep import BRep_Tool
    from nanocct.BRepAdaptor import BRepAdaptor_Curve
    from nanocct.BRepBndLib import BRepBndLib
    from nanocct.BRepMesh import BRepMesh_IncrementalMesh
    from nanocct.BRepTools import BRepTools
    from nanocct.GCPnts import GCPnts_TangentialDeflection
    from nanocct.TopAbs import TopAbs_REVERSED
    from nanocct.TopLoc import TopLoc_Location
    out = {"faces": [], "edges": []}
    # Only a scale for display tolerance is needed. Vertex extents are a lower
    # bound, so curved surfaces keep at least the requested detail. Computing
    # exact spline extrema here can cost more than meshing the entire model.
    box = Bnd_Box()
    for vertex in shape.vertices():
        box.Add(BRep_Tool.Pnt_s(vertex.wrapped))
    if box.IsVoid() or box.SquareExtent() < 1e-12:
        BRepBndLib.AddOptimal_s(shape.wrapped, box, True, False)
    diag = 0.0 if box.IsVoid() else math.sqrt(box.SquareExtent())
    # Retrying a partially meshed import with its old edge discretizations
    # can stall OCCT's polygon splitting. Start those meshes from scratch.
    if not BRepTools.Triangulation_s(shape.wrapped, math.inf):
        BRepTools.Clean_s(shape.wrapped)
    tol = max(tol, diag * 1e-3) if diag > 0 else tol
    # the whole shape in one call (relative deflection, in parallel): meshing face by face re-meshed the
    # shared edges again and again
    BRepMesh_IncrementalMesh(shape.wrapped, tol, True, ang, True)
    for i, f in enumerate(shape.faces()):
        loc = TopLoc_Location()
        poly = BRep_Tool.Triangulation_s(f.wrapped, loc)
        if poly is None:  # (a face the mesher left out: its own call, as before)
            verts, tris = f.tessellate(tol, ang)
            v = np.array([(p.X, p.Y, p.Z) for p in verts], float).reshape(-1, 3)
            t = np.array(tris, int).reshape(-1, 3)
        else:
            v, t = _nodes(poly)
            if not loc.IsIdentity():
                m = loc.Transformation()
                x, y, z = v.T
                v = np.column_stack([m.Value(r, 1) * x + m.Value(r, 2) * y + m.Value(r, 3) * z + m.Value(r, 4)
                                     for r in (1, 2, 3)])
            if f.wrapped.Orientation() == TopAbs_REVERSED:
                t = t[:, [0, 2, 1]]
        out["faces"].append({"id": f"Face{i}", "type": geom_name(f), "v": v,
                             "t": t.ravel().astype(np.uint32)})
    defl = max(diag * 5e-4, 1e-4)
    for i, e in enumerate(shape.edges()):
        if geom_name(e) == "line":
            line = BRepAdaptor_Curve(e.wrapped)
            pts = np.array([line.Value(line.FirstParameter()).XYZ().Coord(), line.Value(line.LastParameter()).XYZ().Coord()])
            if e.wrapped.Orientation() == TopAbs_REVERSED:
                pts = pts[::-1]
        else:  # points spaced by turning angle and sag, not a fixed 48
            try:
                d = GCPnts_TangentialDeflection(BRepAdaptor_Curve(e.wrapped), 0.12, defl, 2)
                pts = np.array([d.Value(k).XYZ().Coord() for k in range(1, d.NbPoints() + 1)])
            except Exception:  # noqa: BLE001 - an edge the sampler cannot take: fixed samples, as before
                pts = None
            if pts is None or len(pts) < 2:
                q = [e.position_at(t / 47) for t in range(48)]
                pts = np.array([(p.X, p.Y, p.Z) for p in q])
        out["edges"].append({"id": f"Edge{i}", "p": pts})
    return out


def near_pairs(shapes: list):
    """The pairs (i, j), i < j, whose bounding boxes meet: the only ones that can have a volume in common. The boxes
    are never smaller than the shapes (OCC's own, with their tolerances)."""
    import numpy as np
    from nanocct.Bnd import Bnd_Box
    from nanocct.BRepBndLib import BRepBndLib
    lo, hi = np.full((len(shapes), 3), np.inf), np.full((len(shapes), 3), -np.inf)
    for i, s in enumerate(shapes):
        box = Bnd_Box()
        BRepBndLib.Add_s(s.wrapped, box, False)  # (from the geometry, not a display mesh, which cuts corners)
        if not box.IsVoid():
            a, b = box.CornerMin(), box.CornerMax()
            lo[i], hi[i] = (a.X(), a.Y(), a.Z()), (b.X(), b.Y(), b.Z())
    for i in range(len(shapes)):
        for j in np.flatnonzero(np.all((lo[i] <= hi[i + 1:]) & (lo[i + 1:] <= hi[i]), axis=1)):
            yield i, i + 1 + int(j)


def angle_deg(a, b) -> float:
    a, b = vec(a).normalized(), vec(b).normalized()
    return math.degrees(math.acos(max(-1.0, min(1.0, a.dot(b)))))


def interior_point(face: Face) -> Vector:
    """A point strictly inside a face (the centroid can fall in a hole): first uv grid sample the face
    classifier accepts, else the centroid."""
    from nanocct.BRepClass import BRepClass_FaceClassifier
    from nanocct.TopAbs import TopAbs_IN
    for k in (2, 4, 8, 16):
        for i in range(1, k):
            for j in range(1, k):
                p = face.position_at(i / k, j / k)
                if BRepClass_FaceClassifier(face.wrapped, gp_Pnt(p.X, p.Y, p.Z), 1e-7).State() == TopAbs_IN:
                    return p
    return face.center()


def defeature_shape(body, max_hole: float | None = None, max_fillet: float | None = None):
    """Remove holes up to max_hole diameter and fillets / rounds up to max_fillet radius (defaults: 10% and 3%
    of the part's size) with OCC's defeaturing; if that fails the body is returned unchanged."""
    from nanocct.BRepAdaptor import BRepAdaptor_Surface
    from nanocct.BRepAlgoAPI import BRepAlgoAPI_Defeaturing
    size = body.bounding_box().diagonal
    max_hole = size * 0.10 if max_hole is None else max_hole
    max_fillet = size * 0.03 if max_fillet is None else max_fillet
    remove = []
    for f in body.faces():
        k = geom_name(f)
        ad = BRepAdaptor_Surface(f.wrapped)
        if k == "cylinder":
            cyl = ad.Cylinder()
            r = cyl.Radius()
            full = ad.LastUParameter() - ad.FirstUParameter() > 6.28
            q = interior_point(f)
            o, dd = cyl.Axis().Location(), cyl.Axis().Direction()
            axis_d = Vector(dd.X(), dd.Y(), dd.Z())
            to_axis = Vector(o.X(), o.Y(), o.Z()) - q
            to_axis = to_axis - axis_d * to_axis.dot(axis_d)
            hole = f.normal_at(q).dot(to_axis) > 0  # the face looks at its own axis: a hole
            if (full and hole and 2 * r <= max_hole) or (not full and r <= max_fillet):
                remove.append(f)
        elif k == "torus" and ad.Torus().MinorRadius() <= max_fillet:
            remove.append(f)
    if not remove:
        return body
    df = BRepAlgoAPI_Defeaturing()
    df.SetShape(body.wrapped)
    for f in remove:
        df.AddFaceToRemove(f.wrapped)
    df.SetRunParallel(False)
    df.Build()
    if not df.IsDone():
        return body
    return Shape.cast(df.Shape())
