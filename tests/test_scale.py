"""Large assemblies stay workable: one change costs the work of what it changed, not of the whole assembly. The tests
count work (mate evaluations, meshes, volume integrals, feature builds, booleans) instead of timing it, and check
that each shortcut gives what the slow way gives."""

import inspect
import math

import numpy as np
import pytest
from build123d import Box, Pos
from scipy.spatial.transform import Rotation

from openswx import session as S
from openswx.core import assembly as asm_mod
from openswx.core import features, geom
from openswx.core.assembly import AssemblyDocument, Component

SIZES = {"Plate": (30, 20, 6), "Block": (14, 12, 9), "Bar": (18, 10, 4)}  # x, z, thickness (y) in mm


def part(name: str) -> None:
    w, h, d = SIZES[name]
    S.new_part(name)
    sk = S.create_sketch("Top")["sketch"]
    S.sketch_rectangle(sk, [0, 0], [w, h])
    S.extrude(sk, d)
    hole = S.create_sketch("Top")["sketch"]
    S.sketch_circle(hole, [6, 5], 2)
    S.cut_extrude(hole, end_condition="ThroughAllBoth")


def volume(name: str) -> float:
    w, h, d = SIZES[name]
    return (w * h - math.pi * 4) * d


def assembly(n: int, name: str = "Big", turned: bool = True) -> AssemblyDocument:
    """n components of three parts on a grid, 50 mm apart (none touch); every fourth one is turned (turned=False:
    none)."""
    for p in SIZES:
        if p not in S.APP.documents:
            part(p)
    S.new_assembly(name)
    for i in range(n):
        S.insert_component(list(SIZES)[i % 3], position=[50 * (i % 8), 0, 50 * (i // 8)],
                           rotation_deg=[10, 20, 30] if turned and i % 4 == 3 else None)
    return S.APP.asm


def face(asm: AssemblyDocument, component: str, normal) -> str:
    """The id of a component's planar face with this normal in the part's own coordinates."""
    for i, f in enumerate(asm._local_body(asm.component(component)).faces()):
        n = geom.face_normal(f)
        if geom.geom_name(f) == "plane" and np.allclose((n.X, n.Y, n.Z), normal, atol=1e-6):
            return f"{component}/Face{i}"
    raise AssertionError(f"no face {normal} on {component}")


def mated(asm: AssemblyDocument) -> None:
    """Two mates between unturned free components (Block-1, Bar-1) and the fixed Plate-1."""
    S.add_mate("distance", face(asm, "Plate-1", (0, 1, 0)), face(asm, "Block-1", (0, -1, 0)), value=7)
    S.add_mate("coincident", face(asm, "Plate-1", (1, 0, 0)), face(asm, "Bar-1", (-1, 0, 0)))


@pytest.fixture
def count(monkeypatch):
    """count(module, name) -> a list that grows by one entry (the arguments) for each call of it."""
    def watch(owner, name):
        calls, real = [], getattr(owner, name)

        def counted(*args, **kwargs):
            calls.append(args)
            return real(*args, **kwargs)
        monkeypatch.setattr(owner, name, staticmethod(counted) if isinstance(inspect.getattr_static(owner, name), staticmethod) else counted)
        return calls
    return watch


# --- solving mates

def test_solving_does_not_grow_with_components_without_mates(count):
    per = {}
    for n in (8, 32):
        asm = assembly(n, f"Asm{n}")
        mated(asm)
        steps, calls = count(asm_mod._Equations, "jacobian"), count(asm_mod, "_mate_residual")
        S.move_component("Block-1", position=[60, 3, 4])
        per[n] = len(calls) / len(steps)  # (how many steps a solve takes differs between platforms)
        assert asm.status["state"] == "under_defined" and not asm.status["failing"]
        assert asm.component("Block-1").x[4] == pytest.approx(6 + 7, abs=1e-6)  # the gap over the 6 mm plate
    assert per[32] < 2 * per[8], per  # (every mate for every number of every component: four times as many)


@pytest.mark.parametrize("turns", [0, 1, 2, -1, 28])
def test_freedom_does_not_depend_on_full_turns(turns):
    """A turn more or less is the same orientation: a planar face mate leaves two slides and one rotation."""
    asm = assembly(3, turned=False)
    mated(asm)
    c = asm.component("Bar-1")
    axis = np.array([0.6, 0.0, 0.8])
    assert Rotation.from_rotvec(c.x[:3]).magnitude() < 1e-6
    c.x[:3] = 2 * math.pi * turns * axis
    free, idx, x, ents, _comp_x, eq = asm._mate_system({}, {})
    status = asm._mate_status(x, free, idx, ents, eq)
    assert status["dof"] == {"Block-1": 3, "Bar-1": 3} and not status["failing"]


def test_solving_grows_in_step_with_the_mates(count):
    """Pairs of components mated to each other only: twice the pairs is about twice the evaluations per derivative."""
    per = {}
    for pairs in (4, 12):
        asm = assembly(2 * pairs, f"Pairs{pairs}")
        flat = [c for c in asm.components]
        for c in flat:
            c.x[:3], c.fixed = 0.0, False
        for a, b in zip(flat[::2], flat[1::2]):
            asm.mates.append({"id": a.name, "name": f"Mate {a.name}", "type": "coincident", "value": None, "aligned": True,
                              "a": asm.face_ref_for(face(asm, a.name, (0, 1, 0))), "b": asm.face_ref_for(face(asm, b.name, (0, 1, 0)))})
        _free, _idx, x0, _ents, _comp_x, residuals = asm._mate_system({}, {})
        calls = count(asm_mod, "_mate_residual")
        residuals.jacobian(x0)
        per[pairs] = len(calls)
    assert per[12] < 4 * per[4], per  # (three times the pairs; every mate for every component would be nine times)


def test_mate_derivative_and_freedom_match_the_full_evaluation():
    """Against SciPy's own differences, and against one decomposition of the whole system."""
    from scipy.optimize._numdiff import approx_derivative
    asm = assembly(9)
    mated(asm)
    S.add_mate("parallel", face(asm, "Plate-2", (1, 0, 0)), face(asm, "Bar-2", (1, 0, 0)))
    S.add_mate("lock", "Block-3", "Bar-3")
    hold = {"Block-1": asm.component("Block-1").x[:3].copy()}
    pose = {"Bar-1": asm.component("Bar-1").x.copy()}
    free, _idx, x0, _ents, _comp_x, residuals = asm._mate_system(hold, pose)
    x0 = x0 + np.random.default_rng(1).uniform(-0.2, 0.2, len(x0))
    J = residuals.jacobian(x0)
    slow = approx_derivative(lambda X: residuals(X)[0], x0, method="2-point")
    assert J.shape == slow.shape == (len(residuals(x0)[0]), 6 * len(free))
    np.testing.assert_allclose(J, slow, atol=1e-5)

    for c in asm.components:  # (as the solver may leave them: see test_freedom_does_not_depend_on_full_turns)
        c.x[:3] = Rotation.from_rotvec(c.x[:3]).as_rotvec()
    free, idx, x, ents, _comp_x, eq = asm._mate_system({}, {})
    base = eq(x)[0]
    full = np.column_stack([(eq(x + 1e-7 * e)[0] - base) / 1e-7 for e in np.eye(len(x))])
    _u, s, vt = np.linalg.svd(full)
    null = vt[int((s > 1e-6 * max(1.0, s[0])).sum()):]
    want = {c.name: int(np.linalg.matrix_rank(null[:, 6 * i:6 * i + 6], tol=1e-6)) for i, c in enumerate(free)}
    assert asm._mate_status(x, free, idx, ents, eq)["dof"] == want
    # by hand: a planar face mate leaves 3 freedoms, a component without mates 6
    assert (want["Block-1"], want["Bar-1"], want["Block-2"]) == (3, 3, 6)


def test_mated_faces_are_found_once_however_many_mates(count):
    asm = assembly(6)
    refs = [asm.face_ref_for(f"{c.name}/Face{i}") for c in asm.components for i in range(6)]
    mates = [(a, b) for i, a in enumerate(refs) for b in refs[i + 1:]][:300]
    for k, (a, b) in enumerate(mates):  # (told apart by their values, as references of different faces are)
        asm.mates.append({"id": str(k), "name": f"M{k}", "type": "parallel", "value": None, "aligned": True,
                          "a": {**a, "k": k}, "b": {**b, "k": k}})
    asm._mate_system({}, {})
    calls = count(asm_mod, "resolve_face")
    asm._mate_system({}, {})
    assert not calls


# --- the display mesh, volume and mass

def fresh(asm: AssemblyDocument) -> dict:
    """The mesh with nothing kept from before, each component's body placed anew."""
    geom._TESS_CACHE.clear()
    geom._NODES.clear()
    asm.__dict__.pop("_placed", None)
    return asm.mesh()


def same_mesh(a: dict, b: dict) -> None:
    """The same faces and edges in the same places. (Which triangles fill a face is the kernel's choice: it meshes a
    part again when a turned copy asks for another tolerance.)"""
    for kind in ("faces", "edges"):
        assert [x["id"] for x in a[kind]] == [x["id"] for x in b[kind]]
    for x, y in zip(a["edges"], b["edges"]):
        np.testing.assert_allclose(x["p"], y["p"], atol=1.1e-5, err_msg=x["id"])  # (rounded to 1e-5)
    for x, y in zip(a["faces"], b["faces"]):
        (box_a, area_a), (box_b, area_b) = extent(x), extent(y)
        np.testing.assert_allclose(box_a, box_b, atol=0.05, err_msg=x["id"])  # (a round edge: within the tolerance)
        assert area_a == pytest.approx(area_b, rel=0.02), x["id"]


def extent(f: dict) -> tuple:
    v, t = np.reshape(f["v"], (-1, 3)), np.reshape(f["t"], (-1, 3))
    return [v.min(axis=0), v.max(axis=0)], np.linalg.norm(np.cross(v[t[:, 1]] - v[t[:, 0]], v[t[:, 2]] - v[t[:, 0]]), axis=1).sum() / 2


def test_moving_one_component_reuses_its_local_mesh(count):
    asm = assembly(24)
    S.get_mesh()
    calls = count(geom, "_tessellate")
    S.get_mesh()
    assert len(calls) == 0
    S.move_component("Bar-3", position=[5, 80, 5], rotation_deg=[0, 0, 40])
    moved = S.get_mesh()
    assert not calls  # a rigid placement only transforms the local coordinates
    vertices = [f["v"] for f in moved["faces"] if f["component"] == "Bar-3"]
    assert min(min(v[1::3]) for v in vertices) == pytest.approx(80)
    # The Top sketch spans negative Z and the rotation about Z preserves it.
    assert min(min(v[2::3]) for v in vertices) == pytest.approx(5 - SIZES["Bar"][1])
    assert max(max(v[2::3]) for v in vertices) == pytest.approx(5)
    S.undo()  # (new component objects, the same bodies)
    S.get_mesh()
    assert len(calls) <= 2
    S.redo()
    same_mesh(S.get_mesh(), moved)
    same_mesh(moved, fresh(asm))


def test_occurrences_share_the_read_triangulation():
    from nanocct.BRep import BRep_Tool
    from nanocct.TopLoc import TopLoc_Location
    straight = assembly(12, "Straight", turned=False)
    fresh(straight)
    assert len(geom._NODES) == 3 * 7  # three parts of seven faces (six and a hole), not twelve components
    read = {k: v for k, (_, v, _) in geom._NODES.items()}
    geom._TESS_CACHE.clear()
    straight.mesh()
    assert all(geom._NODES[k][1] is v for k, v in read.items())  # (nothing was read a second time)
    asm = assembly(12, "Turned")
    geom._TESS_CACHE.clear()
    for _, shape in asm.world_shapes():  # each node where the kernel places it
        got = geom.tessellate(shape)["faces"]
        for f, m in zip(shape.faces(), got):
            loc = TopLoc_Location()
            poly = BRep_Tool.Triangulation_s(f.wrapped, loc)
            want = [poly.Node(k + 1).Transformed(loc.Transformation()) for k in range(poly.NbNodes())]
            np.testing.assert_allclose(np.reshape(m["v"], (-1, 3)), [(p.X(), p.Y(), p.Z()) for p in want], atol=1.1e-5)


def test_kept_meshes_are_bounded(monkeypatch):
    monkeypatch.setattr(geom, "_TESS_NUMBERS", 1000)
    geom._TESS_CACHE.clear()
    shapes = [Pos(i, 0, 0) * Box(1, 2, 3) for i in range(30)]
    for s in shapes:
        geom.tessellate(s)
    held = sum(size for _, _, size in geom._TESS_CACHE.values())
    assert 0 < held <= 1000 and len(geom._TESS_CACHE) < 30
    last = max(v for f in geom.tessellate(shapes[-1])["faces"] for v in f["v"][::3])
    assert last == pytest.approx(29.5)  # (still the right one after others were dropped)


def test_kept_triangulations_are_bounded(monkeypatch):
    """By size: one face of an imported part can have a million triangles."""
    monkeypatch.setattr(geom, "_NODES_NUMBERS", 500)
    geom._TESS_CACHE.clear()
    geom._NODES.clear()
    for i in range(30):
        got = geom.tessellate(Box(1 + i, 2, 3))["faces"]
        held = sum(v.size + t.size for _, v, t in geom._NODES.values())
        assert 0 < held <= 500 and held == geom._nodes_held
        assert max(x for f in got for x in f["v"][::3]) == pytest.approx((1 + i) / 2)


def test_assembled_shapes_are_kept_beside_the_exploded_ones():
    """An exploded view, an envelope and an edit each change what they should and nothing else."""
    asm = assembly(6, turned=False)
    placed = asm.assembled_shapes()
    S.explode_step(["Block-1"], [0, 1, 0], 40)
    assert all(a[1] is b[1] for a, b in zip(placed, asm.assembled_shapes()))
    on_screen = {c.name: s.center() for c, s in asm.world_shapes()}
    assert any((on_screen[c.name] - s.center()).length > 1 for c, s in placed)
    want = 2 * sum(volume(p) for p in SIZES)
    assert asm.assembled_body.volume == pytest.approx(want, rel=1e-6)
    S.set_envelope("Bar-1", True)
    assert "Bar-1" not in [c.name for c, _ in asm.assembled_shapes()] and len(asm.world_shapes()) == 6
    assert S.get_model()["volume_mm3"] == pytest.approx(want - volume("Bar"), rel=1e-6)
    assert asm.assembled_body.volume == pytest.approx(want - volume("Bar"), rel=1e-6)


def test_summary_integrates_each_part_once(monkeypatch):
    from nanocct import BRepGProp as module
    real, calls = module.BRepGProp, []

    class Counted:
        @staticmethod
        def VolumeProperties_s(*args):
            calls.append(args)
            return real.VolumeProperties_s(*args)

    asm = assembly(12)
    monkeypatch.setattr(module, "BRepGProp", Counted)
    asm.__dict__.pop("_volumes", None)
    asm.__dict__.pop("_mp_cache", None)
    want = 4 * sum(volume(p) for p in SIZES)
    assert S.get_model()["volume_mm3"] == pytest.approx(want, rel=1e-6) and len(calls) == 3
    calls.clear()
    out = S.move_component("Bar-2", position=[1, 90, 2])
    assert out["volume_mm3"] == pytest.approx(want, rel=1e-6) and out["bodies"] == 12 and not calls
    S.activate_document("Bar")
    S.edit_feature("Boss-Extrude1", {"depth": 8.0})  # (twice as thick: all four bars follow)
    S.activate_document("Big")
    assert S.get_model()["volume_mm3"] == pytest.approx(want + 4 * volume("Bar"), rel=1e-6)


def test_subassemblies_and_mirrored_copies_are_not_made_again():
    """A nested assembly and an opposite-hand copy keep their body, so the packed display mesh is kept over a tab
    switch, and an edit inside them is still shown."""
    assembly(4, "Sub")
    S.new_assembly("Top")
    S.insert_component("Sub")
    S.insert_component("Sub", position=[0, 300, 0])
    S.insert_component("Plate", position=[500, 0, 0])
    S.mirror_components(["Plate-1"], "Right")
    asm = S.APP.asm
    key = asm.mesh_key()
    assert key is not None and asm.mesh_key() == key
    before = S.get_mesh()
    same_mesh(before, fresh(asm))
    assert min(x for f in before["faces"] if f["component"] == "Plate-2" for x in f["v"][::3]) == pytest.approx(-530)
    one = 2 * volume("Plate") + volume("Block") + volume("Bar")  # (Sub: Plate, Block, Bar, Plate)
    assert asm.mass_properties()["volume"] == pytest.approx(2 * one + 2 * volume("Plate"), rel=1e-6)
    S.activate_document("Plate")
    S.edit_feature("Boss-Extrude1", {"depth": 12.0})
    S.activate_document("Top")
    assert asm.mesh_key() != key
    assert asm.mass_properties()["volume"] == pytest.approx(2 * one + 8 * volume("Plate"), rel=1e-6)
    after = S.get_mesh()
    top = [max(f["v"][1::3]) for f in after["faces"] if f["component"] == "Plate-1"]
    assert max(top) == pytest.approx(12)


# --- opening, undoing, interference

def test_opening_builds_each_part_once(tmp_path, monkeypatch):
    built = []
    real = features.BUILDERS["extrude"]
    monkeypatch.setitem(features.BUILDERS, "extrude", lambda *a: (built.append(a[2]), real(*a))[1])
    assembly(12)
    path = str(tmp_path / "Big.oswasm")
    S.save_part(path)
    S.APP.documents.clear()
    S.APP.active = None
    built.clear()
    model = S.open_part(path)
    S.get_mesh()
    assert len(model["components"]) == 12 and len(built) == 3  # (three parts, twelve components)
    asm = S.APP.asm
    docs = [c.doc(asm.live_docs) for c in asm.components]
    assert len({id(d) for d in docs}) == 12  # (a document each: editing one leaves the others)
    docs[0].edit_feature("Boss-Extrude1", {"depth": 60.0})
    assert docs[0].body.volume == pytest.approx(10 * volume("Plate"), rel=1e-6)
    assert docs[3].body.volume == pytest.approx(volume("Plate"), rel=1e-6)
    docs[3].rebuild()
    assert docs[3].body.volume == pytest.approx(volume("Plate"), rel=1e-6)


def test_a_part_that_reads_a_file_is_not_shared():
    p = {"name": "X", "features": [{"type": "insert_part", "name": "Part1", "params": {"path": "x.oswprt"}}]}
    a, b = asm_mod.PartDocument("X"), asm_mod.PartDocument("X")
    a._rb_cache = {"made": 1}
    asm_mod._share_rebuild(a, p)
    asm_mod._share_rebuild(b, p)
    assert not b.__dict__.get("_rb_cache")


def test_interference_tries_only_pairs_that_can_touch(monkeypatch):
    S.new_part("Cube")
    sk = S.create_sketch("Top")["sketch"]
    S.sketch_rectangle(sk, [0, 0], [10, 10])  # x 0..10, y 0..10, z -10..0
    S.extrude(sk, 10)
    S.new_assembly("Row")
    at = [(30 * i, 0, 0) for i in range(12)] + [(4, 5, 0), (37, 0, 8), (70, 0, 0)]  # the last one touches a face only
    for p in at:
        S.insert_component("Cube", position=list(p))
    kind, calls = type(S.APP.asm.world_shapes()[0][1]), []
    real = kind.intersect
    monkeypatch.setattr(kind, "intersect", lambda self, *a, **k: (calls.append(1), real(self, *a, **k))[1])
    want = {}
    for i, p in enumerate(at):
        for j in range(i + 1, len(at)):
            v = math.prod(max(0.0, 10 - abs(a - b)) for a, b in zip(p, at[j]))
            if v:
                want[(f"Cube-{i + 1}", f"Cube-{j + 1}")] = v
    got = {(h["a"], h["b"]): h["volume"] for h in S.check_interference()["interferences"]}
    assert len(want) == 2 and len(calls) <= 4  # (of 105 pairs)
    assert got.keys() == want.keys()
    assert all(got[k] == pytest.approx(want[k], rel=1e-6) for k in want)


def test_component_cuts_are_kept_for_every_component(count):
    """An assembly cut through many components is made once for each, not again on every use."""
    asm = assembly(4)
    p = S.APP.documents["Block"]
    asm.components += [Component(f"Block-{i}", p.to_dict(), "Block", [0, 0, 0, 0, 20 * i, 200], False) for i in range(10, 80)]
    asm.add_cut("hole", position=[2, 0, 199], direction=[0, 1, 0], diameter=1)
    first = [s for _, s in asm.world_shapes()]
    calls = count(asm_mod, "_cut_tool")
    again = [s for _, s in asm.world_shapes()]
    assert not calls and all(a is b for a, b in zip(first, again))
