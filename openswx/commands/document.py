"""Document, query, history, configuration and equation commands (same registry as session.py, which re-exports them).

Moved out of session.py; helpers come from it by name, and other commands through `_S` at call time."""

from __future__ import annotations

import json
import math
import re
from typing import Literal

from openswx import session as _S
from openswx.core.features import END_CONDITIONS, mass_properties
from openswx.commands.support import (
    _context_meshes,
    _context_now,
    _edge,
    _face,
    _import_file,
    _is_edge_sel,
    _is_face_sel,
    _measure_item,
    _open_sldasm_native,
    _recreate_drawing,
    _sw_properties,
)
from openswx.session import (
    APP,
    COMMANDS,
    DocumentError,
    PartDocument,
    Path,
    Vec3,
    _TL,
    command,
)  # noqa: F401

__all__ = ["new_part", "open_part", "save_part", "recent_files", "clear_recent_files", "save_drawing_document", "list_documents", "activate_document",
           "close_document", "import_file", "export_file", "list_file_formats", "get_model", "get_feature", "get_topology",
           "get_mass_properties", "list_end_conditions", "get_mesh", "get_activity", "measure", "save_named_view",
           "delete_named_view", "face_features", "measure_items", "undo", "redo", "rebuild", "edit_feature",
           "redefine_feature", "delete_feature", "get_design_table", "apply_design_table", "delete_design_table",
           "reorder_feature", "add_folder", "remove_folder", "rename_feature", "suppress_feature",
           "set_global_variable", "delete_global_variable", "set_equation", "clear_equation", "get_equations",
           "add_configuration", "activate_configuration", "delete_configuration", "set_configuration_value",
           "export_bom", "rollback", "set_material", "save_custom_material", "delete_custom_material",
           "list_materials", "set_appearance", "set_custom_property", "set_units", "parent_child", "get_view_image"]


@command(category="document")
def new_part(name: str | None = None) -> dict:
    """Create a new, empty part document (like File > New > Part) and make it active; it opens as a document tab.
    A design of several separate pieces is one part per piece, put together with new_assembly and
    insert_component (not several bodies in one part)."""
    doc = APP.new_document(name)
    from openswx.system import settings
    doc.units = settings.get("units")  # (Tools > Options: units of new documents)
    return doc.summary()


@command(category="document")
def open_part(path: str, history: bool = True, include_volume: bool = True) -> dict:
    """Open a document. .oswprt/.oswasm open natively; .step/.stp/.brep, IGES, Parasolid .x_t/.x_b, meshes
    (.stl, .3mf), FreeCAD .FCStd and formats added by plugins (list_file_formats) are imported as a base
    feature. .sldprt: with history (default) the feature tree is rebuilt as editable openswx features, checked
    against the file's embedded Parasolid body. A feature that cannot be rebuilt ends the editable history there
    (partial open): the features before it stay editable and the stored body comes in as one imported feature for
    the rest; feature_history.partial says where it stopped and why, and feature_history.notes why other features
    were imported or left out. When not even the first solid feature can be rebuilt, the stored body is imported
    as one feature. .sldasm: components (each part read natively) at their
    saved positions, with the common mates. Everything is read natively: openswx never uses SOLIDWORKS,
    installed or not. Rebuilding a .sldprt history can take a minute or two: started with start_job, the job's
    progress names the feature being rebuilt (feature N of M), and cancel_job stops the rebuild and opens the
    stored body as an imported part instead; reading the stored body or an assembly's components (component N
    of M) shows progress too. A file from which nothing can be opened is an error that says why. When the open
    falls back (a .sldprt whose history was asked for but not rebuilt, an .sldasm with components left out, an
    .oswasm whose part files are missing) the result has a "warning" saying what is missing. An .oswprt/.oswasm
    saved by a newer openswx, or one this user cannot write, opens view only (get_model's view_only says why):
    edits are refused, and save_part needs a path (it saves a copy). For display, set include_volume to
    false to skip uncached part volumes and assembly volume and body counts."""
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(path)
    APP.drop_throwaway()  # (an untouched Part1 made on demand gives way to the opened document)
    res = _open(p, history, include_volume)  # (a file from which nothing opens raises: an open that succeeds made a document)
    from openswx.system import recent
    recent.add(p)
    return res


def _open(p: Path, history: bool, include_volume: bool = True) -> dict:
    ext = p.suffix.lower()
    if ext == ".oswprt":
        doc = PartDocument.open(str(p), newer_ok=True)
        doc.view_only = _local_view_only(p, doc)
        APP.documents[doc.name] = doc
        APP.active = doc.name
        return doc.summary(include_volume=include_volume)
    from openswx.exchange import formats
    fmt = formats.by_extension(ext)
    if fmt is None or not fmt.open:
        raise DocumentError(f"unsupported file type {ext}"
                            + (f": {fmt.name} files can be exported but not opened" if fmt is not None else ""))
    if fmt.import_ and fmt.id != "sldprt":  # neutral formats and plugin formats: a new part with an Imported feature
        doc = APP.new_document(p.stem)
        try:
            _import_file(doc, str(p))
        except Exception:
            APP.documents.pop(doc.name, None)  # (no empty part left behind by a file that would not read)
            APP.active = next(iter(APP.documents), None)
            raise
        return doc.summary(include_volume=include_volume)
    if ext == ".oswdrw":  # a drawing document: open (or reuse) its model, then show the drawing
        data = json.loads(p.read_text(encoding="utf-8"))
        from openswx.exchange import migrate
        try:
            data = migrate.migrate(data, "openswx-drawing")
        except migrate.FormatError as exc:
            raise DocumentError(f"{p.name}: {exc}") from exc
        ref = Path(data["model"])
        model = (ref if ref.is_absolute() else p.parent / ref).resolve()
        doc = next((d for d in APP.documents.values() if getattr(d, "path", None) and Path(d.path).resolve() == model), None)
        if doc is None:
            if not model.exists():
                raise DocumentError(f"the drawing's model {model} is missing")
            _S.open_part(str(model))
            doc = APP.active_doc
        else:
            APP.active = next(n for n, d in APP.documents.items() if d is doc)
        doc.drawing = data.get("drawing") or {}
        doc.drawing_path = str(p.resolve())
        return {**doc.summary(), "open_drawing": True}
    if ext == ".oswasm":
        import json as _json
        from openswx.core.assembly import AssemblyDocument
        from openswx.exchange import migrate
        asm = AssemblyDocument(p.stem)
        asm.live_docs = APP.documents
        raw = p.read_bytes()
        data = _json.loads(raw.decode("utf-8"))
        asm.newer_format = migrate.newer(data, "openswx-assembly")
        if asm.newer_format:
            asm.newer_source = raw  # (Save a copy writes the file as it was opened: see _save_original)
        asm.load_dict(data)
        asm.path = str(p)
        missing = asm.refresh_from_files()  # (each part from its own file, as saved since)
        asm.dirty = False
        asm.view_only = _local_view_only(p, asm)
        if asm.view_only is None and asm.has_newer_parts():  # (its parts as they are: editing could rewrite them)
            asm.view_only = {"reason": "newer_format", "message": _S.VIEW_ONLY_WORDS["newer_format"]}
        APP.documents[asm.name] = asm
        APP.active = asm.name
        if missing:
            return {**asm.summary(include_volume=include_volume), "missing_files": missing,
                    "warning": "these components' part files were not found; the copies stored in the assembly are used"}
        asm.cache_source(raw)
        return asm.summary(include_volume=include_volume)
    if ext == ".slddrw":  # a SOLIDWORKS drawing: open its model natively and recreate the sheets and views
        from openswx.exchange.sw_drawing import find_model, read_drawing
        drw = read_drawing(str(p))
        model = find_model(str(p), drw["models"])
        if model is None:
            raise DocumentError(f"{p.name}: its model ({', '.join(Path(m.replace(chr(92), '/')).name for m in drw['models']) or 'none named'}) "
                                "is not beside the drawing; put the part / assembly file next to it")
        res = _S.open_part(str(model), history)
        APP.active_doc.show_drawing = True  # the UI opens the drawing editor on the next refresh
        return {**_recreate_drawing(drw), "model_file": str(model), "open_drawing": True, "model": APP.active_doc.summary(),
                "note": "sheets and views recreated from the SOLIDWORKS drawing (sheet size, view orientations, positions and scales), "
                        "dimensions placed by value on what measures them; notes and other annotations are not imported yet", "model_open": {k: v for k, v in res.items() if k != "model"}}
    if ext in (".sldprt", ".sldasm"):
        from openswx.exchange.sldprt import read_info
        from openswx.system import jobs
        info = read_info(str(p))
        native_error = None
        if ext == ".sldasm":
            try:
                asm, notes, failed = _open_sldasm_native(p)
            except jobs.Cancelled:
                raise
            except Exception as exc:  # (said in the error below)
                native_error = str(exc)
            else:
                res = {"model": asm.summary(), "geometry": "read natively (component tree + embedded Parasolid data)",
                       "notes": failed + notes, "solidworks_file": {k: v for k, v in info.items() if k != "streams"}}
                if failed:
                    n = len(failed) + len(asm.summary().get("components") or [])
                    res["warning"] = (f"{len(failed)} of {n} components could not be opened and are left out: "
                                      + "; ".join(failed[:5]) + (f"; and {len(failed) - 5} more" if len(failed) > 5 else ""))
                return res
        history_error = None
        if ext == ".sldprt" and history:
            from openswx.system import cache
            from openswx.exchange.sw_rebuild import RebuildError, rebuild_isolated
            doc = None
            ck = cache.key(str(p), "sldprt-history")
            try:  # in a child process: a kernel crash while trying candidates must not take openswx down
                hit = cache.get_json("history", ck)  # (rebuilt before: the result, or why it was not rebuilt)
                if hit is not None and not hit.get("ok"):
                    raise RebuildError(hit["error"])
                if hit is not None:
                    jobs.progress(None, "loading the history rebuilt before")
                    data, report = hit["data"], hit["report"]
                else:
                    def _progress(fraction, message):
                        jobs.progress(fraction, f"rebuilding {message}" if message and fraction is not None else message)
                    try:
                        with _S.unlocked():  # (it reads only the file: the application keeps answering meanwhile)
                            data, report = rebuild_isolated(str(p), progress=_progress)
                    except RebuildError as exc:  # (not when it ran out of time or crashed: that can go otherwise)
                        if not re.search(r"took longer|crashed", str(exc)):
                            cache.put_json("history", ck, {"ok": False, "error": str(exc)})
                        raise
                    cache.put_json("history", ck, {"ok": True, "data": data, "report": report})
                doc = APP.new_document(p.stem)
                data["name"] = doc.name
                doc.load_dict(data)
                if any(v.get("status") == "error" for v in doc.state.values()):
                    raise DocumentError("the rebuilt history does not regenerate")
                if "regenerated_volume" in report and abs((doc.body.volume if doc.body is not None else 0.0)
                                                          - report["regenerated_volume"]) > 1e-6 * max(1.0, report["regenerated_volume"]):
                    raise DocumentError("the rebuilt history regenerates to a different body")
            except Exception as exc:  # history not understood (or its rebuild cancelled): open the stored body instead
                if doc is not None:
                    APP.documents.pop(doc.name, None)
                    APP.active = next(iter(APP.documents), None)
                history_error = str(exc)
                if isinstance(exc, jobs.Cancelled):
                    jobs.handled_cancel()  # (the open goes on with the stored body: the job ends with that result)
                    history_error = "its rebuild was cancelled"
            else:
                doc._undo.clear()
                doc.path, doc.dirty = None, False
                _sw_properties(doc, info)
                return {"model": doc.summary(include_volume=include_volume),
                        "geometry": "feature history rebuilt from the file (editable)" + (
                            f" up to {report['partial']['feature']}; the stored body stands in for the rest"
                            if (report.get("partial") or {}).get("feature") else
                            "; the stored body corrects the result" if report.get("partial") else ""),
                        "feature_history": {"features": report["features"],
                                            "volume_mm3": round(report["volume"], 6),
                                            "stored_volume_mm3": round(report["stored_volume"], 6),
                                            "not_rebuilt": report["skipped"],
                                            "imported_geometry": report.get("imported", []),
                                            # partial open: where the editable history stops and why (the stored
                                            # body stands in for the rest); why features are imported or left out
                                            **({"partial": report["partial"]} if report.get("partial") else {}),
                                            **({"notes": report["notes"]} if report.get("notes") else {})},
                        "solidworks_file": {k: v for k, v in info.items() if k != "streams"}}
        if ext == ".sldprt":
            jobs.progress(None, "reading the stored body")
            before = APP.active
            doc = APP.new_document(p.stem)
            try:
                feat = _import_file(doc, str(p))
            except Exception as exc:  # unsupported geometry: said in the error below
                APP.documents.pop(doc.name, None)
                APP.active = before if before in APP.documents else next(iter(APP.documents), None)
                if isinstance(exc, jobs.Cancelled):
                    raise
                native_error = str(exc)
            else:
                if history_error:  # (kept on the feature, so the feature tree says so for as long as the part is open
                    # and after it is saved: the warning below is only seen once)
                    feat["params"]["history_not_rebuilt"] = history_error
                _sw_properties(doc, info)
                res = {"model": doc.summary(include_volume=include_volume), "geometry": "read natively from the embedded Parasolid data",
                       "notes": feat["params"].get("notes", []) + ([f"feature history not rebuilt: {history_error}"]
                                                                   if history_error else []),
                       "solidworks_file": {k: v for k, v in info.items() if k != "streams"}}
                if history_error:  # (asked for the history and did not get it: the user must hear so)
                    res["warning"] = (f"Opened the body stored in {p.name}; its feature history was not rebuilt "
                                      f"({history_error}), so the part has one imported feature instead of editable ones.")
                return res
        # nothing could be opened: an error, never an "ok" with no document (issue #54)
        raise DocumentError(f"{p.name} could not be opened: {native_error or 'no geometry was found in it'}")
    raise DocumentError(f"unsupported file type {ext}")


def _local_view_only(p: Path, doc) -> dict | None:
    """Why a native file just opened is view only (session.view_only), or None: a newer format than this openswx
    reads (saving it with older rules could lose what the newer version added), or a file this user cannot write."""
    import os
    if getattr(doc, "newer_format", None):
        return {"reason": "newer_format", "message": _S.VIEW_ONLY_WORDS["newer_format"]}
    if not os.access(p, os.W_OK):
        return {"reason": "read_only_file", "message": _S.VIEW_ONLY_WORDS["read_only_file"]}
    return None


def _save_original(d, target: Path, content: dict | None) -> str:
    """Save a copy of a document of a newer format: its original, never this version's reading of it (which fills in
    defaults and coerces values by this version's rules, then would carry the newer version's marker). `content`:
    a cloud part's content as the server had it (a dict), or a local file's bytes as they were read when it was
    opened; failing both, the file it was opened from, copied byte for byte."""
    import shutil
    ext = ".oswasm" if getattr(d, "kind", "part") == "assembly" else ".oswprt"
    from openswx.system import safefile
    target = safefile.with_ext(target, ext)
    if isinstance(content, bytes):
        safefile.write_bytes(target, content)
    elif content is not None:
        safefile.write_text(target, json.dumps(content, indent=1))
    elif getattr(d, "path", None) and Path(d.path).is_file():
        shutil.copyfile(d.path, target)
    else:
        raise DocumentError(f"{d.name} was made with a newer openswx and its original content is not available here, "
                            f"so no copy can be saved without changing it; update openswx")
    return str(target)


def _newer_source(d):
    """What Save a copy of a view-only document of a newer format writes (see _save_original): the content kept when
    it was opened (a local file's bytes) or when its cloud part stopped syncing (the server's content). If that could
    not be kept then (an imported body not readable at that moment), it is tried again now."""
    src = getattr(d, "newer_source", None)
    c = getattr(d, "_collab", None)
    if src is None and c is not None:
        try:
            src = d.newer_source = c.original_content()
        except Exception:  # noqa: BLE001 - still not readable: _save_original says no copy can be saved
            src = None
    return src


def _same_file(a: Path, b) -> bool:
    import os
    if b is None:
        return False
    try:
        return a.exists() and os.path.samefile(a, b)
    except OSError:
        return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


@command(category="document")
def save_part(path: str | None = None) -> dict:
    """Save the active document (part .oswprt or assembly .oswasm). path: the file to write (Save As); the
    extension is added when missing. Without path the document is written to the file it was opened from or last
    saved to; a document never saved to a file needs a path, and gets an error that says so. Later saves without
    path go to the file last written. A cloud part (live collaboration) is kept by its server and needs no
    saving: with a path, this writes a local copy of it, and it stays the cloud part. A view-only file (get_model's
    view_only) is never saved over: without a path (or with its own) this is refused, and with another path it
    writes a copy ("copy": true) and the open document stays the view-only one. Returns {"saved": path}."""
    d = APP.active_doc
    c = getattr(d, "_collab", None)
    vo = getattr(d, "view_only", None) if c is None or getattr(c, "closed", True) else None
    if vo is not None:
        from openswx.system import safefile
        ext = ".oswasm" if getattr(d, "kind", "part") == "assembly" else ".oswprt"
        target = safefile.with_ext(path, ext) if path else None
        if target is None or _same_file(target, getattr(d, "path", None)):
            raise DocumentError(f"{d.name} is view only: {vo['message']} It is never saved over; give a path to "
                                f"save a copy (Save As)")
        if vo["reason"] == "newer_format" and (getattr(d, "newer_format", None) or _newer_source(d) is not None):
            saved = _save_original(d, target, _newer_source(d))
        else:
            saved = d.save_copy(str(target))
        from openswx.system import recent
        recent.add(saved)
        return {"saved": saved, "copy": True}
    if c is not None and not getattr(c, "closed", True):
        if not path:
            raise DocumentError("cloud parts save automatically (every change goes to the server); give a path to "
                                "save a local copy")
        if _S.newer_format(d):  # (the server's content as it is: see _save_original)
            saved = _save_original(d, Path(path), c.original_content())
        else:
            saved = d.save_copy(path)
        from openswx.system import recent
        recent.add(saved)
        return {"saved": saved, "copy": True}
    if not path and not getattr(d, "path", None):
        kind = getattr(d, "kind", "part")
        raise DocumentError(f"{d.name} has never been saved to a file, so there is nowhere to save it: give the "
                            f"path argument (the file to write, e.g. {d.name}{'.oswasm' if kind == 'assembly' else '.oswprt'})")
    saved = d.save(path)
    if APP.active != d.name:
        APP.documents[d.name] = APP.documents.pop(APP.active)
        APP.active = d.name
    from openswx.system import recent
    recent.add(saved)
    return {"saved": saved}


@command(mutates=False, category="document")
def recent_files() -> dict:
    """Recently opened or saved documents, newest first (at most 15). A local file: path, name, folder, kind,
    when (opened_at), and whether the file still exists; open it with open_part(path). A cloud part (cloud:
    true, path: null): doc_id, name, folder (where it is in the Cloud: organisation, project, folders), server,
    kind, when; it keeps its entry when it is renamed or moved, and opens with collab_open(doc_id)."""
    from openswx.system import recent
    return {"recent": recent.entries()}


@command(mutates=False, category="document", mcp=False)
def clear_recent_files(path: str | None = None, doc_id: str | None = None) -> dict:
    """Forget one recent file (path), one recent cloud part (doc_id), or the whole list (neither). The files and
    cloud parts themselves are not touched."""
    from openswx.system import recent
    if path is None and doc_id is None:
        recent.clear()
    else:
        recent.remove(path=path, doc_id=doc_id)
    return {"recent": recent.entries()}


@command(category="document")
def save_drawing_document(path: str | None = None) -> dict:
    """Save the drawing as its own document (.oswdrw, like a SOLIDWORKS .slddrw) that refers to its part /
    assembly file by a relative path (save the model first); opening it opens the model with this drawing."""
    import os
    d = APP.active_doc
    if not getattr(d, "drawing", None):
        raise DocumentError("this document has no drawing yet (start one with drawing_new)")
    if not getattr(d, "path", None):
        raise DocumentError("save the part / assembly first: the drawing refers to its file")
    model = Path(d.path).resolve()
    dp = Path(path or getattr(d, "drawing_path", None) or model.with_suffix(".oswdrw")).resolve()
    try:
        ref = os.path.relpath(model, dp.parent)
    except ValueError:  # another drive: keep the full path
        ref = str(model)
    from openswx.system import safefile
    safefile.write_text(dp, json.dumps({"format": "openswx-drawing", "version": 1, "model": ref, "drawing": d.drawing}, indent=1))
    d.drawing_path = str(dp)
    return {"saved": str(dp), "model": str(model)}


@command(mutates=False, category="document")
def list_documents() -> dict:
    """List the open documents and which one is active. Returns {"active": name, "documents": [{"name", "path"
    (the file, or null if never saved), "dirty" (unsaved changes), "kind" ("part" or "assembly"), "drawing" (true
    when a drawing document is open on it)}]}, in the order they were opened."""
    return {"active": APP.active, "documents": [
        {"name": n, "path": d.path, "dirty": d.dirty, "kind": getattr(d, "kind", "part"), "drawing": bool(getattr(d, "drawing_path", None))}
        for n, d in APP.documents.items()]}


@command(category="document")
def activate_document(name: str, include_volume: bool = True) -> dict:
    """Make an open document the active one (its tab in the window): the one later commands act on. `name` is a
    document name from list_documents, e.g. a part to edit, then the assembly it is in. Returns its summary.
    Set include_volume to false for display to skip uncached part volumes and assembly volume and body counts."""
    if name not in APP.documents:
        raise DocumentError(f"no open document {name!r}")
    d = APP.documents[name]
    if getattr(d, "kind", "part") == "assembly" and not d.cloud:
        d.follow_edits()
    summary = d.summary(include_volume=include_volume)
    APP.active = name
    return summary


@command(category="document")
def close_document(name: str | None = None) -> dict:
    """Close a document (default: the active one). Unsaved changes are discarded, except that with "Save local
    parts automatically" on, a local part with a file is written before it closes."""
    name = name or APP.active
    from openswx.system import autosave
    autosave.flush(APP, APP.documents.get(name))  # (a pending local autosave is written first; off: nothing)
    closed = APP.documents.pop(name, None)
    if getattr(closed, "kind", "part") == "part" and getattr(closed, "path", None):
        for d in APP.documents.values():
            if getattr(d, "kind", "part") == "assembly" and not d.cloud:
                d.file_closed(closed.path, name)
    APP.active = next(iter(APP.documents), None)
    if isinstance(APP.context, dict) and isinstance(APP.context.get("cloud"), dict):
        from openswx.collab.commands_collab import settle_cloud_context
        settle_cloud_context()  # (the part edited in a cloud assembly's context closed: as a return)
    return _S.list_documents.__wrapped__()


@command(category="document")
def import_file(path: str) -> dict:
    """Import a STEP (.step/.stp), IGES, BREP, Parasolid (.x_t/.x_b), SOLIDWORKS part (.sldprt, read natively),
    a closed triangle mesh (.stl, .3mf: becomes a faceted solid) or a file of a format a plugin added
    (list_file_formats shows them all) into the active part as an Imported feature."""
    feat = _import_file(APP.doc, path)
    return {"feature": feat["name"], "model": APP.doc.summary()}


@command(mutates=False, category="document")
def export_file(path: str, format: str | None = None) -> dict:
    """Export the active part's (or assembly's) bodies to a file. format: "step", "iges" (solids), "stl", "3mf"
    (3D printing), "gltf" / "glb" (web / visualisation), "brep", "x_t" (Parasolid text: opens in SOLIDWORKS and
    other Parasolid-based CAD), or the id of a format a plugin added (list_file_formats lists every export);
    without format it is inferred from the path's extension. Returns {"exported": path, "format": id}."""
    from build123d import export_brep, export_gltf, export_step, export_stl
    from openswx.exchange import formats
    body = APP.active_doc.body
    if body is None:
        raise DocumentError("nothing to export: the part has no body")
    key = (format or Path(path).suffix).lower().lstrip(".")
    spec = formats.by_id("x_t" if key == "xt" else key) if key else None
    if spec is None or not spec.export:
        raise DocumentError(f"unsupported export format {key!r}; exports: {', '.join(f.id for f in formats.all_formats() if f.export)}")
    fmt = spec.id
    from openswx.system import safefile
    safefile.check_writable(path)  # (several writers below only return False, or nothing, when they cannot write)
    ok = True
    if spec.plugin:
        try:
            spec.writer(body, str(path))
        except DocumentError:
            raise
        except Exception as exc:  # noqa: BLE001 - a plugin's own error, reported with its name
            raise DocumentError(f"{spec.name} writer (plugin {spec.plugin}) failed: {type(exc).__name__}: {exc}") from exc
    elif fmt == "step":
        ok = export_step(body, path)
    elif fmt == "iges":
        from nanocct.IGESControl import IGESControl_Writer
        w = IGESControl_Writer("MM", 1)  # 1: BRep solids (faces, shells and solids kept)
        w.AddShape(body.wrapped)
        w.ComputeModel()
        if not w.Write(str(path)):
            raise DocumentError("IGES export failed")
    elif fmt == "3mf":
        from build123d import Mesher
        m = Mesher()
        m.add_shape(body, linear_deflection=0.01, angular_deflection=0.1)
        m.write(str(path))
    elif fmt in ("gltf", "glb"):
        ok = export_gltf(body, str(path), binary=fmt == "glb", linear_deflection=0.01, angular_deflection=0.1)
    elif fmt == "stl":
        ok = export_stl(body, path, tolerance=0.01, angular_tolerance=0.1)
    elif fmt == "brep":
        ok = export_brep(body, path)
    elif fmt == "x_t":
        from openswx.exchange.parasolid_write import XTWriteError, write_xt
        try:
            write_xt(body, path)
        except XTWriteError as exc:
            raise DocumentError(f"Parasolid export: {exc}") from exc
    else:
        raise DocumentError(f"unsupported export format {fmt!r}")
    if ok is False or not Path(path).is_file():
        raise DocumentError(f"the {spec.name} file could not be written: '{Path(path)}'")
    return {"exported": str(Path(path).resolve()), "format": fmt}


@command(mutates=False, category="document")
def list_file_formats() -> dict:
    """The file formats openswx can open (open_part), import into a part (import_file) and export (export_file),
    including those added by plugins. Returns {"formats": [{"id", "name", "extensions", "open", "import",
    "export", "native", "plugin"}], "open": [extensions], "import": [...], "export": [...]}; "id" is what
    export_file takes as format, "plugin" names the plugin that added the format (null: built in)."""
    from openswx.exchange import formats
    return formats.describe()


@command(mutates=False, category="query")
def get_model(include_volume: bool = True) -> dict:
    """Summary of the active document. Parts: FeatureManager tree (with status/errors), rollback, bodies,
    volume, configurations. Assemblies (kind='assembly'): components with positions/DOF and mates. A cloud part
    (live collaboration) also has cloud_document_id: its document id, the key of its entry in collab_status.
    view_only: null, or why the document can only be looked at ({"reason": "viewer" | "read_only" | "newer_format"
    | "held" | "read_only_file", "message": the words the page's banner shows}); its edits are refused with them.
    open_marks: spots the user circled for you that are not dealt with yet (see list_marks).
    reference_photos: ids of the photos to model from (list_reference_photos).
    Set include_volume to false for display to skip uncached part volumes and assembly volume and body counts."""
    out = APP.active_doc.summary(include_volume=include_volume)
    out["view_only"] = _S.view_only(APP.active_doc)
    c = getattr(APP.active_doc, "_collab", None)
    if c is not None and not c.closed:
        out["cloud_document_id"] = c.doc_id
    if APP.is_throwaway(APP.active_doc):  # (the untouched part made on demand: the window may show Home over it)
        out["throwaway"] = True
    if getattr(APP.active_doc, "drawing_path", None):
        out["drawing_document"] = APP.active_doc.drawing_path
    if getattr(APP.active_doc, "show_drawing", False):  # once, after a SOLIDWORKS drawing was opened
        out["show_drawing"] = True
        APP.active_doc.show_drawing = False
    waiting = [m["id"] for m in getattr(APP.active_doc, "marks", ()) if not m["done"]]
    if waiting:
        out["open_marks"] = waiting
    if getattr(APP.active_doc, "photos", None):
        from openswx.commands.photos import usable
        out["reference_photos"] = [p["id"] for p in APP.active_doc.photos if usable(p)]
    ctx = _context_now()
    if ctx and ctx["part"] == APP.active:
        out["in_context"] = {"assembly": ctx["assembly"], "component": ctx["component"]}
    return out


@command(mutates=False, category="query")
def get_feature(name: str) -> dict:
    """Full definition of one feature (parameters, rebuild state; sketches include geometry,
    relations, dimensions and solve status)."""
    return APP.doc.feature_detail(name)


@command(mutates=False, category="query")
def get_topology() -> dict:
    """List current faces and edges with ids (Face0.., Edge0..), type, a point on each, normals,
    areas/lengths and radii. Use the ids for fillet, chamfer, shell, hole, sketch-on-face, etc.
    Ids are only valid until the next model change; `name`, where present, stays valid across edits
    (a face is named after the feature and sketch entity that made it, an edge 'faceA|faceB' after the two
    faces it lies between) and is accepted wherever an id is. In assemblies ids are 'Component/Face#'."""
    return APP.active_doc.topology()


@command(mutates=False, category="query")
def get_mass_properties() -> dict:
    """Mass properties of the active part or assembly (mm, g): volume, surface area, mass, centre of mass,
    inertia tensor at the centre of mass, bounding box and topology counts."""
    d = APP.active_doc
    if getattr(d, "kind", "part") == "assembly":
        return d.mass_properties()
    return mass_properties(d.body, d.material["density"])


@command(mutates=False, category="query")
def list_end_conditions() -> dict:
    """End conditions accepted by extrude/cut/hole, with their SOLIDWORKS swEndConditions_e values."""
    from openswx.core.features import SUPPORTED_END_CONDITIONS
    return {k: {"sw_value": v, "supported": k in SUPPORTED_END_CONDITIONS} for k, v in END_CONDITIONS.items()}


@command(mutates=False, category="query", mcp=False)
def get_mesh() -> dict:
    """The active document's display mesh for the viewport: triangles per face (with face ids), edge polylines,
    sketch, plane and reference-geometry overlays."""
    m = APP.active_doc.mesh()
    ctx = _context_now()
    if ctx and ctx["part"] == APP.active:
        m["context"] = _context_meshes(APP.documents[ctx["assembly"]], ctx["component"])
    return m


@command(mutates=False, category="query")
def get_activity(limit: int = 30) -> dict:
    """Recent command log (from the UI and from agents)."""
    return {"version": APP.version, "log": APP.log[-limit:]}


@command(mutates=False, category="query")
def measure(a: str, b: str) -> dict:
    """Minimum distance between two selections (Face#/Edge# ids)."""
    body = APP.doc.body
    if body is None:
        raise DocumentError("the part has no body")

    def pick(s):
        from openswx.core.geom import resolve_edge, resolve_face
        if _is_edge_sel(s):
            return resolve_edge(body, _edge(APP.doc, s))
        if _is_face_sel(s):
            return resolve_face(body, _face(APP.doc, s))
        raise DocumentError(f"cannot measure {s!r}")
    sa, sb = pick(a), pick(b)
    return {"distance": sa.distance_to(sb), "a": a, "b": b}


@command(category="view")
def save_named_view(name: str, quaternion: list[float], target: Vec3, height: float, perspective: bool = False) -> dict:
    """Orientation dialog New View: save the current view (camera orientation quaternion [x, y, z, w], the
    point it looks at and the height of the view in mm) under a name, kept with the document."""
    doc = APP.active_doc
    if not name.strip():
        raise DocumentError("give the view a name")
    if name.strip().lower() in ("front", "back", "left", "right", "top", "bottom", "isometric", "trimetric", "dimetric"):
        raise DocumentError(f"{name!r} is a standard view")
    doc._checkpoint()
    views = getattr(doc, "named_views", None)
    if views is None:
        views = doc.named_views = {}
    views[name.strip()] = {"q": [float(v) for v in quaternion], "t": [float(v) for v in target], "h": float(height),
                           "perspective": bool(perspective)}
    doc.dirty = True
    return {"named_views": views}


@command(category="view")
def delete_named_view(name: str) -> dict:
    """Delete a saved view."""
    doc = APP.active_doc
    views = getattr(doc, "named_views", {}) or {}
    if name not in views:
        raise DocumentError(f"no saved view {name!r}")
    doc._checkpoint()
    del views[name]
    doc.dirty = True
    return {"named_views": views}


@command(mutates=False, category="query")
def face_features() -> dict:
    """Which feature made each face of the part: {"Face3": "Boss-Extrude1", ...} (assemblies: empty)."""
    doc = APP.active_doc
    return {"faces": doc.face_features() if hasattr(doc, "face_features") else {}}


@command(mutates=False, category="query")
def measure_items(items: list[str | Vec3]) -> dict:
    """Measure: one item gives its size (face area, radius/diameter, edge length,
    vertex XYZ); two give the minimum distance, the centre distance of circles/cylinders (parallel cylinders:
    square to their axes), dX/dY/dZ and the angle in degrees between planar faces, straight edges and cylinder
    axes (an edge or axis against a face: from the face, 90 = perpendicular to it). Items: Face#/Edge# ids (Component/Face# in an assembly) or
    [x, y, z] vertices."""
    import numpy as _np
    got = [_measure_item(i) for i in items]
    out = {"items": [g[1] for g in got]}
    if len(got) == 2:
        (sa, ia), (sb, ib) = got
        out["distance"] = sa.distance_to(sb)
        ref = lambda i: i.get("center") or i.get("point")
        pa, pb = ref(ia), ref(ib)
        if pa and pb:
            d = _np.array(pb) - _np.array(pa)
            if ia.get("axis") and ib.get("axis"):  # (each centre is any point of its axis: leave out the way along)
                u = _np.array(ia["axis"]) / _np.linalg.norm(ia["axis"])
                if _np.linalg.norm(_np.cross(u, ib["axis"])) < 1e-9 * _np.linalg.norm(ib["axis"]):
                    d = d - u * float(d @ u)
            out["center_distance" if ("center" in ia or "center" in ib) else "point_distance"] = float(_np.linalg.norm(d))
            out["dx"], out["dy"], out["dz"] = (float(v) for v in d)
        da = ia.get("normal") or ia.get("direction") or ia.get("axis")
        db = ib.get("normal") or ib.get("direction") or ib.get("axis")
        if da and db:
            c = abs(float(_np.dot(da, db)) / (_np.linalg.norm(da) * _np.linalg.norm(db)))
            out["angle"] = math.degrees(math.acos(min(1.0, c)))
            if ("normal" in ia) != ("normal" in ib):  # a line against a face: the normal is square to the face
                out["angle"] = 90.0 - out["angle"]
            if c > 1 - 1e-9 and "normal" in ia and "normal" in ib:  # parallel planes: their separation
                out["normal_distance"] = abs(float(_np.dot(_np.array(list(sb.center())) - _np.array(list(sa.center())), da)))
    return out


@command(category="edit")
def undo() -> dict:
    """Undo the last change to the active document. In a cloud document (live collaboration) this takes back
    your own last change only, and is refused when someone has changed the same thing since."""
    alt = _S.redirected("undo", APP.active_doc) if _S.COMMAND_HOOKS else None
    if alt is not None:
        return alt
    APP.active_doc.undo(); return APP.active_doc.summary()


@command(category="edit")
def redo() -> dict:
    """Redo the last undone change."""
    alt = _S.redirected("redo", APP.active_doc) if _S.COMMAND_HOOKS else None
    if alt is not None:
        return alt
    APP.active_doc.redo(); return APP.active_doc.summary()


@command(category="edit")
def rebuild() -> dict:
    """Force a full rebuild (Ctrl+Q)."""
    return {"rebuild": APP.doc.rebuild(), "model": APP.doc.summary()}


@command(category="edit")
def edit_feature(name: str, params: dict) -> dict:
    """Change parameters of an existing feature (merged into its current parameters), e.g.
    edit_feature('Boss-Extrude1', {'depth': 25}). The model rebuilds; invalid edits are rejected."""
    APP.doc.edit_feature(name, params)
    return APP.doc.summary()


@command(category="edit", mcp=False)
def redefine_feature(name: str, command_name: str, args: dict) -> dict:
    """Re-define a feature using the creation command's arguments (used by the UI's Edit Feature).
    The command runs on a scratch copy to translate selections into parameters."""
    meta = COMMANDS.get(command_name)
    linked = (meta is not None and meta["mutates"] and meta["category"] in _S.FEATURE_CATEGORIES
              and command_name in _S.FILE_ARGS)  # (Insert Part, Mirror Part: a feature that names a file)
    if not (_S.feature_command(command_name) or (linked and not getattr(_TL, "preview", False))):
        raise DocumentError(f"{command_name!r} cannot redefine a feature (only commands that make one can"
                            f"{'; and a preview never reads files' if linked else ''})")
    if linked and getattr(_TL, "origin", "agent") == "agent":
        _S._check_workspace(command_name, args)  # (as if called itself: an agent stays in its workspace)
    doc = APP.doc
    target = doc.find(name)
    scratch = PartDocument(doc.name)
    scratch.load_dict(doc.to_dict())
    # selections resolve against the model as it was before this feature (e.g. Delete Face's faces are gone after it)
    idx = scratch.index(name)
    if scratch.rollback is None or scratch.rollback > idx:
        scratch.rollback = idx
        scratch.rebuild()
    key = APP.active
    APP.documents[key] = scratch
    was_preview = getattr(_TL, "preview", False)  # (itself previewed, by the Edit Feature panel: it stays one)
    _TL.preview = True
    try:
        COMMANDS[command_name]["fn"](**args)
        new_params = scratch.features[-1 if scratch.rollback is None else scratch.rollback - 1]["params"]
    finally:
        _TL.preview = was_preview
        APP.documents[key] = doc
    if target["type"] == "sketch":
        raise DocumentError("use the sketch tools to edit a sketch")
    doc.edit_feature(name, new_params, replace=True)
    return doc.summary()


@command(category="edit")
def delete_feature(name: str, delete_absorbed_sketch: bool = True) -> dict:
    """Delete a feature by name (e.g. 'Boss-Extrude1'). delete_absorbed_sketch=True (default) also deletes the
    sketch it absorbed (the sketch that defines it); False keeps the sketch. Returns what was removed."""
    removed = APP.doc.delete_feature(name, delete_absorbed_sketch)
    return {"removed": removed, "model": APP.doc.summary()}


@command(mutates=False, category="configurations")
def get_design_table() -> dict:
    """The part's design table: columns (dimension names such as 'D1@Sketch1' / 'Boss-Extrude1.depth', or
    '$STATE@Feature') and a row per configuration."""
    return APP.doc.get_design_table()


@command(category="configurations")
def apply_design_table(columns: list[str], rows: list[dict]) -> dict:
    """Design Table: rows [{'name': configuration, 'values': [cell per column]}] create or update
    configurations; '$STATE@Feature' cells are 'S' (suppressed) or 'U'; empty cells keep the base value."""
    made = APP.doc.apply_design_table(columns, rows)
    return {"created": made, "model": APP.doc.summary()}


@command(category="configurations")
def delete_design_table() -> dict:
    """Delete the design table; the configurations it made stay."""
    APP.doc.delete_design_table()
    return APP.doc.summary()


@command(category="edit")
def reorder_feature(name: str, after: str | None = None) -> dict:
    """Move a feature (with the sketches it consumes) in the FeatureManager to just after `after` (None: the
    top). Refused when the feature would come before something it references, or vice versa."""
    APP.doc.reorder(name, after)
    return APP.doc.summary()


@command(category="edit")
def add_folder(name: str, features: list[str]) -> dict:
    """FeatureManager Add to New Folder: group the given features under a folder (display only)."""
    APP.doc.add_folder(name, features)
    return APP.doc.summary()


@command(category="edit")
def remove_folder(name: str) -> dict:
    """Dissolve a FeatureManager folder; its features stay in the tree."""
    APP.doc.remove_folder(name)
    return APP.doc.summary()


@command(category="edit")
def rename_feature(name: str, new_name: str) -> dict:
    """Rename a feature; references from other features are updated."""
    APP.doc.rename(name, new_name)
    return APP.doc.summary()


@command(category="edit")
def suppress_feature(name: str, suppressed: bool = True, configuration: str | None = None) -> dict:
    """Suppress (or unsuppress) a feature in a configuration (default: the active one)."""
    APP.doc.set_suppressed(name, suppressed, configuration)
    return APP.doc.summary()


@command(category="equations")
def set_global_variable(name: str, expression: str | float) -> dict:
    """Create or change a global variable (Equations > Global Variables), e.g. ('width', 120) or
    ('half', '"width"/2'). Use it in equations as "width"."""
    APP.doc.set_variable(name, expression)
    return APP.doc.equations()


@command(category="equations")
def delete_global_variable(name: str) -> dict:
    """Delete a global variable."""
    APP.doc.delete_variable(name)
    return APP.doc.equations()


@command(category="equations")
def set_equation(target: str, expression: str) -> dict:
    """Drive a dimension with an equation (SOLIDWORKS syntax): target 'D1@Sketch1' (sketch dimension) or
    'D1@Boss-Extrude1' (feature dimension: extrude D1=depth, revolve D1=angle, fillet D1=radius, shell
    D1=thickness, hole D1=diameter/D2=depth, pattern D1=spacing/D2=count, plane D1=offset). Expression may
    use global variables and other dimensions in quotes, + - * / ^, sin/cos/tan (degrees), sqrt, min, max."""
    APP.doc.set_equation(target, expression)
    return APP.doc.equations()


@command(category="equations")
def clear_equation(target: str) -> dict:
    """Remove the equation driving a dimension (it keeps its current value)."""
    APP.doc.clear_equation(target)
    return APP.doc.equations()


@command(mutates=False, category="equations")
def get_equations() -> dict:
    """List global variables, equations and the current value of every named dimension (D#@Feature)."""
    return APP.doc.equations()


@command(category="configurations")
def add_configuration(name: str, copy_from: str | None = None, derived_from: str | None = None) -> dict:
    """Add a configuration (copying suppression states/overrides from `copy_from`, default the active one)
    and make it active. Parts: per-configuration feature suppression and dimension values. Assemblies:
    per-configuration component suppression (suppress_component) and mate values (edit_mate while the
    configuration is active). derived_from (parts): instead of a copy, a derived configuration - it follows
    that parent's suppression states and values wherever it has none of its own, and keeps following when
    the parent changes."""
    if derived_from is not None:
        if getattr(APP.active_doc, "kind", "part") != "part":
            raise DocumentError("derived configurations are for parts")
        APP.active_doc.add_configuration(name, derived_from=derived_from)
        return APP.active_doc.summary()
    APP.active_doc.add_configuration(name, copy_from)  # (parts and assemblies both have configurations)
    return APP.active_doc.summary()


@command(category="configurations")
def activate_configuration(name: str) -> dict:
    """Show a configuration (ConfigurationManager double-click)."""
    APP.active_doc.activate_configuration(name)
    return APP.active_doc.summary()


@command(category="configurations")
def delete_configuration(name: str) -> dict:
    """Delete a configuration (not Default)."""
    APP.active_doc.delete_configuration(name)
    return APP.active_doc.summary()


@command(category="configurations")
def set_configuration_value(configuration: str, target: str, value: float | str) -> dict:
    """Override a dimension in one configuration, e.g. ('Long', 'D1@Boss-Extrude1', 80)."""
    APP.doc.set_configuration_value(configuration, target, value)
    return APP.doc.summary()


@command(mutates=False, category="document")
def export_bom(path: str) -> dict:
    """Export the active assembly's bill of materials as CSV (item, part number, description, quantity)."""
    import csv
    rows = _S.assembly_bom()["bom"]
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["ITEM NO.", "PART NUMBER", "DESCRIPTION", "QTY."])
        for r in rows:
            w.writerow([r["item"], r["part_number"], r["description"], r["qty"]])
    return {"path": path, "rows": len(rows)}


@command(category="edit")
def rollback(to_feature: str | None = None) -> dict:
    """Move the rollback bar to just below `to_feature`; omit to roll forward to the end."""
    APP.doc.rollback_to(to_feature)
    return APP.doc.summary()


@command(category="edit")
def set_material(name: str, density_kg_m3: float | None = None, properties: dict | None = None) -> dict:
    """Assign a material. Library names (see list_materials, e.g. 'AISI 1020', '6061-T6 (SS)', 'ABS') bring
    their density, elastic modulus, Poisson ratio, strengths and colour; any other name needs a density.
    properties overrides any of: elastic_modulus, poisson, yield_strength, tensile_strength (MPa),
    thermal_conductivity, specific_heat, color."""
    APP.doc.set_material(name, density_kg_m3, properties)
    return APP.doc.summary()


@command(category="document")
def save_custom_material(name: str, properties: dict) -> dict:
    """Save a material to the user's Custom Materials library (kept across documents): density (kg/m^3)
    is required; elastic_modulus, poisson, yield_strength, tensile_strength, thermal_conductivity,
    specific_heat, color optional."""
    from openswx.core.materials import save_custom_material as _save
    try:
        return {"material": _save(name, properties)}
    except ValueError as exc:
        raise DocumentError(str(exc)) from exc


@command(category="document")
def delete_custom_material(name: str) -> dict:
    """Remove a material from the Custom Materials library."""
    from openswx.core.materials import delete_custom_material as _del
    try:
        _del(name)
    except ValueError as exc:
        raise DocumentError(str(exc)) from exc
    return {"deleted": name}


@command(mutates=False, category="query")
def list_materials(category: str | None = None) -> dict:
    """The material library: density (kg/m^3), elastic modulus/yield/tensile strength (MPa), Poisson ratio,
    thermal conductivity (W/m K) and default colour, grouped by category."""
    from openswx.core.materials import library
    lib = library()
    return {n: m for n, m in lib.items() if category is None or m["category"].lower() == category.lower()}


@command(category="edit")
def set_appearance(color: str | None, target: Literal["part", "feature", "face"] = "part",
                   feature: str | None = None, face: str | None = None) -> dict:
    """Appearance: colour ('#rrggbb', or null to clear) the whole part, a feature's faces (`feature`) or one
    face (`face` 'FaceN'). Face colours beat feature colours, which beat the part colour."""
    doc = APP.doc
    ref = feature if target == "feature" else _face(doc, face) if target == "face" and face else None
    if target != "part" and ref is None:
        raise DocumentError(f"give the {target} to colour")
    doc.set_appearance(color, target, ref)
    return doc.summary()


@command(category="edit")
def set_custom_property(name: str, value: str | None) -> dict:
    """File > Properties: set a custom property (e.g. 'Description', 'PartNo', 'Author'); value null deletes
    it. Drawings use Description/PartNo/Author in the title block and BOM."""
    doc = APP.doc
    doc._checkpoint()
    if value is None:
        doc.properties.pop(name, None)
    else:
        doc.properties[name] = str(value)
    doc.revision += 1
    return {"properties": doc.properties}


@command(category="edit")
def set_units(units: Literal["mm", "cm", "m", "in", "ft"]) -> dict:
    """Document units (display in the UI and drawings). The API always takes and returns millimetres."""
    doc = APP.doc
    doc._checkpoint()
    doc.units = units
    doc.revision += 1
    return doc.summary()


@command(mutates=False, category="query")
def parent_child(name: str) -> dict:
    """Parent/Child relationships of a feature: the features it references (parents) and the features that
    reference it (children)."""
    doc = APP.doc
    feat = doc.find(name)
    names = {f["name"] for f in doc.features}

    def refs(v) -> set[str]:
        if isinstance(v, str):
            base = v.split("/")[0]
            return {base} if base in names else set()
        if isinstance(v, dict):
            return set().union(*(refs(x) for x in v.values())) if v else set()
        if isinstance(v, (list, tuple)):
            return set().union(*(refs(x) for x in v)) if v else set()
        return set()
    parents = sorted(refs(feat["params"]) - {feat["name"]}, key=doc.index)
    children = [f["name"] for f in doc.features if f is not feat and feat["name"] in refs(f["params"])]
    return {"feature": feat["name"], "parents": parents, "children": children}


@command(mutates=False, category="query")
def get_view_image(view: Literal["isometric", "front", "back", "top", "bottom", "left", "right", "trimetric"] = "isometric",
                   width: int = 800, height: int = 600, show_edges: bool = True) -> dict:
    """Render the active part to a PNG (base64) from a standard view, for visual checks."""
    from openswx.analysis.render import render_png
    png = render_png(APP.doc, view=view, width=width, height=height, edges=show_edges)
    import base64
    return {"png_base64": base64.b64encode(png).decode(), "view": view, "width": width, "height": height}
