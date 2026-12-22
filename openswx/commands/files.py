"""The file tree as commands, for the page and for MCP agents: roots, listing, new folders, rename, move,
delete and open, over the providers of openswx/files (Local folders, and the Cloud).

Entries come back as plain dicts (`can` a sorted list, `path` a list). A provider may talk to the collaboration
server; the command lock is let go while it does, so another command is never held up by a slow
server (the Cloud provider does it around each request). Opening one runs with the lock.

A Local file open in this openswx follows a rename or move made here and cannot be deleted from here. One open
in another openswx window (another process) is not known here: renamed, moved or deleted from this window, that
window keeps its old path, and its next save writes the file there again.
"""
from __future__ import annotations

import dataclasses
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Literal

from openswx.core.document import DocumentError
from openswx.session import APP, command
from openswx.system.browser import child_env

__all__ = ["files_roots", "files_list", "files_mkdir", "files_rename", "files_move", "files_copy", "files_delete",
           "files_open", "files_reveal"]


def _plain(e) -> dict:
    return {k: sorted(v) if isinstance(v, frozenset) else list(v) if isinstance(v, tuple) else v
            for k, v in dataclasses.asdict(e).items()}


def _root(root_id: str):
    from openswx import files
    roots = files.roots()
    for r in roots:
        if r.id == root_id:
            return r
    raise DocumentError(f"no file root {root_id!r}; files_roots lists them: " + ", ".join(r.id for r in roots))


def _target(prov, key) -> Path | None:
    """The file or folder a Local key names, resolved; None for a provider that is not on this disk, and for a
    link (renaming, moving or deleting a link changes the link only, never a file open through it)."""
    from openswx.files.local import Local
    if not isinstance(prov, Local):
        return None
    p = prov._locate(key)
    return None if p.is_symlink() else p.resolve()


def _open_under(target: Path | None) -> list[tuple]:
    """The open documents whose file (or drawing file) is `target` or inside it: (document, attribute, path)."""
    if target is None:
        return []
    found = []
    for doc in APP.documents.values():
        for attr in ("path", "drawing_path"):
            v = getattr(doc, attr, None)
            if not v:
                continue
            try:
                p = Path(v).resolve()
            except OSError:
                continue
            if p == target or target in p.parents:
                found.append((doc, attr, p))
    return found


def _follow_local(found: list[tuple], old: Path, new: Path) -> None:
    """A file or folder with open documents in it was renamed or moved (command lock held): they keep pointing at
    their file, so the next save writes where the file is now; Recent follows; a tab that carries the file's name
    takes the new one."""
    from openswx.system import recent
    for doc, attr, p in found:
        setattr(doc, attr, str(new / p.relative_to(old)) if p != old else str(new))
        if attr == "path" and p == old and doc.name == old.stem and new.stem != old.stem:
            key = next((k for k, v in APP.documents.items() if v is doc), None)
            name, n = new.stem, 2
            while name in APP.documents and name != key:
                name, n = f"{new.stem} ({n})", n + 1
            if key is not None and name != key:
                items = [(name if k == key else k, v) for k, v in APP.documents.items()]
                APP.documents.clear()
                APP.documents.update(items)  # (in place, in the same order: others hold this dict)
                doc.name = name
                if APP.active == key:
                    APP.active = name
                if isinstance(APP.context, dict) and APP.context.get("part") == key:
                    APP.context["part"] = name
    recent.relocate(old, new)
    APP.version += 1


# The Local places each command reads or changes, as (root argument, key argument, changed): with an agent
# workspace set, an agent's request may name only places inside it (a changed item strictly inside: renaming or
# moving the workspace itself would take it out). Cloud entries are not on this disk and are not limited. Every
# files_* command must be listed (session refuses an agent's request for one that is not); () names no place.
_PLACES = {
    "files_roots": (),
    "files_list": (("root", "key", False),),
    "files_mkdir": (("root", "parent", False),),
    "files_rename": (("root", "key", True),),
    "files_move": (("root", "key", True), ("to_root", "to_key", False)),
    "files_copy": (("root", "key", False), ("to_root", "to_key", False)),
    "files_delete": (("root", "key", True),),
    "files_open": (("root", "key", False),),
    "files_reveal": (("root", "key", False),),
}


def check_workspace(name: str, ws: Path, arguments) -> None:
    """session._check_workspace for the files_* commands (an agent's request, a workspace set): every Local entry
    the command reads or changes (its source, and the folder it writes into) must resolve inside the workspace
    `ws` (links followed, so none leads out of it); CommandError otherwise. A root or key the command itself
    would refuse is left to it, except a key that would leave its root."""
    from openswx.files.local import Local
    from openswx.session import CommandError
    for root_arg, key_arg, changed in _PLACES.get(name, ()):
        root_id, key = arguments.get(root_arg), arguments.get(key_arg)
        if not isinstance(root_id, str):
            continue
        try:
            prov = _root(root_id)
        except DocumentError:
            continue  # (no such root: the command says so)
        if not isinstance(prov, Local):
            continue
        try:
            if key is not None and not isinstance(key, str):
                raise ValueError(key)
            p = prov._real.joinpath(*prov._parts(key)).resolve()
        except (OSError, ValueError):
            p = None
        if p is None or not (ws in p.parents or (p == ws and not changed)):
            where = "/".join([prov.root.name, *(str(key).replace(chr(92), "/").split("/") if key else [])])
            raise CommandError(f"{name}: {where!r} ({root_id}) is outside the agent workspace {str(ws)!r}; agents "
                               f"may only read and change files there")


from openswx import session as _S  # noqa: E402
_S.WORKSPACE_CHECKS.update(dict.fromkeys(_PLACES, check_workspace))


def _run(fn, *args):
    """A provider call (the Cloud lets go of the command lock itself while it waits for the server, and takes it
    only to rename an open part); a disk error becomes a readable one."""
    try:
        return fn(*args)
    except PermissionError as exc:
        raise DocumentError(f"not allowed: {exc.filename or exc}") from exc
    except OSError as exc:
        if isinstance(exc, FileNotFoundError):
            raise
        raise DocumentError(f"the file system refused: {exc}") from exc


@command(mutates=False, category="document")
def files_roots() -> dict:
    """The roots of the file tree, in the order the browser shows them: the Local ones (the documents folder,
    then the folders of the local_roots setting), then the Cloud when the collaboration extra is installed. Each
    is an entry {root, key, name, kind, path, can, sync, ...}; its `root` is the id the other files_* commands
    take. Signed out, the Cloud entry has sync.signed_in false (collab_sign_in)."""
    from openswx import files
    return {"roots": [_plain(_run(r.stat, None)) for r in files.roots()]}


@command(mutates=False, category="document")
def files_list(root: str, key: str | None = None) -> dict:
    """List a folder of a root (key: its address, from an entry's `key`; none lists the root itself; the Cloud
    goes organisation, project, folder; an organisation's library projects are under its "Libraries" entry,
    key libs:<org>, and `library` is true on them). Returns {parent, entries, unreadable}: each entry has root, key, name,
    kind (folder, part, assembly, file), path, size, modified, doc_id and role and online and sync (Cloud) and
    `can`, which of open, rename, move, delete, mkdir, create apply to it. Folders come first. The Cloud shows
    the listing saved on this computer when the server cannot be reached (parent.sync.offline)."""
    got = _run(_root(root).list, key)
    return {"parent": _plain(got.parent) if getattr(got, "parent", None) is not None else None,
            "entries": [_plain(e) for e in got], "unreadable": bool(getattr(got, "unreadable", False))}


@command(category="document")
def files_mkdir(root: str, name: str, parent: str | None = None) -> dict:
    """Make a folder called name in a folder of a root (parent: its key; none is the root itself; in the Cloud
    it is a project or a folder). Returns the new entry."""
    return _plain(_run(_root(root).mkdir, parent, name))


@command(category="document")
def files_rename(root: str, key: str, name: str) -> dict:
    """Rename a folder or file. A Cloud part keeps its open tab and Recent entry; a Local file that is open in
    openswx stays open and is saved to its new name. Returns the entry."""
    prov = _root(root)
    old = _target(prov, key)
    found = _open_under(old)
    e = _run(prov.rename, key, name)
    if found:
        _follow_local(found, old, prov.root.joinpath(*e.path).resolve())
    return _plain(e)


@command(category="document")
def files_move(root: str, key: str, to_root: str, to_key: str | None = None,
               confirm_assemblies: Literal["copy", "move"] | None = None,
               changed_files: dict[str, Literal["cloud", "upload"]] | None = None) -> dict:
    """Move a folder or file into the folder to_key (none is the root itself) of to_root. Within a root it is a
    plain move (a Cloud part moves only inside its project; a Local file open in openswx stays open and is saved
    to its new place) and returns the entry in its new place.

    Local to Cloud (to_key: a project or folder key): each openswx part (.oswprt) becomes a cloud document there,
    and its local file goes to the recycle bin once the server has it; a part open in openswx stays open as the
    cloud part. A folder goes with its structure; SOLIDWORKS assemblies and other files are skipped and stay. If
    assemblies in the Local folders use any of the parts (or there are too many to check them all: complete
    false), nothing is moved and the answer is {needs: "confirm_assemblies", assemblies: [their files], parts:
    [...], complete}: call again with confirm_assemblies "copy" (the parts are copied to the Cloud and the local
    files stay, so the assemblies keep working) or "move" (moved anyway: those assemblies show them as missing).

    An openswx assembly (.oswasm), or a folder holding some, goes with every part and subassembly it uses, each
    once (a folder's assemblies together: those no other one uses are the assemblies, the rest their
    subassemblies), into cloud folders that keep the local layout; each component is pinned to the document its
    file became. Such a move always asks first: {needs: "confirm_assemblies", moved: false, moving: [{name,
    kind, source, how (new, reused: already in the Cloud from an earlier move or copy, from_copy: made from the
    copy the assembly keeps (detail says why), from_outside: a file outside the Local folders, uploaded, that
    stays), detail, folder, leaves (its file goes to the recycle bin)}], changed, leaving: [files], unsaved:
    [open documents of the move with unsaved changes], assemblies: [other assemblies that use what leaves],
    parts: [the files that leave], complete}. Call again with confirm_assemblies "move" (the unsaved documents
    are saved first, then every file that leaves goes to the recycle bin once the whole assembly is in the
    Cloud) or "copy" (saved too; every local file stays). A file changed since an earlier copy put it in the
    Cloud is listed in `changed` ({path, name, kind, doc_id}); until each is answered the move answers {needs:
    "changed_files", moved: false, changed}: give changed_files {path: "cloud" (keep the cloud document; the
    local file stays) or "upload" (a new document from the file)}. Open assemblies whose files leave reopen as
    the cloud assemblies. An agent's move never reads a file outside the agent workspace: a component whose
    file is outside it is made from the copy the assembly keeps.

    Cloud to Local copies, as files_copy does (the cloud part or assembly stays). A move that failed partway can be
    run again: what is in the Cloud already is not made twice. Across roots returns {items: [{name, source, state
    (ok, skipped, failed), reason, doc_id, path}], ok, skipped, failed} (copied: true for Cloud to Local); many
    files take a while, so run it with start_job to follow its progress (a cancel stops it between files: the
    result then has cancelled: true, the files not reached listed as skipped)."""
    if to_root != root:
        return _across(root, key, to_root, to_key, move=True, confirm=confirm_assemblies, changed_files=changed_files)
    prov = _root(root)
    old = _target(prov, key)
    found = _open_under(old)
    e = _run(prov.move, key, to_key)
    if found:
        _follow_local(found, old, prov.root.joinpath(*e.path).resolve())
    return _plain(e)


@command(category="document")
def files_copy(root: str, key: str, to_root: str, to_key: str | None = None,
               changed_files: dict[str, Literal["cloud", "upload"]] | None = None) -> dict:
    """Copy a folder or part between the Local roots and the Cloud, keeping the original. Cloud to Local (to_key:
    a Local folder key, none for the root): each cloud part is saved as an .oswprt file with its imported bodies
    (offline, from what is kept on this computer), folders with their structure, names already taken get " (2)".
    A cloud assembly is saved into a new folder named after it: the assembly as an .oswasm and one file for each
    state of a part (.oswprt) or subassembly (.oswasm) it pins, instances sharing it and a second state of one
    document getting " (2)"; every component has its `file` and its embedded copy, so the copy opens as a local
    assembly. Offline or inside a batch the states come from what is kept on this computer; a state not there is
    listed as skipped ("not available: ...") and its components are placeholders.
    Local to Cloud (to_key: a project or folder key): each openswx part becomes a cloud document there and the
    local file stays; an openswx assembly (.oswasm), or a folder holding some, goes with every part and
    subassembly it uses, each once, as files_move does it, without asking first and keeping every local file
    (open parts, the open assemblies copied, and the open documents those show go as they are on screen, unsaved
    changes included; nothing is saved). A file changed since an earlier copy put it in
    the Cloud must be answered first: the answer is then {needs: "changed_files", moved: false, changed: [{path,
    name, kind, doc_id}]}; call again with changed_files {path: "cloud" or "upload"}. Returns {items: [{name,
    source, state (ok, skipped, failed), reason, doc_id, path}], ok, skipped, failed}; run it with start_job to
    follow the progress of many files (a cancel stops it between files: cancelled: true, the rest listed as
    skipped)."""
    if to_root == root:
        raise DocumentError("files_copy copies between the Local roots and the Cloud; inside one root, use "
                            "files_move")
    return _across(root, key, to_root, to_key, move=False, confirm=None, changed_files=changed_files)


def _progress(fraction: float, message: str) -> None:
    from openswx.system import jobs
    jobs.progress(fraction, message)  # (in a job: shown, and a cancel stops it between files)


def _across(root: str, key: str, to_root: str, to_key: str | None, *, move: bool, confirm: str | None,
            changed_files=None) -> dict:
    from openswx.files import asmplan, transfer
    from openswx.files.cloud import ROOT, Cloud
    from openswx.files.local import Local
    if confirm not in (None, "copy", "move"):
        raise DocumentError(f"confirm_assemblies is 'copy' or 'move', not {confirm!r}"[:200])
    answers = asmplan.checked_answers(changed_files)
    src, dst = _root(root), _root(to_root)
    if isinstance(src, Local) and isinstance(dst, Cloud):
        from openswx.session import agent_workspace, unlocked
        within = agent_workspace()  # (an agent's move: no file inside the folder may come from outside it)
        entry = _run(src.stat, key)
        with unlocked():
            asms = _run(lambda: transfer.assemblies_in([entry], within))
        if asms:
            return _across_assemblies(src, entry, asms, to_key, move=move, confirm=confirm, answers=answers,
                                      within=within)
        keep = not move
        users: list = []
        cut: frozenset = frozenset()  # (what cut the check short, shown and moved anyway: no longer keeps a file)
        since = time.time()  # (assemblies saved from here on are looked at again before a file goes to the trash)
        if move:
            with unlocked():  # (it only reads the disk, perhaps for a long while: other commands run meanwhile)
                parts = transfer.parts_in([entry])
                check = transfer.assembly_check(parts)
            users, complete = check
            if (users or not complete) and confirm is None:
                out = {"needs": "confirm_assemblies", "assemblies": [str(p) for p in users],
                       "parts": [str(p) for p in parts], "moved": False, "complete": complete}
                if not complete:
                    out["message"] = transfer.incomplete_message(check)
                return out
            keep = confirm == "copy"
            cut = check.cut
        return _run(lambda: transfer.move_in([entry], to_key, on_progress=_progress, keep_local=keep,
                                             within=within, accepted=users, since=since,
                                             accepted_cut=cut)).to_dict()
    if isinstance(src, Cloud) and isinstance(dst, Local):
        entry = _run(src.stat, key)
        out = _run(lambda: transfer.copy_out([entry], to_key, on_progress=_progress, to_root=to_root)).to_dict()
        return {**out, "copied": True} if move else out
    raise DocumentError(f"{'moving' if move else 'copying'} goes between a Local root and the Cloud ({ROOT}); "
                        f"between two Local roots it is not available yet")


def _norm(p) -> str:
    return os.path.normcase(str(p))


def _across_assemblies(src, entry, asms: list[Path], to_key: str | None, *, move: bool, confirm: str | None,
                       answers: dict, within: Path | None) -> dict:
    """files_move / files_copy of Local entries holding openswx assemblies (`asms`) into the Cloud: the plan made
    and checked first with the command lock let go (what will go, what changed, which other assemblies use what
    leaves), the confirmation asked (a move), the changed files asked about, the unsaved documents saved (a
    confirmed move; planned again then, so a file the saving changed since an earlier copy is asked about too),
    then transfer.move_in does the move."""
    from openswx.files import asmmove, asmplan, transfer
    from openswx.session import unlocked
    real = src._resolve(entry.key)
    folder = real.is_dir()
    link = None if folder else src._item(entry.key)
    since = time.time()  # (assemblies saved from here on are looked at again before a file goes to the trash)
    with unlocked():  # (the assemblies are read with the command lock let go)
        tops = transfer.assembly_tops(asms, within)

    def plan_of():
        shown = transfer.tops_as_shown(tops, [link if link is not None else t for t in tops])  # (as on screen)
        with unlocked():  # (the disk is read, and the server asked, with the command lock let go)
            return _run(lambda: asmmove.plan_move(shown, to_key, within=within,
                                                  anchor=real.parent if folder else asmplan.AT_FIRST_TOP,
                                                  answers=answers))
    plan = plan_of()
    with unlocked():
        own = {_norm(p) for p in [*asms, *plan.assembly_paths()]}
        mine = {_norm(s.path) for s in plan.sources.values() if s.path is not None} | own
        loose = [p for p in transfer.parts_in([entry]) if _norm(p) not in mine] if folder else []
        leaving = [s.path for s in plan.leaving()] + loose
        check = transfer.assembly_check(leaving) if move else transfer.Scan([], True)
        users, complete = check
        users = [u for u in users if _norm(u) not in own]
    unsaved = _unsaved(plan) if move else []
    if move and confirm is None:  # (an assembly move always asks first)
        out = {"needs": "confirm_assemblies", "moved": False, **asmplan.listing(plan),
               "unsaved": [d.name for d in unsaved], "assemblies": [str(p) for p in users],
               "parts": [str(p) for p in leaving], "complete": complete}
        if not complete:
            out["message"] = transfer.incomplete_message(check)
        return out
    changed = asmplan.listing(plan)["changed"]
    if changed:
        return {"needs": "changed_files", "moved": False, "changed": changed}
    for d in unsaved:  # (confirmed: what is on screen is saved first, so the files that go hold it)
        d.save()  # (an assembly saves the changed documents it follows first)
        APP.version += 1
    if unsaved:  # (saving can make a file changed since an earlier copy: asked about now, not failed later)
        changed = asmplan.listing(plan_of())["changed"]
        if changed:
            return {"needs": "changed_files", "moved": False, "changed": changed}
    keep = confirm == "copy" if move else True
    return _run(lambda: transfer.move_in([entry], to_key, on_progress=_progress, keep_local=keep, within=within,
                                         accepted=users, since=since, changed_files=answers,
                                         accepted_cut=check.cut)).to_dict()


def _unsaved(plan) -> list:
    """The open local documents of a move's plan with unsaved changes (command lock held): the parts and
    assemblies whose file the plan reads and that are changed, and the open assemblies of the plan that follow an
    open document that is changed or was never saved (saving the assembly saves it), with the changed documents
    they follow that have a file of their own (listed, and saved, before the assembly)."""
    from openswx.collab import doc as client
    from openswx.files import transfer
    from openswx.files.asmplan import followed
    out: list = []

    def add(d) -> None:
        if not any(x is d for x in out):
            out.append(d)
    for s in plan.sources.values():
        if s.path is None or s.origin not in ("file", "outside"):
            continue
        d = transfer._open_doc(s.path)
        if d is None or client.client_for(d) is not None:
            continue
        follows = list(followed(d)) if getattr(d, "kind", "part") == "assembly" else []
        unsaved = [f for _, f in follows if getattr(f, "dirty", False) or not getattr(f, "path", None)]
        for f in unsaved:
            if getattr(f, "path", None) and client.client_for(f) is None:
                add(f)
        if getattr(d, "dirty", False) or unsaved:
            add(d)
    return out


@command(category="document")
def files_delete(root: str, key: str) -> dict:
    """Delete a folder or file. Local ones go to the recycle bin (refused while the file, or a file in the folder,
    is open in openswx: close it first); a Cloud one is deleted on the server (a folder with everything in it) and
    cannot be got back from here. Returns {deleted: key}."""
    prov = _root(root)
    found = _open_under(_target(prov, key))
    if found:
        names = sorted({Path(p).name for _, _, p in found})
        raise DocumentError(f"{names[0]} is open in openswx; close it first" if len(names) == 1 else
                            f"{', '.join(names)} are open in openswx; close them first")
    _run(prov.delete, key)
    return {"deleted": key}


@command(category="document")
def files_open(root: str, key: str, include_volume: bool = True) -> dict:
    """Open a document of the file tree: a Local file as open_part does, a Cloud part as collab_open does (live
    collaboration). Returns {opened: path or document id, ...} with what that command returns.
    For local parts set include_volume to false to omit an uncached volume_mm3 for display."""
    prov = _root(root)
    e = _run(prov.stat, key)
    if e.kind == "folder":
        raise DocumentError(f"{e.name} is a folder, not a document: files_list shows what is in it")
    if "open" not in e.can:
        raise DocumentError(f"{e.name} cannot be opened")
    if e.doc_id:  # (not collab_open itself: a command inside a command keeps the lock while it waits for the server)
        from openswx.collab.commands_collab import open_cloud_document
        return {"opened": e.doc_id, **open_cloud_document(e.doc_id)}
    from openswx.commands.document import _open
    from openswx.files.local import Local
    from openswx.session import confine
    from openswx.system import recent
    if not isinstance(prov, Local):
        raise DocumentError(f"{e.name} cannot be opened: it is not a document")
    path = prov.root.joinpath(*e.path)
    # Looked at again just before it is read (open_part's own checks do not run here; files_open's ran on its
    # arguments before): still inside the root, and for an agent the workspace, links followed. A link swapped
    # in between this look and the read is not caught.
    real = prov._resolve(e.key)
    if not real.is_file():
        raise FileNotFoundError(str(path))
    confine("files_open", real)
    APP.drop_throwaway()
    got = _open(path, True, include_volume)
    recent.add(path)
    return {"opened": e.key, "path": str(path), **got}


def _reveal_command(path: Path) -> str | list[str]:
    """How this system's file manager shows `path`: Explorer and Finder select it in its folder; on Linux the
    folder (the file's, for a file) opens, since there is no common way to select a file there."""
    if sys.platform == "win32":  # (one string: Explorer reads /select, then the quoted path; quotes cannot be in a name)
        return f'explorer /select,"{path}"'
    if sys.platform == "darwin":
        return ["open", "-R", str(path)]
    return ["xdg-open", str(path if path.is_dir() else path.parent)]


def _launch(cmd) -> None:
    subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     close_fds=True, env=child_env())


@command(mutates=False, category="document")
def files_reveal(root: str, key: str | None = None) -> dict:
    """Show a Local file or folder in the system's file manager (Show in Explorer on Windows, Show in Finder on
    macOS with the file selected; on Linux its folder opens). root: a Local root id from files_roots; key: the
    entry's key (none: the root folder itself). Only places inside a Local root can be shown; Cloud entries have
    no file on this computer. Returns {revealed: the path shown}."""
    from openswx.files.local import Local
    prov = _root(root)
    if not isinstance(prov, Local):
        raise DocumentError("only Local files and folders are on this computer; copy a cloud part to a Local "
                            "folder (files_copy) to have a file")
    path = prov._locate(key)  # (inside the root, or ValueError)
    if not os.path.lexists(path):
        raise FileNotFoundError(key or str(path))
    try:
        _launch(_reveal_command(path))
    except OSError as exc:
        raise DocumentError(f"the file manager could not be started: {exc}") from exc
    return {"revealed": str(path)}
