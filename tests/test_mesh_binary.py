"""The binary mesh document: /api/mesh.bin carries exactly the mesh of /api/mesh, with typed-array buffers."""
import json
import math
import struct

import pytest
from fastapi.testclient import TestClient

from openswx import session as S
from openswx.server.mesh_binary import MAGIC, VERSION, decode_mesh, encode_mesh
from openswx.server.web_server import create_app


def _part():
    """A part with fillets, a cut hole, sketches, reference geometry and a coloured face."""
    S.new_part("BinaryMesh")
    sk = S.create_sketch("Top")["sketch"]
    S.sketch_rectangle(sk, [0, 0], [80, 50])
    S.extrude(sk, 20)
    S.fillet(6, edges=["Edge0"])
    hole = S.create_sketch("Front")["sketch"]
    S.sketch_circle(hole, [40, 10], 7)
    S.cut_extrude(hole, end_condition="ThroughAll")
    S.reference_axis(planes=["Front", "Top"])
    S.reference_point(coords=[5, 5, 5])
    S.coordinate_system(origin=[0, 0, 0], x_axis=[1, 0, 0], y_axis=[0, 1, 0])
    S.curve_through_points([[0, 0, 25], [20, 10, 25], [40, 0, 25]])
    S.set_appearance("#ff8800", "face", face="Face0")
    return S.get_mesh()


def _same(decoded, original, where="mesh"):
    if isinstance(original, list):
        assert isinstance(decoded, list), where
        assert len(decoded) == len(original), f"{where}: {len(decoded)} != {len(original)}"
        for i, (a, b) in enumerate(zip(decoded, original)):
            _same(a, b, f"{where}[{i}]")
    elif isinstance(original, dict):
        assert isinstance(decoded, dict) and set(decoded) == set(original), where
        for key in original:
            _same(decoded[key], original[key], f"{where}.{key}")
    elif isinstance(original, str) or original is None or isinstance(original, bool):
        assert decoded == original, where
    else:  # a number: positions are float32, indices stay exact
        assert isinstance(decoded, (int, float)), where
        assert math.isclose(decoded, original, rel_tol=1e-6, abs_tol=1e-4), f"{where}: {decoded} != {original}"


def test_binary_document_matches_get_mesh():
    mesh = _part()
    assert mesh["faces"] and mesh["edges"] and len(mesh["sketches"]) >= 2 and mesh["planes"]
    assert any(f.get("color") for f in mesh["faces"]) and any(r["kind"] == "curve" for r in mesh["refs"])

    data = encode_mesh(mesh)
    assert data[:8] == MAGIC and struct.unpack_from("<I", data, 8)[0] == VERSION
    back = decode_mesh(data)
    _same(back, mesh)

    header_length = struct.unpack_from("<I", data, 12)[0]
    header = json.loads(data[16:16 + header_length])
    assert header["buf"] and set(back) == set(mesh)


def test_a_damaged_document_is_rejected():
    with pytest.raises(ValueError):
        decode_mesh(b"this is not a mesh document, just some bytes")
    S.new_part("Empty")
    data = bytearray(encode_mesh(S.get_mesh()))
    data[8:12] = struct.pack("<I", 99)
    with pytest.raises(ValueError, match="version"):
        decode_mesh(bytes(data))


def test_mesh_bin_route_serves_the_same_mesh():
    with TestClient(create_app(mount_mcp=False, token=None), base_url="http://127.0.0.1:8765") as c:
        json_mesh = _part()
        r = c.get("/api/mesh.bin")
        assert r.status_code == 200 and r.headers["content-type"] == "application/octet-stream"
        assert r.content[:8] == MAGIC
        _same(decode_mesh(r.content), json_mesh)
        # the existing JSON route is unchanged, and both are gzipped on the wire
        assert c.get("/api/mesh").json()["faces"]
        assert r.headers.get("content-encoding") == "gzip"
        assert c.get("/api/mesh", headers={"Accept-Encoding": "gzip"}).headers.get("content-encoding") == "gzip"


def test_mesh_bin_route_carries_assembly_faces():
    _part()
    part = S.get_model()["name"]
    S.new_assembly("BinaryAsm")
    S.insert_component(part)
    S.insert_component(part, position=[100, 0, 0])
    with TestClient(create_app(mount_mcp=False, token=None), base_url="http://127.0.0.1:8765") as c:
        back = decode_mesh(c.get("/api/mesh.bin").content)
        _same(back, c.get("/api/mesh").json())
        assert {f["component"] for f in back["faces"]} == {f"{part}-1", f"{part}-2"}
        assert all("/" in f["id"] for f in back["faces"])


def test_assembly_frame_reused_across_tabs_until_linked_part_or_pose_changes(monkeypatch):
    from openswx.server.web_server import _viewport_mesh
    S.new_part("Block")
    sk = S.create_sketch("Top")["sketch"]
    S.sketch_rectangle(sk, [0, 0], [10, 10])
    feature = S.extrude(sk, 5)["feature"]
    S.new_assembly("Cached")
    S.insert_component("Block", fixed=False)
    asm = S.APP.asm
    original = asm.mesh
    calls = []

    def counted(**kwargs):
        calls.append(1)
        return original(**kwargs)

    monkeypatch.setattr(asm, "mesh", counted)
    frame = _viewport_mesh()
    S.activate_document("Block")
    S.activate_document("Cached")
    assert _viewport_mesh() == frame and len(calls) == 1
    S.activate_document("Block")
    S.edit_feature(feature, {"depth": 8})
    S.activate_document("Cached")
    changed = _viewport_mesh()
    assert changed != frame and len(calls) == 2
    S.move_component("Block-1", position=[30, 0, 0])
    moved = decode_mesh(_viewport_mesh())
    assert len(calls) == 3
    assert min(x for f in moved["faces"] for x in f["v"][::3]) == pytest.approx(30)


def test_embedded_assembly_reopens_from_disk_and_invalidates(tmp_path, monkeypatch):
    from build123d import Box
    from openswx.core.features import encode_shape
    from openswx.server.web_server import _viewport_mesh

    folder = tmp_path / "cache"
    monkeypatch.setenv("OPENSWX_CACHE", str(folder))
    S.new_part("Block")
    S.APP.doc.add_feature("import", {"brep": encode_shape(Box(10, 20, 5))}, name="Imported1")
    S.new_assembly("Pair")
    S.insert_component("Block")
    S.insert_component("Block", position=[50, 0, 0], rotation_deg=[0, 0, 90])
    data = S.APP.asm.to_dict()
    for c in data["components"]:
        c["link"] = None
    path = tmp_path / "Pair.oswasm"
    path.write_text(json.dumps(data))

    def reopen():
        S.call("close_document", {"name": "Pair"})
        model = S.call("open_part", {"path": str(path), "include_volume": False})
        assert "volume_mm3" not in model and "bodies" not in model
        return S.APP.asm

    first = reopen()
    frame = _viewport_mesh()
    mesh = decode_mesh(frame)
    _same(mesh, S.get_mesh())
    assert len(mesh["faces"]) == 12 and len(mesh["edges"]) == 24
    assert max(x for f in mesh["faces"] for x in f["v"][::3]) == pytest.approx(60)
    assert first.components[0].doc().body is first.components[1].doc().body
    assert S.get_model()["volume_mm3"] == pytest.approx(2 * 10 * 20 * 5)

    warm = reopen()
    assert _viewport_mesh() == frame and all(c._doc is None for c in warm.components)
    S.call("open_component", {"component": "Block-1", "include_volume": False})
    S.call("activate_document", {"name": "Pair", "include_volume": False})
    assert _viewport_mesh() == frame and warm.components[1]._doc is None
    assert S.get_model()["volume_mm3"] == pytest.approx(2000)
    warm.components[0].doc().edit_feature("Imported1", {"brep": encode_shape(Box(10, 20, 12))})
    assert S.get_model()["volume_mm3"] == pytest.approx(10 * 20 * (5 + 12))
    edited = decode_mesh(_viewport_mesh())
    assert max(z for f in edited["faces"] for z in f["v"][2::3]) == pytest.approx(6)
    assert warm.components[1].doc().body.volume == pytest.approx(1000)

    entry, = folder.glob("assembly-mesh-*.bin")
    entry.write_bytes(frame[:100])
    repaired = reopen()
    assert _viewport_mesh() == frame and entry.stat().st_size > len(frame)
    repaired.components[1].x[3] = 70
    moved = decode_mesh(_viewport_mesh())
    assert max(x for f in moved["faces"] for x in f["v"][::3]) == pytest.approx(80)

    data["components"][0]["part"]["features"][0]["params"]["brep"] = encode_shape(Box(10, 20, 8))
    path.write_text(json.dumps(data))
    reopen()
    replaced = decode_mesh(_viewport_mesh())
    assert max(z for f in replaced["faces"] for z in f["v"][2::3]) == pytest.approx(4)


def test_parallel_mesh_keeps_occurrences_and_matches_serial_placement(tmp_path, monkeypatch):
    import os
    from build123d import Box
    from openswx.core import assembly
    from openswx.core.features import encode_shape
    from openswx.server.web_server import _viewport_mesh

    monkeypatch.setenv("OPENSWX_CACHE", str(tmp_path / "cache"))
    monkeypatch.setattr(assembly, "_PARALLEL_MIN_PARTS", 2)
    monkeypatch.setattr(assembly, "_PARALLEL_MIN_BYTES", 1)
    monkeypatch.setattr(os, "cpu_count", lambda: 4)
    S.new_assembly("Pair")
    asm = S.APP.asm
    for name, height in (("Tall", 10), ("Short", 4)):
        part = assembly.PartDocument(name)
        part.add_feature("import", {"brep": encode_shape(Box(2, 3, height))})
        asm.insert(part, None, [height, 0, 0], [0, 0, 0], True)
    data = asm.to_dict()
    data["components"].append({**data["components"][0], "name": "Copy", "x": [0, 0, 0, 20, 0, 0]})
    path = tmp_path / "Pair.oswasm"
    path.write_text(json.dumps(data))
    S.close_document("Pair")
    S.call("open_part", {"path": str(path), "include_volume": False})
    mesh = decode_mesh(_viewport_mesh())
    assert len(mesh["faces"]) == 18
    assert all(c._doc is None for c in S.APP.asm.components)
    assert max(x for f in mesh["faces"] for x in f["v"][::3]) == pytest.approx(21)
    assert max(z for f in mesh["faces"] for z in f["v"][2::3]) == pytest.approx(5)
    _same(mesh, S.get_mesh())


def test_binary_payload_is_smaller_than_json():
    mesh = _part()
    raw = json.dumps(mesh, separators=(",", ":")).encode("utf-8")
    binary = encode_mesh(mesh)
    assert len(binary) < len(raw)


def test_only_triangle_data_travels_as_buffers():
    """Edge polylines and sketch geometry stay JSON number lists at full precision: the UI sends a picked vertex
    (edges[].p) back as a command argument and flattens sketch points (entities[].p) for the extrude handle, which
    a typed array breaks (it serialises as {"0": .., "1": ..} and does not flatten). Only the triangle data of
    faces, surfaces and context goes in buffers."""
    _part()
    sk = S.create_sketch("Top")["sketch"]
    S.sketch_circle(sk, [12.3, 4.56], 7.89)
    S.sketch_arc(sk, [0, 0], [10.1, 0], [0, 10.1]) if hasattr(S, "sketch_arc") else None
    mesh = S.get_mesh()
    assert any(len(e["p"]) >= 8 for e in mesh["edges"])
    assert any(len(e["p"]) >= 8 for s in mesh["sketches"] for e in s["entities"] if "p" in e)
    data = encode_mesh(mesh)
    header = json.loads(data[16:16 + struct.unpack_from("<I", data, 12)[0]])

    def buffers(value, path):
        if isinstance(value, dict):
            if set(value) == {"$buf"}:
                yield path
            for k, v in value.items():
                yield from buffers(v, f"{path}.{k}")
        elif isinstance(value, list):
            for v in value:
                yield from buffers(v, f"{path}[]")
    packed = set(buffers(header["mesh"], "mesh"))
    assert packed and packed <= {"mesh.faces[].v", "mesh.faces[].t", "mesh.surfaces[].v", "mesh.surfaces[].t",
                                 "mesh.context[].v", "mesh.context[].t"}, packed
    back = decode_mesh(data)
    assert back["edges"] == mesh["edges"] and back["sketches"] == mesh["sketches"]  # (exactly: no float32 rounding)
