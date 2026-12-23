"""An assembly's parts in their own files: saving an assembly writes each part beside it as a .oswprt, the
assembly refers to them, and opening it reads them back (with the stored copy when one is missing). Volumes
are checked against the boxes and cylinders the parts are made of."""
import json
import math
from pathlib import Path

import pytest

from openswx import session as S


def _plate(name="Plate", depth=5.0):
    S.new_part(name)
    sk = S.create_sketch("Front")["sketch"]
    S.sketch_rectangle(sk, [0, 0], [40, 20])
    S.extrude(sk, depth=depth)


def _pin(name="Pin"):
    S.new_part(name)
    sk = S.create_sketch("Front")["sketch"]
    S.sketch_circle(sk, [0, 0], 3)
    S.extrude(sk, depth=15)


def _extrude():
    return next(f["name"] for f in S.get_model()["features"] if f["type"] == "extrude")


PIN = math.pi * 3 ** 2 * 15


def _close_all():
    for name in list(S.APP.documents):
        S.close_document(name)


def _assembly(folder: Path, name="Asm") -> str:
    _plate()
    _pin()
    S.new_assembly(name)
    S.insert_component("Plate")
    S.insert_component("Pin", position=[10, 10, 5])
    return S.save_part(str(folder / f"{name}.oswasm"))["saved"]


def test_open_nested_component_in_a_separate_tab(tmp_path):
    _close_all()
    _plate()
    S.new_assembly("Fixture")
    S.insert_component("Plate", position=[100, 0, 0])
    asm = S.APP.asm
    c = asm.components[0]
    c.name, c.link = "Frame-1/Rail-2/Plate-1", None
    path = S.save_part(str(tmp_path / "Fixture.oswasm"))["saved"]
    _close_all()
    S.open_part(path)
    asm = S.APP.asm
    before = json.dumps(asm.to_dict(), sort_keys=True)
    part = S.call("open_component", {"component": c.name})
    assert part["volume_mm3"] == pytest.approx(40 * 20 * 5)
    assert part["path"] is None and "context" not in S.get_mesh()
    assert S.get_mass_properties()["bounding_box"]["max"][0] == pytest.approx(40.)
    S.edit_feature(_extrude(), {"depth": 10})
    S.activate_document("Fixture")
    assert not asm.dirty and json.dumps(asm.to_dict(), sort_keys=True) == before
    assert S.get_mass_properties()["volume"] == pytest.approx(40 * 20 * 5)
    reopened = S.call("open_component", {"component": c.name})
    assert reopened["name"] == part["name"] and reopened["volume_mm3"] == pytest.approx(40 * 20 * 10)
    assert len(S.list_documents()["documents"]) == 2


def test_open_component_reuses_linked_part():
    _close_all()
    _pin()
    S.new_assembly("Fixture")
    S.insert_component("Pin")
    part = S.call("open_component", {"component": "Pin-1"})
    assert part["name"] == "Pin" and S.APP.active == "Pin"
    assert len(S.list_documents()["documents"]) == 2


def _component(name):
    return next(c for c in S.APP.documents["Asm"].components if c.name == name)


def test_open_component_opens_the_parts_own_file_and_the_assembly_follows_it(tmp_path):
    _close_all()
    path = _assembly(tmp_path)
    _close_all()
    S.open_part(path)
    part = S.call("open_component", {"component": "Plate-1"})
    assert part["name"] == "Plate" and Path(part["path"]).samefile(tmp_path / "Plate.oswprt")
    S.edit_feature(_extrude(), {"depth": 10})
    S.activate_document("Asm")
    assert not S.APP.asm.dirty
    assert S.get_model()["volume_mm3"] == pytest.approx(40 * 20 * 10 + PIN)
    assert S.call("open_component", {"component": "Plate-1"})["name"] == "Plate"
    assert len(S.list_documents()["documents"]) == 2
    S.save_part()
    S.close_document("Plate")  # (the assembly was not saved since: the part is still as it is in its file)
    S.activate_document("Asm")
    assert S.get_model()["volume_mm3"] == pytest.approx(40 * 20 * 10 + PIN)
    assert S.call("open_component", {"component": "Plate-1"})["volume_mm3"] == pytest.approx(40 * 20 * 10)


def test_open_component_for_display_follows_its_file_without_integrating(tmp_path, monkeypatch):
    from openswx.core.features import _base

    _close_all()
    path = _assembly(tmp_path)
    _close_all()
    S.open_part(path)
    _base._MP_CACHE.clear()
    with monkeypatch.context() as m:
        m.setattr(_base, "_mass_properties", lambda *args: pytest.fail("unexpected mass integration"))
        part = S.call("open_component", {"component": "Plate-1", "include_volume": False})
        assert Path(part["path"]).samefile(tmp_path / "Plate.oswprt")
        assert "volume_mm3" not in part
    S.edit_feature(_extrude(), {"depth": 10})
    model = S.call("activate_document", {"name": "Asm", "include_volume": False})
    assert "volume_mm3" not in model
    assert S.get_model()["volume_mm3"] == pytest.approx(40 * 20 * 10 + PIN)


def test_closing_an_opened_component_without_saving_drops_its_edits(tmp_path):
    _close_all()
    path = _assembly(tmp_path)
    _close_all()
    S.open_part(path)
    S.call("open_component", {"component": "Plate-1"})
    S.edit_feature(_extrude(), {"depth": 10})
    S.close_document("Plate")
    S.activate_document("Asm")
    assert S.get_model()["volume_mm3"] == pytest.approx(40 * 20 * 5 + PIN)


def test_mated_parts_follow_an_edit_made_in_the_parts_tab():
    """The pin stands on the plate's top face (z = the plate's depth), so it rises with it."""
    _close_all()
    _plate()
    _pin()

    def face(name, z):
        S.activate_document(name)
        return next(f["id"] for f in S.get_topology()["faces"] if f["type"] == "plane" and abs(f["normal"][2]) > 0.9
                    and f["point"][2] == pytest.approx(z))

    top, foot = face("Plate", 5), face("Pin", 0)
    S.new_assembly("Asm")
    S.insert_component("Plate")
    S.insert_component("Pin", position=[10, 10, 5])
    S.add_mate("coincident", f"Plate-1/{top}", f"Pin-1/{foot}")
    assert _component("Pin-1").x[5] == pytest.approx(5)
    S.call("open_component", {"component": "Plate-1"})
    S.edit_feature(_extrude(), {"depth": 10})
    assert S.activate_document("Asm")["volume_mm3"] == pytest.approx(40 * 20 * 10 + PIN)
    assert _component("Pin-1").x[5] == pytest.approx(10)


def test_open_component_uses_the_tab_its_file_is_already_open_in(tmp_path):
    _close_all()
    path = _assembly(tmp_path)
    _close_all()
    S.open_part(path)
    S.open_part(str(tmp_path / "Plate.oswprt"))
    _component("Plate-1").link = None  # (not followed yet)
    S.activate_document("Asm")
    assert S.call("open_component", {"component": "Plate-1"})["name"] == "Plate"
    assert len(S.list_documents()["documents"]) == 2 and _component("Plate-1").link == "Plate"


def test_open_component_with_a_missing_file_opens_a_copy_and_says_so(tmp_path):
    _close_all()
    path = _assembly(tmp_path)
    _close_all()
    (tmp_path / "Plate.oswprt").unlink()
    S.open_part(path)
    part = S.call("open_component", {"component": "Plate-1"})
    assert part["name"] == "Plate (copy)" and part["path"] is None and "Plate.oswprt" in part["warning"]
    assert part["volume_mm3"] == pytest.approx(40 * 20 * 5)


def test_open_component_never_takes_the_place_of_another_document(tmp_path):
    _close_all()
    path = _assembly(tmp_path)
    _close_all()
    S.open_part(path)
    _component("Plate-1").link = None
    _plate(depth=7)  # (another, unsaved Plate)
    other = S.APP.documents["Plate"]
    S.activate_document("Asm")
    with pytest.raises(S.CommandError, match="another document named 'Plate' is open"):
        S.call("open_component", {"component": "Plate-1"})
    assert S.APP.documents["Plate"] is other and S.APP.active == "Asm"


def test_an_agent_opens_no_component_file_outside_its_workspace(tmp_path, monkeypatch):
    _close_all()
    path = _assembly(tmp_path)
    _close_all()
    S.open_part(path)
    (tmp_path / "ws").mkdir()
    monkeypatch.setenv("OPENSWX_WORKSPACE", str(tmp_path / "ws"))
    with pytest.raises(S.CommandError, match="outside the agent workspace"):
        S.call("open_component", {"component": "Plate-1"}, origin="agent")
    assert list(S.APP.documents) == ["Asm"]


def test_open_component_refuses_a_subassembly_without_switching_tabs():
    _close_all()
    _plate()
    S.new_assembly("Frame")
    S.insert_component("Plate")
    S.new_assembly("Fixture")
    S.insert_component("Frame")
    before = S.list_documents()
    with pytest.raises(S.CommandError, match="part component"):
        S.call("open_component", {"component": "Frame-1"})
    assert S.list_documents() == before


def test_open_for_display_skips_integration_and_reuses_geometry(monkeypatch):
    from fastapi.testclient import TestClient
    from openswx.core.features import _base
    from openswx.server.web_server import create_app

    _close_all()
    _plate()
    S.new_assembly("Fixture")
    S.insert_component("Plate")
    c = S.APP.asm.components[0]
    c.link = None
    source = c.doc()
    _base._MP_CACHE.clear()
    with monkeypatch.context() as m:
        def unexpected(*args):
            pytest.fail("opening a tab should not integrate mass properties")

        m.setattr(_base, "_mass_properties", unexpected)
        m.setattr(S, "_fingerprint", lambda doc: pytest.fail("navigation serialized the current tab"))
        with TestClient(create_app(mount_mcp=False, token=None), base_url="http://127.0.0.1:8765") as client:
            result = client.post("/api/command", json={
                "name": "open_component", "args": {"component": c.name, "include_volume": False},
            }).json()["result"]
            assert S.APP.doc.body is source.body and S.APP.doc.features is not source.features
            state = client.get("/api/state?include_volume=false").json()
            assert state["documents"]["active"] == result["name"]
            assert state["model"]["bodies"] == 1 and "volume_mm3" not in state["model"]
            assert client.get("/api/mesh.bin").content.startswith(b"OSWXMESH")
            S.call("activate_document", {"name": "Fixture"})
            S.call("activate_document", {"name": result["name"], "include_volume": False})
    assert S.get_model()["volume_mm3"] == pytest.approx(40 * 20 * 5)
    assert S.get_model(include_volume=False)["volume_mm3"] == pytest.approx(40 * 20 * 5)


@pytest.mark.parametrize("command", ["open_part", "files_open"])
def test_open_part_for_display_defers_mass_until_requested(tmp_path, monkeypatch, command):
    from openswx.core.features import _base

    _close_all()
    _plate()
    path = S.save_part(str(tmp_path / "Plate.oswprt"))["saved"]
    _close_all()
    with monkeypatch.context() as m:
        m.setattr(_base, "_mass_properties", lambda *args: pytest.fail("unexpected mass integration"))
        m.setenv("OPENSWX_DOCUMENTS", str(tmp_path))
        args = {"path": path} if command == "open_part" else {"root": "local", "key": "Plate.oswprt"}
        model = S.call(command, {**args, "include_volume": False})
        assert model["bodies"] == 1 and "volume_mm3" not in model
    assert S.call("get_model")["volume_mm3"] == pytest.approx(40 * 20 * 5)


def test_saving_an_assembly_writes_each_part_to_its_own_file(tmp_path):
    _close_all()
    path = _assembly(tmp_path)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["Asm.oswasm", "Pin.oswprt", "Plate.oswprt"]
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    assert [c["file"] for c in data["components"]] == ["Plate.oswprt", "Pin.oswprt"]  # (relative: the folder can move)
    assert all(c["part"]["format"] == "openswx-part" for c in data["components"])  # (and a copy of each)
    # the parts' documents now have those files, so their tabs show where they are saved
    assert Path(S.APP.documents["Plate"].path) == tmp_path / "Plate.oswprt" and not S.APP.documents["Plate"].dirty
    part = json.loads((tmp_path / "Plate.oswprt").read_text(encoding="utf-8"))
    assert part["format"] == "openswx-part"


def test_assembly_saved_through_a_symlink_keeps_local_part_references(tmp_path):
    folder = tmp_path / "real" / "parts"
    folder.mkdir(parents=True)
    alias = tmp_path / "alias"
    try:
        alias.symlink_to(folder, target_is_directory=True)
    except OSError as exc:
        pytest.skip(f"directory symlinks unavailable: {exc}")

    _assembly(alias)
    saved = json.loads((folder / "Asm.oswasm").read_text(encoding="utf-8"))
    assert [c["file"] for c in saved["components"]] == ["Plate.oswprt", "Pin.oswprt"]


def test_opening_an_assembly_reads_its_parts_from_their_files(tmp_path):
    _close_all()
    _assembly(tmp_path)
    _close_all()
    # the plate is made thicker on its own, then the assembly is opened: it shows the thicker plate
    S.open_part(str(tmp_path / "Plate.oswprt"))
    S.edit_feature(_extrude(), {"depth": 10})
    S.save_part()
    _close_all()
    res = S.open_part(str(tmp_path / "Asm.oswasm"))
    assert "missing_files" not in res
    assert S.get_mass_properties()["volume"] == pytest.approx(40 * 20 * 10 + PIN, rel=1e-6)
    # the folder moved (relative references): it still opens; a missing part falls back to the stored copy
    moved = tmp_path / "moved"
    moved.mkdir()
    for f in ("Asm.oswasm", "Pin.oswprt"):
        (tmp_path / f).rename(moved / f)
    _close_all()
    res = S.open_part(str(moved / "Asm.oswasm"))
    assert res["missing_files"] == ["Plate-1"] and "copies stored" in res["warning"]
    # (the copy is the plate as the assembly was last saved: 5 mm, from before the plate's own change)
    assert S.get_mass_properties()["volume"] == pytest.approx(40 * 20 * 5 + PIN, rel=1e-6)


def test_an_open_part_file_is_followed_and_saving_again_updates_it(tmp_path):
    _close_all()
    _assembly(tmp_path)
    _close_all()
    S.open_part(str(tmp_path / "Plate.oswprt"))
    S.open_part(str(tmp_path / "Asm.oswasm"))
    assert S.APP.asm.component("Plate-1").link == "Plate"  # (the open document, not a copy)
    S.activate_document("Plate")
    S.edit_feature(_extrude(), {"depth": 8})
    S.activate_document("Asm")
    assert S.get_mass_properties()["volume"] == pytest.approx(40 * 20 * 8 + PIN, rel=1e-6)
    S.save_part()  # (the changed part is saved to its file too)
    assert json.loads((tmp_path / "Plate.oswprt").read_text(encoding="utf-8"))["features"][-1]["params"]["depth"] == 8


def test_an_existing_file_is_not_overwritten(tmp_path):
    _close_all()
    (tmp_path / "Plate.oswprt").write_text("someone else's", encoding="utf-8")
    with pytest.raises(Exception, match="save_part with a path"):
        _assembly(tmp_path)
    assert (tmp_path / "Plate.oswprt").read_text(encoding="utf-8") == "someone else's"


def test_inserting_from_a_file_refers_to_it(tmp_path):
    _close_all()
    _plate()
    (tmp_path / "parts").mkdir()
    S.save_part(str(tmp_path / "parts" / "Plate.oswprt"))
    _close_all()
    S.new_assembly("FromFile")
    S.insert_component(str(tmp_path / "parts" / "Plate.oswprt"))
    S.save_part(str(tmp_path / "FromFile.oswasm"))
    data = json.loads((tmp_path / "FromFile.oswasm").read_text(encoding="utf-8"))
    assert data["components"][0]["file"] == "parts/Plate.oswprt"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["FromFile.oswasm", "parts"]  # (no second copy written)


def test_pack_and_go_refers_to_the_packed_copies(tmp_path):
    _close_all()
    _assembly(tmp_path / "src")
    out = S.pack_and_go(str(tmp_path / "pack"), prefix="X-")
    assert sorted(Path(f).name for f in out["files"]) == ["X-Asm.oswasm", "X-Pin.oswprt", "X-Plate.oswprt"]
    data = json.loads((tmp_path / "pack" / "X-Asm.oswasm").read_text(encoding="utf-8"))
    assert [c["file"] for c in data["components"]] == ["X-Plate.oswprt", "X-Pin.oswprt"]


def test_agents_meet_the_assembly_basics_first():
    from openswx.server import mcp_server as M
    for name in ("new_assembly", "insert_component", "add_mate", "move_component", "activate_document"):
        assert name in M.CORE and name in S.COMMANDS
    assert "not one part with several bodies" in M.INSTRUCTIONS
    assert "insert_component" in S.COMMANDS["new_part"]["doc"]  # (for clients that do not show the instructions)
