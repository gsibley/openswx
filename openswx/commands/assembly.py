"""Assembly commands (same registry as session.py, which re-exports them).

Moved out of session.py; helpers come from it by name, and other commands through `_S` at call time."""

from __future__ import annotations

from typing import Literal

from openswx import session as _S
from openswx.commands.support import _BOLT_LENGTHS, _asm_ref, _context_now, _import_file
from openswx.session import APP, DocumentError, PartDocument, Path, Vec3, command, json  # noqa: F401
from openswx.system import safefile

__all__ = ["new_assembly", "insert_component", "add_mate", "redefine_mate", "edit_mate", "delete_mate",
           "move_component", "rotate_component", "fix_component", "delete_component", "component_pattern",
           "mirror_components", "delete_assembly_feature", "explode_step", "set_exploded", "motion_study",
           "motion_export", "open_component", "edit_in_context", "return_to_assembly", "replace_component", "assembly_hole",
           "assembly_cut_extrude", "assembly_bom", "list_fasteners", "insert_fastener", "smart_fasteners",
           "check_interference"]


@command(category="assembly")
def new_assembly(name: str | None = None) -> dict:
    """Create a new assembly document (File > New > Assembly) and make it active."""
    from openswx.core.assembly import AssemblyDocument
    APP.drop_throwaway()
    APP._doc_counter += 1
    name = name or f"Assem{APP._doc_counter}"
    asm = AssemblyDocument(name)
    APP.documents[name] = asm
    APP.active = name
    return APP.active_doc.summary()


_LOCAL_IN_CLOUD = "a local part cannot go into a cloud assembly: move it to the Cloud first"


def _cloud_pin(asm, source: str | None, document_id: str | None, seq, version) -> str | None:
    """The cloud document an insert or replace takes (None: a local source), its pin checked before anything is
    fetched; refuses a local source in a cloud assembly and a cloud document in a local one. In a cloud assembly,
    `source` may name an open cloud document of its server (then its document id is used)."""
    if document_id is None and (seq is not None or version is not None):
        raise DocumentError("seq and version go with document_id (a cloud document)")
    if document_id is not None:
        if source is not None:
            raise DocumentError("give source (a local part) or document_id (a cloud one), not both")
        from openswx.collab.commands_collab import check_pin
        check_pin(document_id, seq, version)
        if not asm.cloud:
            raise DocumentError("cloud parts go into cloud assemblies")
        return document_id
    if not asm.cloud:
        return None
    c = getattr(APP.documents.get(source), "_collab", None) if isinstance(source, str) else None
    if c is not None and not c.closed and c.server == asm._collab.server:
        return c.doc_id
    raise DocumentError(_LOCAL_IN_CLOUD)


@command(category="assembly")
def insert_component(source: str | None = None, position: Vec3 | None = None, rotation_deg: Vec3 | None = None,
                     fixed: bool | None = None, document_id: str | None = None, seq: int | None = None,
                     version: str | None = None) -> dict:
    """Insert a part into the active assembly. `source` is an open part document name (stays linked: edits
    to the part update the assembly; an open assembly goes in as a subassembly) or a file path
    (.oswprt/.oswasm, which the assembly then refers to, or .step/.x_t/.x_b/.sldprt, which it keeps a copy of).
    For a design made of several parts, make each part its own document (new_part), then insert each by name:
    saving the assembly writes each part to its own .oswprt file beside it. The first component is fixed.
    position in mm, rotation_deg as XYZ Euler angles. In a cloud assembly (collab_open, collab_new_assembly)
    components come from the Cloud instead: document_id is a cloud part or assembly of its organisation
    (collab_insertable lists them; source may name an open cloud part instead), pinned to its latest state, or to
    `seq` (a change number) or `version` (a named version's name, e.g. 'Rev A'); a local file or part is refused
    there (move it to the Cloud first), and document_id in a local assembly. Inside a batch the state must be
    on this computer already (collab_fetch_state first). Returns the component's name (e.g. 'Plate-1', for
    add_mate) and the assembly (and, from the Cloud, document_id, seq and version)."""
    asm = APP.asm
    cloud = _cloud_pin(asm, source, document_id, seq, version)
    if cloud is not None:
        from openswx.collab.commands_collab import insert_cloud
        return insert_cloud(asm, cloud, seq, version, position, rotation_deg, fixed)
    if source is None:
        raise DocumentError("give source: an open part's name or a file")
    file = None
    if source in APP.documents:  # an open part, or an open assembly inserted as a subassembly
        part, link = APP.documents[source], source
    else:
        p = Path(source)
        if not p.exists():
            raise FileNotFoundError(source)
        if p.suffix.lower() == ".oswasm":
            from openswx.core.assembly import AssemblyDocument
            part = AssemblyDocument(p.stem)
            part.live_docs = APP.documents
            part.load_dict(json.loads(p.read_text(encoding="utf-8")))
            part.path = str(p.resolve())
            part.refresh_from_files()
            link, file = None, part.path
        elif p.suffix.lower() == ".oswprt":
            part = PartDocument.open(str(p))
            link, file = None, str(p.resolve())
        else:
            part = PartDocument(p.stem)
            _import_file(part, str(p))
            link = None
    comp = asm.insert(part, link, position or [0, 0, 0], rotation_deg or [0, 0, 0], fixed)
    comp.file = file
    return {"component": comp.name, "assembly": asm.summary()}


@command(category="assembly")
def add_mate(type: Literal["coincident", "parallel", "perpendicular", "distance", "angle", "concentric", "tangent",
                           "lock", "width", "gear", "symmetric", "slot", "limit_distance", "limit_angle", "cam", "path",
                           "rack_pinion", "screw", "hinge", "universal_joint", "linear_coupler"],
             entity1: str | dict, entity2: str | dict, value: float | None = None, aligned: bool = False,
             entity3: str | dict | None = None, entity4: str | dict | None = None, value2: float | None = None) -> dict:
    """Add a mate between component faces given as 'Component/Face#' (from get_topology), or a component's
    own reference planes as 'Component/Front Plane' (Top Plane, Right Plane).
    coincident/distance put planar faces face-to-face (aligned=True keeps normals the same way);
    concentric takes cylindrical faces; tangent = planar face + cylindrical face; distance in mm, angle in deg.
    lock: entity1/entity2 are component names (keeps their current relative position).
    width: entity1+entity3 = the two slot faces of component A, entity2+entity4 = the tab faces of component B.
    gear: entity1/entity2 = cylindrical faces of the two gears, value = ratio (teeth B / teeth A); turning A
    by θ turns B by -θ/ratio (use rotate_component to drive it).
    symmetric: entity1/entity2 = two planar (or two cylindrical) faces, entity3 = the symmetry plane face.
    slot: entity1 + entity3 = the slot's two parallel side faces, entity2 = the pin's cylindrical face.
    limit_distance / limit_angle: planar faces kept between value (min) and value2 (max).
    cam: entity1 = cam face (any shape), entity2 = roller's cylindrical face (rolls tangent on the cam).
    path: entity1 = path edge 'Comp/EdgeN', entity2 = cylindrical face whose axis point follows the path.
    rack_pinion: entity1 = the rack's linear edge 'Comp/EdgeN' (its direction of travel), entity2 = the
    pinion's cylindrical face, value = pinion pitch diameter (travel = turn x diameter / 2).
    screw: entity1/entity2 = cylindrical faces, value = pitch (mm per turn): concentric, and B advances
    along the axis as it turns relative to A.
    hinge: entity1/entity2 = cylindrical faces (concentric), entity3/entity4 = planar faces that touch.
    universal_joint: entity1/entity2 = the two shafts' cylindrical faces; B turns with A through a
    Cardan joint (tan thB cos beta = tan thA). Turn a driving component with rotate_component.
    linear_coupler: entity1/entity2 = a planar face (its normal) or linear edge of each component giving its
    direction; B travels value (ratio, default 1; negative: opposite) times A's travel."""
    asm = APP.asm
    comp = lambda sel: sel["component"] if isinstance(sel, dict) else asm.split_id(sel)[0]  # noqa: E731
    if type == "lock":
        a, b = {"component": comp(entity1)}, {"component": comp(entity2)}
        mate = asm.add_mate(type, a, b)
    else:
        def ref(sel, edge_ok):
            return asm.edge_ref_for(sel) if edge_ok and isinstance(sel, str) and "/Edge" in sel else _asm_ref(sel)
        e1 = (entity1 if isinstance(entity1, dict) else asm.edge_ref_for(entity1)) if type in ("path", "rack_pinion")             else ref(entity1, type == "linear_coupler")
        if type == "cam":
            e1 = {**e1, "as_shape": True}
        mate = asm.add_mate(type, e1, ref(entity2, type == "linear_coupler"), value, aligned,
                            _asm_ref(entity3) if entity3 else None, _asm_ref(entity4) if entity4 else None, value2)
    return {"mate": mate["name"], "assembly": asm.summary()}


@command(category="assembly")
def redefine_mate(name: str, type: str, entity1: str | dict, entity2: str | dict, value: float | None = None,
                  aligned: bool = False, entity3: str | dict | None = None, entity4: str | dict | None = None,
                  value2: float | None = None) -> dict:
    """Edit a mate in full (Edit Feature on a mate): new type, selections (as for add_mate; a mate's stored
    references are accepted as they are) and values. It keeps its name and place among the mates."""
    asm = APP.asm
    old = next((m for m in asm.mates if m["name"] == name), None)
    if old is None:
        raise DocumentError(f"no mate {name!r}")
    at, counter = asm.mates.index(old), asm.mate_counter
    asm._checkpoint()
    asm.mates.remove(old)
    try:
        _S.add_mate(type, entity1, entity2, value, aligned, entity3, entity4, value2)
    except Exception:
        asm.mates.insert(at, old)
        asm._undo.pop()
        asm.solve()
        raise
    asm._undo.pop()  # (one undo step: the checkpoint before the old mate came out)
    new = asm.mates.pop()
    new["name"], asm.mate_counter = name, counter
    if isinstance(old.get("id"), str):  # (the same mate, edited: it keeps its id)
        new["id"] = old["id"]
    asm.mates.insert(at, new)
    asm.solve()
    return {"mate": name, "assembly": asm.summary()}


@command(category="assembly")
def edit_mate(name: str, value: float | None = None, aligned: bool | None = None) -> dict:
    """Change a mate's value (distance/angle) or alignment."""
    APP.asm.edit_mate(name, value, aligned)
    return APP.asm.summary()


@command(category="assembly")
def delete_mate(name: str) -> dict:
    """Delete a mate by name (e.g. 'Coincident1'); the assembly is solved again without it."""
    APP.asm.delete_mate(name)
    return APP.asm.summary()


@command(category="assembly")
def move_component(name: str, position: Vec3 | None = None, rotation_deg: Vec3 | None = None) -> dict:
    """Move/rotate a component (then mates are re-solved; fully mated components snap back)."""
    APP.asm.move(name, position, rotation_deg)
    return APP.asm.summary()


@command(category="assembly")
def rotate_component(name: str, axis: Vec3, angle_deg: float) -> dict:
    """Rotate a component about a world axis direction through its own origin (Rotate Component); mates
    such as gear mates drive the connected components."""
    from scipy.spatial.transform import Rotation as _R
    asm = APP.asm
    c = asm.component(name)
    import numpy as _np
    ax = _np.array(axis, float) / _np.linalg.norm(axis)
    asm._checkpoint()
    c.place()  # (its own pose from now on)
    steps = max(1, int(_np.ceil(abs(angle_deg) / 30.0)))  # turn in small steps so driven mates follow (stay on branch)
    for _ in range(steps):
        c.x[:3] = (_R.from_rotvec(ax * _np.radians(angle_deg / steps)) * _R.from_rotvec(c.x[:3])).as_rotvec()
        asm.solve(hold={name: c.x[:3].copy()})  # hold the driven angle; the part may still slide (screw, rack)
    return asm.summary()


@command(category="assembly")
def fix_component(name: str, fixed: bool = True) -> dict:
    """Fix or float a component."""
    APP.asm.set_fixed(name, fixed)
    return APP.asm.summary()


@command(category="assembly")
def delete_component(name: str) -> dict:
    """Remove a component and its mates."""
    APP.asm.delete_component(name)
    return APP.asm.summary()


@command(category="assembly")
def component_pattern(components: list[str], kind: Literal["linear", "circular"], count: int, spacing: float = 20.0,
                      direction: Vec3 | None = None, axis_origin: Vec3 | None = None, axis: Vec3 | None = None,
                      angle: float = 360.0) -> dict:
    """Component pattern: linear (`count` instances `spacing` mm along `direction`) or circular (`count` about
    the axis through `axis_origin` along `axis`, over `angle` deg). Instances follow the seed's mates."""
    asm = APP.asm
    f = asm.add_component_pattern(kind, components, count, spacing, direction or [1, 0, 0], axis_origin or [0, 0, 0],
                                  axis or [0, 0, 1], angle)
    return {"feature": f["name"], "assembly": asm.summary()}


@command(category="assembly")
def mirror_components(components: list[str], plane: Literal["Front", "Top", "Right"] | None = None,
                      plane_origin: Vec3 | None = None, plane_normal: Vec3 | None = None) -> dict:
    """Mirror Components: opposite-hand copies reflected through 'Front' (XY), 'Top' (XZ), 'Right' (YZ) or a
    plane given by origin + normal. The copies follow the seeds."""
    normal = {"Front": [0, 0, 1], "Top": [0, 1, 0], "Right": [1, 0, 0]}.get(plane or "", plane_normal)
    if normal is None:
        raise DocumentError("give a standard plane or plane_normal")
    asm = APP.asm
    f = asm.mirror_component(components, plane_origin or [0, 0, 0], normal)
    return {"feature": f["name"], "assembly": asm.summary()}


@command(category="assembly")
def delete_assembly_feature(name: str) -> dict:
    """Delete a component pattern / mirror feature and its instances."""
    APP.asm.delete_feature(name)
    return APP.asm.summary()


@command(category="assembly")
def explode_step(components: list[str], direction: Vec3, distance: float) -> dict:
    """Exploded View: add a step moving `components` `distance` mm along `direction` (display only; mates
    keep the assembled positions). The view is switched to exploded."""
    step = APP.asm.add_explode_step(components, direction, distance)
    return {"step": step, "assembly": APP.asm.summary()}


@command(category="assembly")
def set_exploded(exploded: bool, clear: bool = False) -> dict:
    """Explode / collapse the assembly view; clear=True deletes all explode steps."""
    if clear:  # (deleting the steps is an edit; exploding or collapsing changes only what this user sees)
        vo = _S.view_only(APP.asm)
        if vo is not None:
            raise DocumentError(f"{APP.asm.name} is view only: {vo['message']}")
    APP.asm.set_exploded(exploded, clear)
    return APP.asm.summary()


@command(mutates=False, category="assembly")
def motion_study(mate: str, start: float, end: float, frames: int = 24) -> dict:
    """Basic motion: drive a distance/angle mate from `start` to `end` like a motor and return every
    component's pose per frame ([rotvec rad, translation mm]); the assembly is left unchanged."""
    return {"mate": mate, "frames": APP.asm.motion(mate, start, end, frames)}


@command(mutates=False, category="assembly")
def motion_export(mate: str, start: float, end: float, path: str, frames: int = 36,
                  view: Literal["isometric", "front", "top", "right", "trimetric"] = "isometric",
                  width: int = 640, height: int = 480, fps: int = 12) -> dict:
    """Motion study > Save as animation: drive a distance/angle mate from start to end and write the frames
    as a video (.avi, MJPEG) or an animated .gif (fixed camera). The assembly is unchanged."""
    import io
    import numpy as np
    from PIL import Image
    from openswx.analysis.render import render_png
    asm = APP.asm
    fr = asm.motion(mate, start, end, frames)
    saved = [c.x.copy() for c in asm.components]
    pts = []
    try:
        for f in fr:  # camera framing: union of every frame's geometry
            for c in asm.components:
                c.x = np.array(f["poses"][c.name])
            for face in asm.mesh()["faces"]:
                pts.append(np.array(face["v"], float).reshape(-1, 3))
        fit = np.vstack(pts)
        lo, hi = fit.min(axis=0), fit.max(axis=0)
        box = np.array([[x, y, z] for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])])
        images = []
        for f in fr:
            for c in asm.components:
                c.x = np.array(f["poses"][c.name])
            png = render_png(asm, view=view, width=width, height=height, fit_points=box)
            images.append(Image.open(io.BytesIO(png)).convert("RGB"))
    finally:
        for c, x in zip(asm.components, saved):
            c.x = x
    out = Path(path)
    if out.suffix.lower() == ".avi":
        from openswx.analysis.render import write_mjpeg_avi
        jpegs = []
        for im in images:
            buf = io.BytesIO()
            im.save(buf, "JPEG", quality=90)
            jpegs.append(buf.getvalue())
        write_mjpeg_avi(str(out), jpegs, images[0].width, images[0].height, max(int(fps), 1))
    else:
        out = safefile.with_ext(out, ".gif")
        pal = [im.convert("P", palette=Image.ADAPTIVE) for im in images]
        pal[0].save(out, save_all=True, append_images=pal[1:], duration=int(1000 / max(fps, 1)), loop=0)
    return {"path": str(out.resolve()), "frames": len(images), "bytes": out.stat().st_size}


@command(category="assembly")
def open_component(component: str, include_volume: bool = True) -> dict:
    """Open Part in its own tab from a local assembly. Give the full component name from get_model,
    including any subassembly path. Activates a linked open part or opens an independent copy of an
    embedded part in its local coordinates. Use edit_in_context to change the embedded part in the
    assembly. Returns the active part's summary. Set include_volume to false for display to
    omit volume_mm3 when it is not already cached."""
    import weakref
    asm = APP.asm
    c = asm.component(component)
    if asm.cloud or c.ref is not None:
        raise DocumentError("use collab_open with the component's document id")
    if c.is_subassembly or c.placeholder or not c.part or (c.derived and c.derived.get("mirror")):
        raise DocumentError("select a part component")
    source = c.doc(asm.live_docs)
    if APP.documents.get(c.link) is source:
        result = source.summary(include_volume=include_volume)
        APP.active = c.link
        return result
    if source.body is None:
        raise DocumentError("the component has no stored body")
    for name, doc in APP.documents.items():
        origin = getattr(doc, "_component_source", None)
        if origin and origin() is source:
            result = doc.summary(include_volume=include_volume)
            APP.active = name
            return result
    # Edits in this tab must not mutate the component's cached document or
    # silently create an external link when the assembly is next saved.
    doc = PartDocument()
    doc.newer_format = getattr(source, "newer_format", None)
    if doc.newer_format:
        doc.newer_source = c.part
    # Share immutable shapes. load_dict copies the inputs and validates the cache keys on rebuild.
    doc._rb_cache = source._rb_cache.copy()
    doc.load_dict(source.to_dict())
    doc._component_source = weakref.ref(source)
    base = f"{source.name} (copy)"
    name = base
    suffix = 1
    # A tab matching a closed link would silently make that occurrence follow the copy.
    links = {item.link for assembly in APP.documents.values() if getattr(assembly, "kind", None) == "assembly"
             for item in assembly._all_components()}
    while name in APP.documents or name in links:
        suffix += 1
        name = f"{base} {suffix}"
    doc.name = name
    doc.dirty = False
    result = doc.summary(include_volume=include_volume)
    APP.documents[name] = doc
    APP.active = name
    return result


@command(category="assembly")
def edit_in_context(component: str) -> dict:
    """Edit Part in the context of the assembly: make the component's part the active document, with the
    other components shown around it (ghosted, in the part's coordinates). Changes update the assembly.
    return_to_assembly goes back. In a cloud assembly the component's part opens as its cloud document (live, at
    its latest state; view only when you may only view it), and every component pinned to the same state shows
    the open part while you edit it; nothing is written to the assembly until return_to_assembly re-pins them.
    Returns {editing: the part's document name, component, model, view_only (cloud: why it is view only, or
    None), document_id (cloud)}."""
    asm = APP.asm
    c = asm.component(component)
    if c.is_subassembly:
        raise DocumentError("edit a subassembly's parts from the subassembly itself")
    if isinstance(APP.context, dict) and isinstance(APP.context.get("cloud"), dict):
        from openswx.collab.commands_collab import end_cloud_context  # (another starts: the first ends as a return)
        end_cloud_context(APP.context, "another edit in context")
    if asm.cloud:
        from openswx.collab.commands_collab import edit_cloud_in_context
        return edit_cloud_in_context(asm, c)
    if not (c.link and c.link in APP.documents):  # inserted from a file: open its part as a linked document
        doc = c.doc(asm.live_docs)
        name = c.link or c.name.rsplit("-", 1)[0]
        while name in APP.documents and APP.documents[name] is not doc:
            name += "_1"
        APP.documents[name] = doc
        for other in asm.components:  # every instance of that part follows the open document
            if other.part is c.part:
                other.link = name
        c.link = name
    APP.context = {"assembly": APP.active, "component": component, "part": c.link,
                   "local": {"assembly": asm, "part": APP.documents[c.link], "component": c.id}}
    APP.active = c.link
    return {"editing": c.link, "component": component, "model": APP.active_doc.summary()}


@command(category="assembly")
def return_to_assembly() -> dict:
    """Leave Edit Part (in context) and go back to the assembly, rebuilt with the part's changes. In a cloud
    assembly the components edited in context are re-pinned, as one change (undo takes it back), to the state the
    server gave your last edit of the part made in context; edits still waiting for the server (offline) leave a
    pending re-pin, made once they are accepted (also after a restart) and dropped when one is refused, while those
    components keep showing the live part. No edits: nothing changes. Closing the cloud part's tab, or starting
    another edit_in_context, returns the same way (the re-pin is made by itself once it can be). Returns the
    assembly's summary with repin (cloud: {made: re-pinned component names, pending: waiting for the server}, or
    None when nothing was edited)."""
    ctx = APP.context
    if isinstance(ctx, dict) and isinstance(ctx.get("cloud"), dict):  # (held by the documents' ids, not tab names)
        from openswx.collab.commands_collab import return_cloud
        return return_cloud(ctx)
    ctx = _context_now()  # (held by the documents, not their tab names)
    if ctx is None:
        APP.context = None
        raise DocumentError("not editing a part in an assembly's context")
    APP.context = None
    APP.active = ctx["assembly"]
    asm = APP.asm
    asm.revision += 1
    asm.solve()
    return asm.summary()


@command(category="assembly")
def replace_component(name: str, source: str | None = None, all_instances: bool = False,
                      document_id: str | None = None, seq: int | None = None, version: str | None = None) -> dict:
    """Replace Components: swap a component's part for another (an open part document name or a file), in
    the same place; all_instances replaces every instance of that part. Mates whose faces the new part no
    longer has show as failing. In a cloud assembly the new part comes from the Cloud: document_id (a part or
    assembly of its organisation; collab_insertable), at its latest state, `seq` or `version` (a named version's
    name), and all_instances takes every component pinned to the same state; a local file is refused there,
    and document_id in a local assembly. Returns {replaced: names, failing_mates, assembly}."""
    asm = APP.asm
    cloud = _cloud_pin(asm, source, document_id, seq, version)
    if cloud is not None:
        from openswx.collab.commands_collab import replace_cloud
        return replace_cloud(asm, name, cloud, seq, version, all_instances)
    if source is None:
        raise DocumentError("give source: an open part's name or a file")
    if source in APP.documents:
        part, link = APP.documents[source], source
    else:
        p = Path(source)
        if not p.exists():
            raise FileNotFoundError(source)
        part, link = (PartDocument.open(str(p)) if p.suffix.lower() == ".oswprt" else None), None
        if part is None:
            part = PartDocument(p.stem)
            _import_file(part, str(p))
    done = asm.replace_component(name, part, link, all_instances)
    return {"replaced": done, "failing_mates": asm.status.get("failing", []), "assembly": asm.summary()}


@command(category="assembly")
def assembly_hole(position: Vec3, direction: Vec3, diameter: float, depth: float | None = None,
                  components: list[str] | None = None) -> dict:
    """Assembly Hole (Hole Series): drill a hole through the assembled components from `position` along
    `direction` (mm, world), to `depth` or through everything; components limits which ones it cuts. The
    cut belongs to the assembly - the part files are unchanged."""
    feat = APP.asm.add_cut("hole", components, position=list(position), direction=list(direction),
                           diameter=diameter, depth=depth)
    return {"feature": feat["name"], "assembly": APP.asm.summary()}


@command(category="assembly")
def assembly_cut_extrude(profile: list[Vec3], depth: float | None = None, reverse: bool = False,
                         components: list[str] | None = None) -> dict:
    """Assembly Extruded Cut: cut the closed planar polygon `profile` (world points, mm) along its normal
    (reverse: the other way) to `depth` or through all, in the assembly only (parts unchanged)."""
    feat = APP.asm.add_cut("extrude", components, profile=[list(q) for q in profile], depth=depth, reverse=reverse)
    return {"feature": feat["name"], "assembly": APP.asm.summary()}


@command(mutates=False, category="assembly")
def assembly_bom() -> dict:
    """Bill of materials of the active assembly: item, part number, description (the part's Description
    property) and quantity, parts grouped by source."""
    from openswx.drawing.drawing_sheets import bom_rows
    asm = APP.asm
    rows = bom_rows(asm, {})
    for r in rows:
        if not r["description"]:
            comp = next(c for c in asm.components if (c.link or c.name.rsplit("-", 1)[0]) == r["part"])
            props = {k.lower(): v for k, v in getattr(comp.doc(asm.live_docs), "properties", {}).items()}
            r["description"] = props.get("description", "")
    return {"bom": rows}


@command(mutates=False, category="assembly")
def list_fasteners() -> dict:
    """Hardware library (Toolbox): fastener types, standards and sizes."""
    from openswx.core.hardware import catalog
    return catalog()


@command(category="assembly")
def insert_fastener(kind: str, size: str, length: float | None = None, position: Vec3 | None = None,
                    rotation_deg: Vec3 | None = None) -> dict:
    """Insert a standard fastener into the active assembly (Toolbox; list_fasteners for kinds and sizes).
    ISO: hex_bolt (4017), socket_cap_screw (4762), button_head_screw (7380), countersunk_screw (10642),
    set_screw (4026), hex_nut (4032), thin_nut (4035), washer (7089), lock_washer (DIN 127), dowel_pin (8734,
    size = diameter); lengths in mm. ANSI inch: ansi_hex_bolt, ansi_socket_cap_screw, ansi_hex_nut,
    ansi_washer (sizes like '1/4-20', '#10-24'); lengths in inches. Screws point down -Z from the head
    underside at the origin; mate it concentric + coincident to place it."""
    from openswx.core.hardware import make_fastener
    part = make_fastener(kind, size, length)
    comp = APP.asm.insert(part, None, position or [0, 0, 0], rotation_deg or [0, 0, 0], None)
    return {"component": comp.name, "assembly": APP.asm.summary()}


@command(category="assembly")
def smart_fasteners(component: str, kind: Literal["hex_bolt", "socket_cap_screw"] = "hex_bolt",
                    from_top: bool = True) -> dict:
    """Smart Fasteners: find the cylindrical holes of `component`, pick the ISO size whose clearance diameter
    matches each hole, pick a standard length (hole depth + one diameter), insert the screws and mate them
    concentric to the hole with the head seated on the entry face (top-most end unless from_top=False)."""
    import numpy as np
    from scipy.spatial.transform import Rotation
    from openswx.core.features import ISO_HOLES
    from openswx.core.geom import face_normal, face_ref
    from openswx.core.hardware import HEX_BOLT, make_fastener
    asm = APP.asm
    comp = asm.component(component)
    body = asm._local_body(comp)
    placed = []
    for face in body.faces():
        if face.geom_type.name.lower() != "cylinder":
            continue
        circles = [e for e in face.edges() if e.geom_type.name.lower() == "circle"]
        if len(circles) < 2:
            continue
        c = face.center()
        axis_pt = circles[0].arc_center
        radial = (c - axis_pt) - circles[0].normal() * (c - axis_pt).dot(circles[0].normal())
        if radial.length < 1e-9 or face_normal(face, c).dot(radial.normalized()) > 0:
            continue  # outward-facing cylinder: a boss, not a hole
        dia = 2 * circles[0].radius
        size = min((s for s in ISO_HOLES if s in HEX_BOLT), key=lambda s: abs(ISO_HOLES[s][0] - dia))
        if abs(ISO_HOLES[size][0] - dia) > 0.25 * dia:
            continue  # not a clearance hole for any ISO size
        ends = sorted(circles[:2], key=lambda e: comp.to_world([e.arc_center.X, e.arc_center.Y, e.arc_center.Z])[1],
                      reverse=from_top)
        entry, exit_ = ends[0].arc_center, ends[1].arc_center
        depth = (entry - exit_).length
        nominal = float(size[1:])
        length = next((L for L in _BOLT_LENGTHS if L >= depth + nominal), _BOLT_LENGTHS[-1])
        out_dir = (entry - exit_).normalized()  # pointing out of the hole at the entry side
        seat = next((f for f in body.faces() if f.geom_type.name.lower() == "plane"
                     and any(e.is_same(ends[0]) for e in f.edges())), None)
        if seat is None:
            continue
        P = comp.to_world([entry.X, entry.Y, entry.Z])
        n_w = comp.dir_to_world([out_dir.X, out_dir.Y, out_dir.Z])
        rot, _ = Rotation.align_vectors([n_w], [[0, 0, 1]])
        part = make_fastener(kind, size, length)
        bolt = asm.insert(part, None, list(P), list(rot.as_euler("xyz", degrees=True)), False)
        bbody = asm._local_body(bolt)
        shank = max((f for f in bbody.faces() if f.geom_type.name.lower() == "cylinder"
                     and abs(next(e for e in f.edges() if e.geom_type.name.lower() == "circle").radius - nominal / 2) < 1e-6),
                    key=lambda f: f.area)
        under = next(f for f in bbody.faces() if f.geom_type.name.lower() == "plane" and abs(f.center().Z) < 1e-6
                     and f.normal_at().Z < -0.99)
        asm.add_mate("concentric", {"component": component, "face": face_ref(face)}, {"component": bolt.name, "face": face_ref(shank)})
        asm.add_mate("coincident", {"component": component, "face": face_ref(seat)}, {"component": bolt.name, "face": face_ref(under)})
        placed.append({"component": bolt.name, "size": size, "length": length, "hole_diameter": round(dia, 4),
                       "position": [round(float(v), 6) for v in np.asarray(bolt.x[3:])]})
    if not placed:
        raise DocumentError(f"no clearance holes found in {component}")
    return {"fasteners": placed, "assembly": asm.summary()}


@command(mutates=False, category="assembly")
def check_interference() -> dict:
    """Interference Detection: volumes where components overlap (envelopes are left out)."""
    shapes = [x for x in APP.asm.world_shapes() if not getattr(x[0], "envelope", False)]
    hits = []
    for i in range(len(shapes)):
        for j in range(i + 1, len(shapes)):
            common = shapes[i][1].intersect(shapes[j][1])
            items = common if isinstance(common, (list, tuple)) else [common]
            v = sum(s.volume for it in items if it is not None for s in it.solids())
            if v > 1e-6:
                hits.append({"a": shapes[i][0].name, "b": shapes[j][0].name, "volume": v})
    return {"interferences": hits}
