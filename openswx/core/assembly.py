"""Assemblies: components (part documents placed with 6-DOF transforms) and mates solved by least squares.

Mate types follow SOLIDWORKS standard mates: coincident, parallel, perpendicular, distance, angle,
concentric (cylindrical faces / circular edges), with aligned / anti-aligned options for planar mates.
The first inserted component is fixed, as in SOLIDWORKS.
"""

from __future__ import annotations

import collections
import copy
import hashlib
import json
import math
import re
import time
import weakref
from pathlib import Path

import numpy as np
from build123d import Compound, Location, Vector
from scipy.optimize import least_squares
from scipy.spatial.transform import Rotation

from openswx.collab.ids import new_id  # (stdlib only: core does not need the collaboration extra)
from openswx.core.document import FORMAT as PART_FORMAT
from openswx.core.document import DocumentError, PartDocument
from openswx.core.geom import defeature_shape, face_normal, face_ref, resolve_face, tessellate_arrays

from openswx.system import cache, snapshots  # noqa: E402

FORMAT = "openswx-assembly"
_PARALLEL_MIN_PARTS = 16
_PARALLEL_MIN_BYTES = 32 * 1024**2


def _file_name(name: str) -> str:
    """A document name as a file name (characters Windows does not allow in one become '_')."""
    import re
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .") or "Part"


def _relative(path: str, folder: Path) -> str:
    """`path` relative to `folder` with forward slashes, or absolute when it cannot be (another drive)."""
    import os
    try:
        return os.path.relpath(path, folder).replace("\\", "/")
    except ValueError:
        return str(path)
MATES = {"coincident", "parallel", "perpendicular", "distance", "angle", "concentric", "tangent", "lock", "width", "gear",
         "symmetric", "slot", "limit_distance", "limit_angle", "cam", "path", "rack_pinion", "screw", "hinge", "universal_joint", "linear_coupler",
         "connection"}
MOTION_MATES = {"rack_pinion", "screw", "universal_joint", "linear_coupler"}  # measured from the poses when the mate was added


def _pose_of(v) -> list[float] | None:
    """`v` as a pose openswx can show (6 finite numbers), or None."""
    if not isinstance(v, (list, tuple)) or len(v) != 6:
        return None
    if not all(isinstance(e, (int, float)) and not isinstance(e, bool) and math.isfinite(e) for e in v):
        return None
    return [float(e) for e in v]


_DOC_ID = re.compile(r"[0-9a-f]{32}")


def valid_ref(r) -> bool:
    """Whether `r` is a component's pin openswx can use: {"document": 32 lowercase hex digits, "seq": an int in
    0..2**53-1 (not a bool), "version": absent, None or a str of 1-200 characters without the zero character}
    (also for collab.asmform). Anything else is kept as it came (raw) and never used."""
    if not isinstance(r, dict) or set(r) - {"document", "seq", "version"}:
        return False
    doc, seq, ver = r.get("document"), r.get("seq"), r.get("version")
    if not isinstance(doc, str) or not _DOC_ID.fullmatch(doc):
        return False
    if not isinstance(seq, int) or isinstance(seq, bool) or not 0 <= seq <= 2 ** 53 - 1:
        return False
    return ver is None or (isinstance(ver, str) and 1 <= len(ver) <= 200 and "\0" not in ver)


# a component's keys that openswx reads; others are kept in `raw` and written back as they came
_COMPONENT_KEYS = {"id", "name", "part", "link", "x", "fixed", "derived", "envelope", "file", "speedpak", "ref"}
# in the cloud form, these come as they were given and go back the same while nothing local changed them
_GIVEN_KEYS = (("fixed", False), ("envelope", False), ("speedpak", False), ("derived", None))
_ABSENT = object()  # (a kept field that was not there: written back absent)


def _same_value(key: str, given, now) -> bool:
    """Whether `given` (as it came) and `now` (openswx's value) mean the same for a component's `key`. A `fixed` that
    is not a bool (a peer's) means not fixed."""
    if key == "derived":
        return given == now if isinstance(given, dict) or given is None else False
    if key == "fixed" and not isinstance(given, bool):
        return now is False
    return bool(given) == bool(now)


def usable_mate(m) -> bool:
    """Whether openswx can show and solve mate `m`: a map with a name, a known type and its two entities, each naming
    a component. Any other mate is kept as it came, shown failing, and never solved."""
    if not isinstance(m, dict) or not isinstance(m.get("name"), str) or not m["name"] or m.get("type") not in MATES:
        return False
    return all(isinstance(m.get(k), dict) and isinstance(m[k].get("component"), str) for k in ("a", "b"))


def _usable_config(v) -> bool:
    """Whether a configuration can be used: a map, its `suppressed` (when there) a list of names, its `mate_values`
    (when there) a map."""
    if not isinstance(v, dict):
        return False
    sup = v.get("suppressed", [])
    return isinstance(sup, list) and all(isinstance(n, str) for n in sup) and isinstance(v.get("mate_values", {}), dict)


def _json(v) -> str:
    return json.dumps(v, sort_keys=True, default=str)


_BUILT: weakref.WeakValueDictionary = weakref.WeakValueDictionary()  # a stored part's content -> a document of it
_READS_FILES = frozenset({"insert_part"})  # features whose result depends on more than the part's own content


def _share_rebuild(doc: PartDocument, part: dict) -> None:
    """Let `doc`, about to load `part`, use the rebuild steps of a document already made from the same content (each
    component not linked to an open part has its own document): the part is then built once, not once per
    component. The steps are kept by content and copied on read, so either document can be edited."""
    steps = part.get("features")
    if not isinstance(steps, list) or any(isinstance(f, dict) and f.get("type") in _READS_FILES for f in steps):
        return  # (nothing to share, or not ours to judge: load_dict reads it, or refuses it, as it is)
    key = hashlib.sha256(_json(part).encode("utf-8", "surrogatepass")).hexdigest()
    same = _BUILT.get(key)
    if same is None:
        _BUILT[key] = doc
        same = doc
    doc._rb_cache = same.__dict__.setdefault("_rb_cache", {})


class Component:
    # bumped by every rename of any component: an assembly's name index (`AssemblyDocument._names`) is made again then
    names_changed = 0

    def __init__(self, name: str, part: dict, link: str | None, x: list[float], fixed: bool, derived: dict | None = None,
                 id: str | None = None):
        self.given: dict | None = None  # the cloud form: fixed / envelope / speedpak / derived as they came
        self.name, self.part, self.link, self.fixed = name, part, link, fixed
        self.id: str = id if id is not None else new_id()  # (the 2a id form: `<user id>.<client id>.<n>`)
        self.ref: dict | None = None  # {"document", "seq", "version"?}: the state a cloud component is pinned to
        self.placeholder: str | None = None  # "no_access" / "not_here": its state cannot be had (shown as a marker)
        self.deleted = False  # its document is deleted (shown from the state cache, marked)
        self.raw: dict = {}  # fields that came in a shape openswx cannot show: written back unchanged
        # the cloud form only: a peer's fields openswx does not use there (link, file, part) and a name or `derived`
        # openswx cannot show, written back as they came (a name or `derived` only while no local command set one)
        self.kept: dict = {}
        self.shown_name: str | None = None  # the name shown for a component whose own name cannot be shown
        self.envelope = False  # an envelope: shown, but not in mass properties, the BOM or interference
        self.speedpak = False  # SpeedPak: shown simplified (small holes and fillets removed)
        self.x = np.array(x, float)  # rotation vector (rad) + translation (mm)
        self.derived = derived  # {"feature", "seed", ...}: placed by a pattern / mirror, not by mates
        self.file: str | None = None  # the part's own file (.oswprt / .oswasm), when it has one; `part` is its copy
        self.missing = False  # its file was not found when the assembly was opened (the copy is used)
        self._doc = None
        self._loaded_revision = None
        self._share: Component | None = None  # (share_state_docs: the component whose document this one uses)
        # a cloud component edited in context: the open cloud part document itself it shows (asmdoc follow); a cloud
        # component follows only that document, never whatever document has the tab name in `link`
        self.follows = None

    @property
    def source_name(self) -> str:
        """The part this component is of, as the BOM counts it: its open document, else its name without the
        instance number - but Replace Components keeps the name, so then the part it now holds."""
        if self.link:
            return self.link
        base = self.name.rsplit("-", 1)[0]
        if self.ref is not None:
            return base
        own = [self.part.get("name"), Path(self.file).stem if isinstance(self.file, str) else None]
        own = [n for n in own if isinstance(n, str) and n]
        return own[0] if own and base.rsplit("/", 1)[-1] not in own else base

    @property
    def name(self) -> str:
        return self._name

    @name.setter
    def name(self, value: str) -> None:
        self._name = value
        Component.names_changed += 1

    @property
    def fixed(self) -> bool:
        return self._fixed

    @fixed.setter
    def fixed(self, value) -> None:
        """A local change: once made, a peer's `fixed` that is not a bool no longer goes back (this bool does)."""
        self._fixed = value
        g = self.given
        if g is not None and "fixed" in g and not isinstance(g["fixed"], bool):
            g["fixed"] = bool(value)

    @property
    def unplaced(self) -> bool:
        """Its position came in a shape openswx cannot show (kept in raw["x"]): it sits at the origin, mates on it
        fail, and the solver leaves it, until a local command places it (`place()`)."""
        return "x" in self.raw

    def place(self) -> None:
        """A local command has put it somewhere: its own `x` from now on (an unshowable value given before goes)."""
        self.raw.pop("x", None)

    @property
    def state_key(self) -> tuple | None:
        """(document, seq) of the state it is pinned to, or None."""
        r = self.ref
        if isinstance(r, dict) and isinstance(r.get("document"), str) and isinstance(r.get("seq"), int):
            return r["document"], r["seq"]
        return None

    @property
    def is_subassembly(self) -> bool:
        return isinstance(self.part, dict) and self.part.get("format") == FORMAT

    def import_brep(self) -> str | None:
        """The stored geometry of a single embedded import, for grouping repeated parts."""
        if not isinstance(self.part, dict) or self.link or self.file or self.ref or self.is_subassembly or self.placeholder:
            return None
        features = self.part.get("features")
        if not isinstance(features, list) or len(features) != 1 or not isinstance(features[0], dict):
            return None
        params = features[0].get("params")
        if features[0].get("type") != "import" or not isinstance(params, dict):
            return None
        brep = params.get("brep")
        return brep if isinstance(brep, str) else None

    def _shows(self, d) -> bool:
        return getattr(d, "body", None) is not None \
            and getattr(d, "kind", "part") == ("assembly" if self.is_subassembly else "part")

    def doc(self, live_docs: dict | None = None):
        f = self.follows
        if self.ref is not None or f is not None:  # (a cloud component: only the open cloud part it follows)
            if f is not None and live_docs and any(d is f for d in live_docs.values()) and self._shows(f):
                return f
        elif live_docs and self.link in live_docs and self._shows(live_docs[self.link]):
            return live_docs[self.link]  # follow the open document, like SOLIDWORKS updates assemblies
        if self._doc is None and self._share is not None and self._share is not self:
            self._doc = self._share.doc(live_docs)  # (one document for every component on one state)
        if self._doc is None:
            from openswx.exchange import migrate
            part = self.part if isinstance(self.part, dict) else {}
            if self.placeholder or not part:  # nothing to show: a part with no body
                name = part.get("name")
                self._doc = PartDocument(name if isinstance(name, str) else self.name)
                return self._doc
            if self.is_subassembly:  # subassembly: a rigid group of its components
                self._doc = AssemblyDocument(part.get("name", "SubAssem"))
                self._doc.live_docs = live_docs or {}
            else:
                self._doc = PartDocument(part.get("name", "Part"))
            # a part (or subassembly) of a newer format is read as it is, not refused: the assembly holding it opens
            # view only (has_newer_parts), and Edit Part in context shows it view only (session.view_only)
            self._doc.newer_format = migrate.newer(part, FORMAT if self.is_subassembly else PART_FORMAT)
            if self.is_subassembly and self.ref is not None:  # a pinned state: its positions as they were saved
                self._doc.load_dict(part, solve=False, cloud=True)  # (a cloud state: its links are never followed)
            else:
                if not self.is_subassembly:
                    _share_rebuild(self._doc, part)
                self._doc.load_dict(part)
            self._loaded_revision = self._doc.revision
        return self._doc

    def matrix(self, x=None):
        x = self.x if x is None else x
        return Rotation.from_rotvec(x[:3]).as_matrix(), x[3:]

    def to_world(self, p, x=None):
        R, t = self.matrix(x)
        return R @ np.asarray(p, float) + t

    def dir_to_world(self, d, x=None):
        R, _ = self.matrix(x)
        return R @ np.asarray(d, float)

    def location(self, x=None) -> Location:
        x = self.x if x is None else np.asarray(x, float)
        R, t = self.matrix(x)
        rv = x[:3]
        ang = float(np.linalg.norm(rv))
        loc = Location(Vector(*t))
        if ang > 1e-12:
            axis = rv / ang
            loc = Location(Vector(*t)) * Location(Vector(0, 0, 0), Vector(*axis), math.degrees(ang))
        return loc


ASSEMBLY = "(assembly)"  # mate entities on the assembly's own reference planes name this component


class _AssemblyFrame(Component):
    """The assembly's own frame as a mate entity owner: fixed at the origin (its Front / Top / Right planes)."""

    def __init__(self):
        super().__init__(ASSEMBLY, {}, None, [0.0] * 6, True, id="")


# The assembly files this process wrote lately, as (time.time(), resolved path): moving parts into the Cloud looks
# at those saved after its check of the Local folders began, so an assembly saved meanwhile keeps its part.
SAVED: collections.deque = collections.deque(maxlen=1000)


def _note_saved(p: Path) -> None:
    try:
        SAVED.append((time.time(), p.resolve()))
    except OSError:
        pass


def referenced_files(path: str | Path) -> list[Path]:
    """The files an .oswasm refers to (each component's `file`, a part or a subassembly), resolved, in the order
    first met; read-only: the assembly is not loaded or solved. Raises OSError or ValueError for a file that
    cannot be read as an assembly."""
    p = Path(path)
    data = json.loads(p.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("components", []), list):
        raise ValueError(f"{p.name} is not an openswx assembly")
    out: list[Path] = []
    for c in data.get("components") or []:
        q = component_file(c, p.parent)
        if q is None:
            continue
        try:
            q = q.resolve()
        except (OSError, RuntimeError, ValueError):
            continue
        if q not in out:
            out.append(q)
    return out


MAX_FILE_NAME = 4096  # characters: a component's `file` longer than this is not a path


def component_file(c, folder: Path) -> Path | None:
    """The file component `c` names (its `file`; a relative one is taken from `folder`, the folder of the assembly
    that holds it), not resolved. None when it names none: no `file`, or one that is not a usable path (not text,
    empty, with the zero character, or longer than MAX_FILE_NAME)."""
    f = c.get("file") if isinstance(c, dict) else None
    if not isinstance(f, str) or not f or "\0" in f or len(f) > MAX_FILE_NAME:
        return None
    q = Path(f)
    return q if q.is_absolute() else folder / q


def plane_ref(name: str) -> dict | None:
    """A component's standard reference plane by name ('Front', 'Top Plane', ...) as a local point + normal."""
    n = {"front": (0, 0, 1), "top": (0, 1, 0), "right": (1, 0, 0)}.get(name.lower().replace(" plane", "").strip())
    return None if n is None else {"point": [0.0, 0.0, 0.0], "normal": list(n)}


class _Equations:
    """The mates' residuals in the free components' poses X (6 numbers each, concatenated). A term is
    (owner, fn(X) -> list, the numbers of the free components it depends on): moving one component changes only its
    own terms, so a derivative evaluates those and not every mate of the assembly."""

    def __init__(self, terms: list, free: int):
        self.terms, self.n = terms, 6 * free
        self.of: list[list[int]] = [[] for _ in range(free)]  # free component -> the terms that depend on it
        for k, (_owner, _fn, deps) in enumerate(terms):
            for i in deps:
                self.of[i].append(k)

    def _parts(self, X) -> list:
        return [fn(X) for _owner, fn, _deps in self.terms]

    def __call__(self, X):
        out, owners = [], []
        for (owner, _fn, _deps), r in zip(self.terms, self._parts(X)):
            out += r
            owners += [owner] * len(r)
        return np.array(out, float), owners

    def difference(self, X, h, dx) -> np.ndarray:
        """Forward differences (r(X + h_j) - r(X)) / dx_j, one column per variable: the numbers a full evaluation per
        column gives (a term that does not depend on the variable differs by exactly 0)."""
        parts = self._parts(X)
        ends = np.cumsum([0] + [len(r) for r in parts])
        base = [np.array(r, float) for r in parts]
        JT = np.zeros((self.n, int(ends[-1])))  # (transposed: SciPy's own differences have this memory layout)
        X1 = np.array(X, float)
        for i, mine in enumerate(self.of):
            for j in range(6 * i, 6 * i + 6) if mine else ():
                X1[j] = X[j] + h[j]
                for k in mine:
                    JT[j, ends[k]:ends[k + 1]] = np.array(self.terms[k][1](X1), float) - base[k]
                X1[j] = X[j]
        return (JT / np.asarray(dx, float)[:, None]).T

    def jacobian(self, X) -> np.ndarray:
        """The derivative least_squares would estimate itself (SciPy's "2-point" steps)."""
        h = np.finfo(float).eps ** 0.5 * np.where(X >= 0, 1.0, -1.0) * np.maximum(1.0, np.abs(X))
        return self.difference(X, h, (X + h) - X)

    def islands(self) -> list[tuple[list[int], list[int]]]:
        """Groups of free components that share mates, each with its terms: [(components, terms)]. Components no term
        depends on are in none."""
        root = list(range(len(self.of)))

        def find(i: int) -> int:
            while root[i] != i:
                root[i] = root[root[i]]
                i = root[i]
            return i

        for _owner, _fn, deps in self.terms:
            for i in deps[1:]:
                root[find(i)] = find(deps[0])
        groups: dict[int, tuple[list[int], list[int]]] = {}
        for i, mine in enumerate(self.of):
            if mine:
                groups.setdefault(find(i), ([], []))[0].append(i)
        for k, (_owner, _fn, deps) in enumerate(self.terms):
            if deps:
                groups[find(deps[0])][1].append(k)
        return list(groups.values())


class AssemblyDocument:
    kind = "assembly"

    def __init__(self, name: str = "Assem1"):
        self.name, self.path = name, None
        self._file_display = None
        self.components: list[Component] = []
        self.mates: list[dict] = []
        self.status: dict = {}
        self.revision, self.dirty = 0, False
        self.live_docs: dict = {}
        self._undo: list = []  # (snapshots.Snapshot: long strings shared between steps)
        self._redo: list = []
        self.mate_counter = 0
        self.journal: list | None = []  # (see PartDocument.journal)
        # configurations: which components are suppressed and which mate values differ, per configuration.
        # Suppressed components (and their mates) are parked: out of self.components / self.mates, so nothing
        # that walks those lists (solving, mass, BOM, interference, drawings) sees them.
        self.configurations: dict = {"Default": {"suppressed": [], "mate_values": {}}}
        self.active_config = "Default"
        self._parked: list = []  # [(index in the full list, Component)]
        self._parked_mates: list = []  # [(index in the full list, mate)]
        self.display_states: dict = {}  # name -> {"hidden": [component names]}
        self.display_state: str | None = None
        self.features: list[dict] = []  # component patterns / mirror components
        self.explode: dict = {"steps": [], "active": False}
        self.drawing: dict = {}
        self.study: dict = {"fixtures": [], "loads": [], "element_size": None}
        # the alternate position this user is looking at (a per-user key): its poses are shown, no `x` changes
        self.active_alternate_position: str | None = None

    @property
    def cloud(self) -> bool:
        """Whether this is a cloud assembly (a live collaboration client holds it)."""
        c = getattr(self, "_collab", None)
        return c is not None and getattr(c, "closed", True) is False

    def _component_dict(self, c: Component, cloud: bool, refs: dict) -> dict:
        ref = c.ref
        if c.derived and c.derived.get("seed") in refs:  # (an instance is of its seed's state)
            ref = refs[c.derived["seed"]]
        extra = {**({"derived": c.derived} if c.derived else {}), **({"envelope": True} if c.envelope else {})}
        if cloud:
            out = {"id": c.id, "name": c.name, **({"ref": ref} if ref is not None else {}), "x": c.x.tolist(),
                   "fixed": c.fixed, **extra,
                   **({"speedpak": True} if c.speedpak else {})}
            if c.given is not None:  # (what came, while it still means what openswx has: `envelope: false` stays)
                for key, default in _GIVEN_KEYS:
                    now = getattr(c, key)
                    if key in c.given:
                        if _same_value(key, c.given[key], now):
                            out[key] = c.given[key]
                    elif _same_value(key, default, now):
                        out.pop(key, None)
            for key, v in c.kept.items():
                if key == "name" and c.name != c.shown_name or key == "derived" and c.derived is not None:
                    continue  # (a local command named it or placed it by a pattern: its own value from now on)
                if v is _ABSENT:
                    out.pop(key, None)
                else:
                    out[key] = v
        else:
            out = {"name": c.name, "part": c.part, "link": c.link, "x": c.x.tolist(), "fixed": c.fixed, **extra,
                   **({"file": c.file} if c.file else {}), **({"speedpak": True} if c.speedpak else {}),
                   "id": c.id, **({"ref": ref} if ref is not None else {})}
        return {**out, **c.raw}

    def to_dict(self, cloud: bool = False) -> dict:
        """The assembly as saved. The file form (.oswasm) keeps each component's part copy, link and file; the
        cloud form (`cloud=True`) gives each component only {"id", "name", "ref", "x", "fixed"} (and `derived`,
        `envelope`, `speedpak` when set, and fields kept as they came)."""
        comps = self._all_components()
        dup = self.duplicate_names()  # (an instance of a seed whose name two components have keeps its own pin)
        refs = {c.name: c.ref for c in comps if not c.derived and c.name not in dup}
        return {"format": FORMAT, "version": 1, "name": self.name, "mate_counter": self.mate_counter,
                "components": [self._component_dict(c, cloud, refs) for c in comps],
                "mates": self._written_mates(), "features": self.features,
                "configurations": self._written_configurations(), "active_config": self.active_config,
                "display_states": self.display_states, "display_state": self.display_state, "explode": self.explode, "drawing": self.drawing, "study": self.study,
                "named_views": getattr(self, "named_views", {}),
                "alternate_positions": getattr(self, "alternate_positions", {}),
                "large_assembly_mode": getattr(self, "large_assembly_mode", False), "render": getattr(self, "render", {}),
                "electrical": getattr(self, "electrical", {}), "composer": getattr(self, "composer", {}),
                "requirements": getattr(self, "requirements", []),
                **({"journal": self.journal} if getattr(self, "journal", None) is not None else {}),
                **({"active_alternate_position": self.active_alternate_position}
                   if getattr(self, "active_alternate_position", None) is not None else {}),
                **getattr(self, "_extra", {})}  # (keys of the file this version does not use: written back)

    def _written_mates(self) -> list:
        """The mates as saved, with each mate openswx cannot use back where it came: right after the nearest mate
        before it (at load) that is still there (a usable one found by its id), else first. So a local command
        that removes or adds other mates never moves it, nor its neighbours. Each is written once (after the first
        mate of an id that a hand-edited file repeats). Linear in the number of mates (a peer decides how many
        malformed ones there are)."""
        out = self._all_mates(base=True)
        bad = getattr(self, "_bad_mates", [])
        if not bad:
            return out
        here = {x.get("id") for x in out if isinstance(x, dict)}
        bad_ids = {id(m) for _, m in bad}
        after: dict[tuple, list] = {}  # (what a malformed mate follows) -> the malformed mates right after it
        last: tuple = ("start",)
        for m in getattr(self, "_mate_order", []):
            if id(m) in bad_ids:
                after.setdefault(last, []).append(m)
                last = ("bad", id(m))
            elif isinstance(m, dict) and m.get("id") in here:
                last = ("mate", m.get("id"))
        result: list = []

        def emit(key: tuple) -> None:
            stack = list(reversed(after.pop(key, ())))
            while stack:
                m = stack.pop()
                result.append(m)
                stack.extend(reversed(after.pop(("bad", id(m)), ())))

        emit(("start",))
        for x in out:
            result.append(x)
            if isinstance(x, dict):
                emit(("mate", x.get("id")))
        return result

    def _written_configurations(self):
        """The configurations as saved: those openswx cannot use (or the whole value, when it is not a map) as they
        came, unless a local command set one in their place."""
        raw = getattr(self, "_raw_configs", None)
        if raw is not None and _json(self.configurations) == raw[1]:
            return raw[0]
        bad = getattr(self, "_bad_configs", {})
        if not bad:
            return self.configurations
        made = getattr(self, "_made_configs", {})
        out = dict(self.configurations)
        for k, v in bad.items():
            if k not in out or (k in made and _json(out[k]) == made[k]):
                out[k] = v
        return out

    @staticmethod
    def bad_mate_name(i: int, m) -> str:
        """The name shown for a mate openswx cannot use (its own when it has one, else its id)."""
        if isinstance(m, dict):
            for k in ("name", "id"):
                if isinstance(m.get(k), str) and m[k]:
                    return m[k]
        return f"(mate {i + 1})"

    def _ensure_ids(self) -> None:
        """Give every component, mate and assembly feature an id where it has none (files from before ids)."""
        for c in self._all_components():
            if not isinstance(c.id, str) or not c.id:
                c.id = new_id()
        for item in [*self._all_mates(), *self.features]:
            if isinstance(item, dict) and (not isinstance(item.get("id"), str) or not item["id"]):
                item["id"] = new_id()

    def _component_from(self, cd: dict, cloud: bool = False) -> Component:
        """A component from its saved form. The cloud form (`cloud`): a peer's `link`, `file` and `part` are never
        used (kept and written back as they came); a name that is not text shows the component's id instead, and a
        `derived` that is not a map is not used, each written back as it came (the file form refuses both)."""
        if not isinstance(cd, dict):
            raise DocumentError("a component of this assembly is not a map")
        name, der, cid = cd.get("name"), cd.get("derived"), cd.get("id")
        named = isinstance(name, str) and bool(name)
        der_ok = der is None or isinstance(der, dict)
        if not named and not cloud:
            raise DocumentError("a component of this assembly has no name")
        if not der_ok and not cloud:
            raise DocumentError(f"component {name!r}: `derived` is not a map")
        shown = name if named else (cid if isinstance(cid, str) and cid else "Component")
        pose = _pose_of(cd.get("x"))
        fixed = cd.get("fixed", False)  # (the cloud form: a peer's value that is not a bool is not fixed, kept in given)
        c = Component(shown, cd.get("part") if isinstance(cd.get("part"), dict) else {},
                      None if cloud else cd.get("link"), pose if pose is not None else [0.0] * 6,
                      fixed is True if cloud else bool(fixed), der if der_ok else None,
                      id=cid if isinstance(cid, str) and cid else None)
        c.envelope, c.speedpak = bool(cd.get("envelope")), bool(cd.get("speedpak"))
        c.file = None if cloud else cd.get("file")
        if cloud:
            c.given = {k: cd[k] for k, _ in _GIVEN_KEYS if k in cd and (k != "derived" or der_ok)}
            c.kept = {k: cd[k] for k in ("link", "file") if k in cd}
            if "~part" in cd:  # (a peer's `part`: asmform.fill put the pinned state in its place)
                c.kept["part"] = cd["~part"]
            if not named:
                c.kept["name"], c.shown_name = cd.get("name", _ABSENT), shown
            if not der_ok:
                c.kept["derived"] = der
        c.ref = cd["ref"] if valid_ref(cd.get("ref")) else None
        ph = cd.get("~placeholder")  # (put there by asmform.fill; never written)
        c.placeholder = ph if ph in ("no_access", "not_here") else None
        c.deleted = cd.get("~deleted") is True
        c.raw = {k: v for k, v in cd.items() if k not in _COMPONENT_KEYS and not k.startswith("~")}
        if pose is None and "x" in cd:  # (placed at the origin; the value is written back as it came)
            c.raw["x"] = cd["x"]
        if c.ref is None and cd.get("ref") is not None:  # (a pin openswx cannot use: written back as it came)
            c.raw["ref"] = cd["ref"]
        return c

    def load_dict(self, d: dict, solve: bool = True, docs: dict | None = None, cloud: bool = False,
                  owned: bool = False) -> None:
        """Read the assembly from its file or cloud form. solve=False: positions stay as given (a cloud assembly
        shows what the change that wrote them solved) and the mate status is evaluated at them. docs: documents
        already made for pinned states, by (document, seq), that the components pinned to them use instead of
        loading their state again (`share_state_docs`). cloud: the cloud form, as peers wrote it (`_component_from`).
        Either form: a mate openswx cannot use (`usable_mate`) and a configuration that is not a map of the right
        shape (or configurations that are not a map) are kept as they came and written back unchanged; such a mate
        shows failing and is never solved. owned: `d` was made for this call and nobody else holds it (undo), so it is
        not copied first."""
        from openswx.exchange import migrate
        newer = getattr(self, "newer_format", None)  # (opened view-only for it: see PartDocument.load_dict)
        try:
            d = migrate.migrate(d if owned else copy.deepcopy(d), FORMAT, newer_ok=bool(newer))
        except migrate.FormatError as exc:
            raise DocumentError(str(exc)) from exc
        self._extra = migrate.extras(d, {"format", "version", "name", "mate_counter", "components", "mates", "features",
                                         "explode", "drawing", "study", "named_views", "alternate_positions",
                                         "large_assembly_mode", "render", "electrical", "composer", "journal", "requirements",
                                         "configurations", "active_config", "display_states", "display_state",
                                         "active_alternate_position"})
        if newer and migrate.newer(d, FORMAT):
            self._extra["version"] = d["version"]
        self._parked, self._parked_mates = [], []
        self._read_configurations(d.get("configurations"))
        self.active_config = d.get("active_config", "Default") if d.get("active_config") in self.configurations else "Default"
        self.display_states = d.get("display_states", {})
        self.display_state = d.get("display_state") if d.get("display_state") in self.display_states else None
        self.requirements = d.get("requirements", [])
        self.journal = d.get("journal")
        self.name = d.get("name", self.name)
        self.mate_counter = d.get("mate_counter", len(d.get("mates", [])))
        self._file_display = None
        self.components = [self._component_from(cd, cloud) for cd in d.get("components", [])]
        self.alternate_positions = d.get("alternate_positions", {})
        aap = d.get("active_alternate_position")
        self.active_alternate_position = aap if isinstance(aap, str) else None
        self.large_assembly_mode = bool(d.get("large_assembly_mode", False))
        mates = d.get("mates", [])
        mates = mates if isinstance(mates, list) else []
        self._bad_mates = [(i, m) for i, m in enumerate(mates) if not usable_mate(m)]
        self._mate_order = list(mates)  # (where each mate came: `_written_mates`)
        self.mates = [m for m in mates if usable_mate(m)]
        self.features = d.get("features", [])
        self.explode = d.get("explode", {"steps": [], "active": False})
        self.drawing = d.get("drawing", {})
        self.study = d.get("study", {"fixtures": [], "loads": [], "element_size": None})
        self.named_views = d.get("named_views", {})
        self.render = d.get("render", {})
        self.electrical = d.get("electrical", {})
        self.composer = d.get("composer", {})
        self._ensure_ids()
        self._park()
        self.share_state_docs(docs)  # (before the mates load any component's document)
        self._load_pinned()
        if solve:
            self.solve()
        else:
            self.evaluate()

    def _read_configurations(self, cfgs) -> None:
        """self.configurations from the saved value: the configurations that can be used (`_usable_config`); the
        others (or the whole value, when it is not a map) are kept to be written back (`_written_configurations`)."""
        default = {"Default": {"suppressed": [], "mate_values": {}}}
        self._raw_configs, self._bad_configs, self._made_configs = None, {}, {}
        if cfgs is not None and not isinstance(cfgs, dict):
            self.configurations = default
            self._raw_configs = (cfgs, _json(default))
            return
        good = {k: v for k, v in (cfgs or {}).items() if _usable_config(v)}
        self._bad_configs = {k: v for k, v in (cfgs or {}).items() if not _usable_config(v)}
        if "Default" not in good and "Default" in self._bad_configs:
            good["Default"] = default["Default"]
            self._made_configs["Default"] = _json(default["Default"])
        self.configurations = good or default

    def _unshare(self, changed: list) -> None:
        """Components whose part was just changed stop sharing a document; the others that shared one of theirs
        share among themselves (they keep the document they had, never the changed one's new part)."""
        gone = {id(c) for c in changed}
        orphans: dict[int, list[Component]] = {}
        for o in self._all_components():
            if id(o) in gone:
                o._share = None
            elif o._share is not None and id(o._share) in gone:
                orphans.setdefault(id(o._share), []).append(o)
                o._share = None
        for group in orphans.values():
            lead = next((c for c in group if c._doc is not None), group[0])
            for c in group:
                if c is not lead:
                    c._share = lead
                    if c._doc is None:
                        c._doc = lead._doc

    def share_state_docs(self, docs: dict | None = None) -> None:
        """Components pinned to the same state (document, seq) use one document: the first already loaded among
        them, else the first of them when one is needed. Loads nothing itself. docs: documents already made, by
        (document, seq): a component pinned to one of them that has no document yet takes it (a part document for a
        part, an assembly document for a subassembly)."""
        groups: dict[tuple, list[Component]] = {}
        for c in self._all_components():
            k = c.state_key
            if k is not None and not c.placeholder:
                groups.setdefault(k, []).append(c)
                made = docs.get(k) if docs else None
                if made is not None and c._doc is None and isinstance(made, AssemblyDocument) == c.is_subassembly:
                    c._doc = made
        for group in groups.values():
            lead = next((c for c in group if c._doc is not None), group[0])
            for c in group:
                c._share = None if c is lead else lead
                if c is not lead and c._doc is not lead._doc:
                    c._doc = lead._doc  # (None while the lead's is not loaded: doc() then asks the lead)

    def _load_pinned(self) -> None:
        """Load now the document of every state a component is pinned to (once per state: the components pinned to
        it share it). A state that cannot be read (the server's answer, whatever it holds) makes every component
        pinned to it a "no_access" placeholder, as for a state that cannot be had; the components and their pins are
        kept as they came. Call after `share_state_docs`."""
        groups: dict[tuple, list[Component]] = {}
        for c in self._all_components():
            if c.state_key is not None and not c.placeholder:
                groups.setdefault(c.state_key, []).append(c)
        live = getattr(self, "live_docs", None)
        for group in groups.values():
            lead = next((c for c in group if c._share is None), group[0])
            try:
                lead.doc(live)
            except (DocumentError, ValueError, TypeError, KeyError, IndexError, AttributeError, RecursionError):
                for c in group:
                    c.placeholder, c._doc, c._share = "no_access", None, None

    def save_copy(self, path: str) -> str:
        """Write the assembly to `path` (.oswasm) as a copy, as it was read (each component's stored copy and file
        reference), writing no part files: the open document keeps its name, file and state (view-only Save a copy)."""
        from openswx.system import safefile
        p = safefile.with_ext(path, ".oswasm")
        safefile.write_text(p, json.dumps(self.to_dict(), indent=1))
        _note_saved(p)
        return str(p)

    def save(self, path: str | None = None) -> str:
        """Write the assembly to `path` (.oswasm). Each part (or subassembly) open in the session is saved to its own
        file first: the file it already has, or `<name>.oswprt` / `<name>.oswasm` beside the assembly, which then
        becomes that document's file. The assembly refers to those files (relative to itself) and keeps a copy of
        each part too, used when a file is missing. Parts that came from other formats (STEP, ...) are kept as
        copies only."""
        path = path or self.path
        if not path:
            raise DocumentError("no file path given")
        from openswx.system import safefile
        p = safefile.with_ext(path, ".oswasm")
        p.parent.mkdir(parents=True, exist_ok=True)
        files = self._save_parts(p.parent)
        for c in self._all_components():  # the current state of each part, kept as its copy
            if c.derived and "mirror" in c.derived:
                continue
            if c.link in files:
                c.file = files[c.link]
            c.part = c.doc(self.live_docs).to_dict()
        data = self.to_dict()
        # Component paths are resolved. Use the same base even when the save folder is a symlink.
        base = p.parent.resolve()
        for cd in data["components"]:
            if cd.get("file"):
                cd["file"] = _relative(cd["file"], base)
        safefile.write_text(p, json.dumps(data, indent=1))
        _note_saved(p)
        self.path, self.name, self.dirty = str(p), p.stem, False
        return str(p)

    def _save_parts(self, folder: Path) -> dict:
        """Save each open document a component links to into its own file; {document name: file path}. A document
        never saved goes beside the assembly under its own name, unless a file of that name is already there."""
        files: dict[str, str] = {}
        for c in self._all_components():
            name = c.link
            if name in files or (c.derived and "mirror" in c.derived) or name not in self.live_docs:
                continue
            doc = self.live_docs[name]
            if getattr(doc, "kind", "part") != ("assembly" if c.is_subassembly else "part") or doc is self:
                continue
            if getattr(doc, "path", None):
                if getattr(doc, "dirty", False):
                    doc.save()
            else:
                ext = ".oswasm" if getattr(doc, "kind", "part") == "assembly" else ".oswprt"
                target = folder / f"{_file_name(name)}{ext}"
                if target.exists():
                    raise DocumentError(
                        f"{target.name} is already in {folder}, and {name!r} (used by this assembly) has never been saved: "
                        f"save {name!r} to a file of its own first (activate_document, then save_part with a path), or "
                        f"save the assembly in another folder")
                doc.save(str(target))
                if doc.name != name:  # (Save As names a document after its file)
                    self.live_docs[doc.name] = self.live_docs.pop(name)
                    for x in self._all_components():
                        if x.link == name:
                            x.link = doc.name
            files[name] = files[doc.name] = str(Path(doc.path).resolve())
        return files

    def refresh_from_files(self) -> list[str]:
        """After opening the assembly from its file: read each component's part from its own file (so changes
        saved to the part since show), or follow it when that file is open as a document. Components whose file
        is gone keep the copy stored in the assembly; their names are returned."""
        base = Path(self.path).parent if self.path else Path.cwd()
        open_files = {str(Path(d.path).resolve()).lower(): n for n, d in self.live_docs.items()
                      if getattr(d, "path", None) and d is not self}
        missing, cache = [], {}
        for c in self._all_components():
            if not c.file:
                continue
            f = Path(c.file)
            f = (f if f.is_absolute() else base / f).resolve()
            c.file, c.missing, c._doc = str(f), False, None
            self._unshare([c])
            if str(f).lower() in open_files:
                c.link = open_files[str(f).lower()]
            elif f.exists():
                if f not in cache:
                    try:
                        cache[f] = json.loads(f.read_text(encoding="utf-8"))
                    except (OSError, ValueError):
                        cache[f] = None
                if cache[f] is not None:
                    c.part = cache[f]
                else:
                    c.missing = True
            else:
                c.missing = True
            if c.missing:
                missing.append(c.name)
        self.__dict__.pop("_ent_cache", None)
        self.__dict__.pop("_cut_cache", None)
        self.solve()
        return missing

    def _followed(self) -> dict:
        """The open documents the components show, each as edited so far: changes when one is edited in its tab
        (a subassembly's own components too, however deep, whether or not it is open itself)."""
        live, seen = {}, set()
        nested = [(c.link, c.part, c.ref) for c in self.components]
        while nested:
            link, part, ref = nested.pop()
            shown = self.live_docs.get(link) if isinstance(link, str) else None
            if shown is not None:
                live[link] = shown
            if getattr(shown, "kind", "part") != "assembly" and ref is None and isinstance(part, dict) and part.get("format") == FORMAT and id(part) not in seen:
                # a subassembly that is not open: its stored copy names the parts it links to (nothing is loaded)
                seen.add(id(part))
                inner = part.get("components")
                nested += [(c.get("link"), c.get("part"), c.get("ref")) for c in (inner if isinstance(inner, list) else [])
                           if isinstance(c, dict)]
        return {n: (id(d), getattr(d, "revision", 0), d._followed() if isinstance(d, AssemblyDocument) else None)
                for n, d in live.items()}

    def follow_edits(self) -> None:
        """Solve again when a part it shows was edited in its own tab since the last solve: its mates may have moved."""
        if getattr(self, "_solved_for", None) not in (None, self._followed()):
            self._solve_again()

    def _solve_again(self) -> None:
        """Solve after a part it shows changed outside it: unsaved changes only when that moved a component (the
        part's own changes are its file's)."""
        dirty, before = self.dirty, [c.x.copy() for c in self.components]
        self.revision += 1
        self.solve()
        self.dirty = dirty or any(not np.allclose(c.x, x, atol=1e-9) for c, x in zip(self.components, before))

    def _of_file(self, file) -> list:
        """The components whose own file is `file`."""
        key = str(Path(file).resolve()).lower()
        base = Path(self.path).parent if self.path else Path.cwd()
        named = [(c, component_file({"file": c.file}, base)) for c in self._all_components() if c.file]
        return [c for c, f in named if f is not None and str(f.resolve()).lower() == key]

    def _parts_changed(self, changed: list) -> None:
        for c in changed:
            c._doc = None
        self._unshare(changed)
        self.__dict__.pop("_ent_cache", None)
        self.__dict__.pop("_cut_cache", None)
        self._solve_again()

    def follow_file(self, file, name: str) -> None:
        """The part in `file` is open as document `name`: the components that refer to the file show it, as they do
        when the assembly is opened while its parts are open."""
        changed = [c for c in self._of_file(file) if c.link != name or name not in self.live_docs]
        if changed:
            for c in changed:
                c.link, c.missing = name, False
            self._parts_changed(changed)

    def file_closed(self, file, name: str) -> None:
        """Document `name`, the part in `file`, was closed: the components that followed it show the part as it is
        in the file, not as it was when the assembly was last saved."""
        changed = [c for c in self._of_file(file) if c.link == name and not c.is_subassembly]
        if not changed:
            return
        try:
            part = json.loads(Path(file).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return  # (gone or unreadable: the copy in the assembly)
        for c in changed:
            c.part = part
        self._parts_changed(changed)

    def has_newer_parts(self) -> bool:
        """Whether a component's part (or a part inside a subassembly) was saved by a newer openswx: open_part then
        opens the assembly view only, as for an assembly file of a newer format."""
        from openswx.exchange import migrate

        def newer(d) -> bool:
            if not isinstance(d, dict):
                return False
            if d.get("format") == FORMAT:
                return bool(migrate.newer(d, FORMAT)) or any(newer(c.get("part")) for c in d.get("components") or []
                                                             if isinstance(c, dict))
            return bool(migrate.newer(d, PART_FORMAT))
        return any(newer(c.part) for c in self._all_components())

    def _all_components(self) -> list:
        out = list(self.components)
        for i, c in sorted(self._parked, key=lambda e: e[0]):
            out.insert(min(i, len(out)), c)
        return out

    def _all_mates(self, base: bool = False) -> list:
        out = list(self.mates)
        for i, m in sorted(self._parked_mates, key=lambda e: e[0]):
            out.insert(min(i, len(out)), m)
        if base:  # as saved: every mate with its Default value (the overrides are in the configurations)
            out = [({**{k: v for k, v in m.items() if k != "_base"}, "value": m["_base"]} if "_base" in m else m) for m in out]
        return out

    def _unpark(self) -> None:
        self.components, self.mates = self._all_components(), self._all_mates()
        self._parked, self._parked_mates = [], []
        for m in self.mates:
            if "_base" in m:
                m["value"] = m.pop("_base")

    def _park(self) -> None:
        """Put the active configuration in force: its suppressed components (with what is patterned from them,
        and every mate touching them) leave the working lists, and its mate values replace the Default ones."""
        self._unpark()
        cfg = self.configurations.setdefault(self.active_config, {"suppressed": [], "mate_values": {}})
        names = {c.name for c in self.components}
        cfg["suppressed"] = [n for n in cfg.get("suppressed", []) if n in names]  # (deleted since: forgotten)
        gone = set(cfg["suppressed"])
        gone |= {c.name for c in self.components if c.derived and c.derived.get("seed") in gone}
        if gone:
            self._parked = [(i, c) for i, c in enumerate(self.components) if c.name in gone]
            self.components = [c for c in self.components if c.name not in gone]
            hit = lambda m: m["a"]["component"] in gone or m["b"]["component"] in gone  # noqa: E731
            self._parked_mates = [(i, m) for i, m in enumerate(self.mates) if hit(m)]
            self.mates = [m for m in self.mates if not hit(m)]
        if self.active_config != "Default":
            for m in self.mates:
                v = cfg.get("mate_values", {}).get(m["name"])
                if v is not None:
                    m["_base"], m["value"] = m.get("value"), v

    def add_configuration(self, name: str, copy_from: str | None = None) -> None:
        if not name or name in self.configurations:
            raise DocumentError(f"configuration {name!r} already exists" if name else "give the configuration a name")
        src = self.configurations.get(copy_from or self.active_config)
        if src is None:
            raise DocumentError(f"no configuration {copy_from!r}")
        self._checkpoint()
        self.configurations[name] = copy.deepcopy(src)
        self.active_config = name
        self._park()
        self.solve()

    def activate_configuration(self, name: str) -> None:
        if name not in self.configurations:
            raise DocumentError(f"no configuration {name!r}; this assembly has {list(self.configurations)}")
        self._checkpoint()
        self.active_config = name
        self._park()
        self.solve()

    def delete_configuration(self, name: str) -> None:
        if name == "Default":
            raise DocumentError("the Default configuration cannot be deleted")
        if name not in self.configurations:
            raise DocumentError(f"no configuration {name!r}")
        self._checkpoint()
        del self.configurations[name]
        if self.active_config == name:
            self.active_config = "Default"
        self._park()
        self.solve()

    def suppress_component(self, name: str, suppressed: bool = True, configuration: str | None = None) -> None:
        cfg_name = configuration or self.active_config
        if cfg_name not in self.configurations:
            raise DocumentError(f"no configuration {cfg_name!r}")
        if name not in {c.name for c in self._all_components()}:
            raise DocumentError(f"no component {name!r}")
        self._checkpoint()
        cfg = self.configurations[cfg_name]
        cur = [n for n in cfg.get("suppressed", []) if n != name]
        if suppressed:
            cur.append(name)
        elif cfg_name == self.active_config:
            self._unpark()  # (so the name is known again when the list is pruned)
        cfg["suppressed"] = cur
        self._park()
        self.solve()

    def save_display_state(self, name: str, hidden: list[str]) -> None:
        if not name:
            raise DocumentError("give the display state a name")
        known = {c.name for c in self._all_components()}
        bad = [h for h in hidden if h not in known]
        if bad:
            raise DocumentError(f"no component(s) {bad}")
        self._checkpoint()
        self.display_states[name] = {"hidden": list(dict.fromkeys(hidden))}
        self.display_state = name
        self.revision += 1
        self.dirty = True

    def activate_display_state(self, name: str | None) -> None:
        if name is not None and name not in self.display_states:
            raise DocumentError(f"no display state {name!r}; this assembly has {list(self.display_states)}")
        self._checkpoint()
        self.display_state = name
        self.revision += 1
        self.dirty = True

    def delete_display_state(self, name: str) -> None:
        if name not in self.display_states:
            raise DocumentError(f"no display state {name!r}")
        self._checkpoint()
        del self.display_states[name]
        if self.display_state == name:
            self.display_state = None
        self.revision += 1
        self.dirty = True

    def _checkpoint(self):
        self._undo.append(snapshots.pack(self.to_dict()))
        self._undo = self._undo[-50:]
        self._redo.clear()

    def undo(self):
        if not self._undo:
            raise DocumentError("nothing to undo")
        self._redo.append(snapshots.pack(self.to_dict()))
        self.load_dict(snapshots.unpack(self._undo.pop()), owned=True)

    def redo(self):
        if not self._redo:
            raise DocumentError("nothing to redo")
        self._undo.append(snapshots.pack(self.to_dict()))
        self.load_dict(snapshots.unpack(self._redo.pop()), owned=True)

    def duplicate_names(self) -> frozenset[str]:
        """Names (as shown) that more than one component has: a peer of a cloud assembly can write them (two equal
        names, or a name equal to the id another component is shown under), and so can a hand-edited file. Such a
        component is never addressed by its name (`component` refuses), never solved, and the mates naming it fail;
        the names are written back as they came."""
        return self._names()[1]

    def _names(self) -> tuple[dict, frozenset]:
        """(name -> component of the active list, duplicated names over every component), made again only when the
        component lists are replaced or change length, or a component is renamed."""
        parked = getattr(self, "_parked", [])
        stamp = (Component.names_changed, len(self.components), len(parked))
        got = self.__dict__.get("_name_index")
        if got is None or got[0] is not self.components or got[1] is not parked or got[2] != stamp:
            index, dup = self._build_names()
            got = self._name_index = (self.components, parked, stamp, index, dup)  # (the lists held: ids not reused)
        return got[3], got[4]

    def _build_names(self) -> tuple[dict, frozenset]:
        index: dict[str, Component] = {}
        dup: set[str] = set()
        for c in self.components:
            if c.name in index:
                dup.add(c.name)
            else:
                index[c.name] = c
        seen_parked: set[str] = set()
        for _, c in getattr(self, "_parked", []):
            if c.name in index or c.name in seen_parked:
                dup.add(c.name)
            seen_parked.add(c.name)
        return index, frozenset(dup)

    def component(self, name: str) -> Component:
        if name == ASSEMBLY:
            return self.__dict__.setdefault("_frame", _AssemblyFrame())
        index, dup = self._names()
        if name in dup:
            raise DocumentError(f"more than one component is named {name!r}: openswx does not guess which one is "
                                f"meant")
        found = index.get(name)
        if found is None:
            raise DocumentError(f"no component {name!r}")
        return found

    def insert(self, part, link: str | None, position=(0, 0, 0), rotation=(0, 0, 0), fixed=None) -> Component:
        if part is self:
            raise DocumentError("an assembly cannot contain itself")
        if part.body is None:
            raise DocumentError(f"{part.name} has no solid body to insert")
        self._checkpoint()
        base = part.name
        n = self._instance_number(base)
        rv = Rotation.from_euler("xyz", rotation, degrees=True).as_rotvec()
        comp = Component(f"{base}-{n}", part.to_dict(), link, [*rv, *position],
                         fixed if fixed is not None else not self.components)
        self.components.append(comp)
        self.solve()
        return comp

    def _pinned_doc(self, probe: Component, need_body: bool = True):
        """The document showing `probe`'s pinned state: the one a component already pinned to that state uses (made
        once per state), else made from `probe.part`. DocumentError when it has no solid body (need_body)."""
        key = probe.state_key
        same = next((x for x in self._all_components() if key is not None and x.state_key == key
                     and not x.placeholder and x is not probe), None)
        doc = same.doc() if same is not None else probe.doc()
        if need_body and doc.body is None:
            raise DocumentError(f"{doc.name} has no solid body to insert")
        return doc

    def insert_state(self, name: str, part: dict, ref: dict, position=(0, 0, 0), rotation=(0, 0, 0),
                     fixed=None) -> Component:
        """Insert a component pinned to a cloud state (a cloud assembly): `ref` ({"document", "seq", "version"?}),
        `part` its state as `load_dict` takes it (a subassembly's filled), named `<name>-<n>`. Components pinned to the
        same state share its document."""
        if not valid_ref(ref):
            raise DocumentError("not a state a component can be pinned to")
        rv = Rotation.from_euler("xyz", rotation, degrees=True).as_rotvec()
        comp = Component(f"{name}-{self._instance_number(name)}", part, None, [*rv, *position],
                         fixed if fixed is not None else not self.components)
        comp.ref = dict(ref)
        comp._doc = self._pinned_doc(comp)
        self._checkpoint()
        self.components.append(comp)
        self.share_state_docs()
        self.solve()
        return comp

    def replace_with_state(self, name: str, part: dict, ref: dict, all_instances: bool = False,
                           need_body: bool = True) -> list[str]:
        """Replace Components with a cloud state (a cloud assembly): the component (all_instances: every component
        pinned to its state, or sharing its part) is pinned to `ref` and shows `part`, keeping where it is; mates
        that no longer find their faces fail. need_body=False: a state without a solid body is taken too (an update
        to a newer state of the same document). Returns the replaced names."""
        if not valid_ref(ref):
            raise DocumentError("not a state a component can be pinned to")
        c = self.component(name)
        key = c.state_key
        targets = [x for x in self.components if x is c or all_instances and not x.derived and (
            x.state_key == key if key is not None else x.part is c.part)]
        return self.pin_components(targets, part, ref, need_body)

    def pin_components(self, targets: list, part: dict, ref: dict, need_body: bool = False) -> list[str]:
        """Pin exactly the components `targets` (a cloud assembly's) to `ref`, showing `part`, keeping where they are,
        then solve (replace_with_state; a re-pin after Edit Part in context). Returns their names."""
        if not valid_ref(ref):
            raise DocumentError("not a state a component can be pinned to")
        if not targets:
            return []
        probe = Component(targets[0].name, part, None, [0.0] * 6, False)
        probe.ref = dict(ref)
        doc = self._pinned_doc(probe, need_body)
        self._checkpoint()
        for x in targets:
            x.part, x.link, x.file, x.ref, x._doc, x.follows = part, None, None, dict(ref), None, None
            x.placeholder, x.deleted = None, False
            x.raw.pop("ref", None)
        self._unshare(targets)
        targets[0]._doc = doc
        self.share_state_docs()
        self.__dict__.pop("_ent_cache", None)
        self.__dict__.pop("_cut_cache", None)
        self.solve()
        return [x.name for x in targets]

    def move(self, name: str, position=None, rotation=None) -> None:
        c = self.component(name)
        self._checkpoint()
        c.place()  # (placed by this move: an unshowable position given before is replaced)
        if position is not None:
            c.x[3:] = position
        if rotation is not None:
            c.x[:3] = Rotation.from_euler("xyz", rotation, degrees=True).as_rotvec()
        if not c.fixed:  # the dragged part leads (driven mates follow it), then it settles if fully mated
            self.solve(hold_pose={name: c.x.copy()})
        self.solve()

    def set_fixed(self, name: str, fixed: bool) -> None:
        self._checkpoint()
        self.component(name).fixed = fixed
        self.solve()

    def replace_component(self, name: str, part, link: str | None, all_instances: bool = False) -> list[str]:
        """Replace Components: swap a component's part (keeping where it is); mates are re-resolved on the new
        part and any that no longer find their faces are reported failing. Returns the replaced names."""
        c = self.component(name)
        self._checkpoint()
        targets = [x for x in self.components if x.part is c.part] if all_instances else [c]
        data = part.to_dict() if hasattr(part, "to_dict") else part
        for x in targets:
            x.part, x.link, x._doc, x.follows = data, link, None, None
            f = getattr(part, "path", None) if link is None else None  # (a native file it came from: referred to)
            x.file = str(Path(f).resolve()) if f and Path(f).suffix.lower() in (".oswprt", ".oswasm") else None
        self._unshare(targets)
        self.__dict__.pop("_ent_cache", None)
        self.__dict__.pop("_cut_cache", None)
        self.solve()
        return [x.name for x in targets]

    def delete_component(self, name: str) -> None:
        self.component(name)
        self._checkpoint()
        gone = {name} | {c.name for c in self.components if c.derived and c.derived.get("seed") == name}
        self.components = [c for c in self.components if c.name not in gone]
        self.mates = [m for m in self.mates if m["a"]["component"] not in gone and m["b"]["component"] not in gone]
        self.solve()

    def _instance_number(self, base: str) -> int:
        """The next instance number of a part: one past the highest in use (counting instances gave a deleted
        component's number to the next one inserted - or the number of one still there)."""
        used = [0]
        for c in self.components:
            head, _, tail = c.name.rpartition("-")
            if head == base and tail.isdigit():
                used.append(int(tail))
        return max(used) + 1

    def _feature_name(self, base: str) -> str:
        used = [0] + [int(f["name"][len(base):]) for f in self.features
                      if f["name"].startswith(base) and f["name"][len(base):].isdigit()]
        return f"{base}{max(used) + 1}"

    def _new_instance(self, seed: Component, feature: str, **extra) -> Component:
        base = seed.name.rsplit("-", 1)[0]
        n = self._instance_number(base)
        comp = Component(f"{base}-{n}", seed.part, seed.link, seed.x.tolist(), False,
                         {"feature": feature, "seed": seed.name, **extra})
        comp.file, comp.ref, comp.follows = seed.file, copy.deepcopy(seed.ref), seed.follows
        self.components.append(comp)
        return comp

    def add_component_pattern(self, kind: str, seeds: list[str], count: int, spacing: float = 0.0,
                              direction=(1, 0, 0), axis_origin=(0, 0, 0), axis_dir=(0, 0, 1),
                              angle: float = 360.0) -> dict:
        """Linear / circular component pattern; instances follow their seed when it moves."""
        if kind not in ("linear", "circular"):
            raise DocumentError("pattern kind must be linear or circular")
        if count < 2:
            raise DocumentError("count must be at least 2")
        for sname in seeds:
            if self.component(sname).derived:
                raise DocumentError(f"{sname} is itself a pattern/mirror instance")
        self._checkpoint()
        name = self._feature_name("LocalLPattern" if kind == "linear" else "LocalCirPattern")
        feat = {"id": new_id(), "name": name, "type": kind, "seeds": seeds, "count": int(count), "spacing": float(spacing),
                "direction": list(direction), "axis_origin": list(axis_origin), "axis_dir": list(axis_dir), "angle": float(angle)}
        self.features.append(feat)
        for sname in seeds:
            for k in range(1, count):
                self._new_instance(self.component(sname), name, index=k)
        self.solve()
        return feat

    def mirror_component(self, seeds: list[str], plane_origin=(0, 0, 0), plane_normal=(1, 0, 0)) -> dict:
        """Mirror Components (opposite hand): driven copies reflected through a world plane."""
        for sname in seeds:
            self.component(sname)
        if np.linalg.norm(plane_normal) < 1e-12:
            raise DocumentError("mirror plane normal is zero")
        self._checkpoint()
        name = self._feature_name("MirrorComponent")
        feat = {"id": new_id(), "name": name, "type": "mirror", "seeds": seeds, "origin": list(plane_origin), "normal": list(plane_normal)}
        self.features.append(feat)
        for sname in seeds:
            c = self._new_instance(self.component(sname), name, mirror=True)
            c.x = np.zeros(6)
        self.solve()
        return feat

    def delete_feature(self, name: str) -> None:
        if not any(f["name"] == name for f in self.features):
            raise DocumentError(f"no assembly feature {name!r}")
        self._checkpoint()
        gone = {c.name for c in self.components if c.derived and c.derived.get("feature") == name}
        self.features = [f for f in self.features if f["name"] != name]
        self.components = [c for c in self.components if c.name not in gone]
        self.mates = [m for m in self.mates if m["a"]["component"] not in gone and m["b"]["component"] not in gone]
        self.solve()

    def _update_derived(self) -> None:
        feats = {f["name"]: f for f in self.features}
        for c in self.components:
            if not c.derived:
                continue
            f = feats.get(c.derived.get("feature"))
            try:
                seed = self.component(c.derived.get("seed"))
            except DocumentError:
                continue
            if f is None or f["type"] == "mirror":
                continue
            k = c.derived.get("index", 1)
            c.place()  # (openswx makes an instance's pose from its seed's)
            Rs, ts = seed.matrix()
            if f["type"] == "linear":
                d = np.array(f["direction"], float)
                d = d / (np.linalg.norm(d) or 1.0)
                c.x = np.array([*seed.x[:3], *(ts + d * f["spacing"] * k)])
            else:
                ang = math.radians(f["angle"]) / (f["count"] if abs(f["angle"] - 360.0) < 1e-9 else f["count"] - 1)
                ax = np.array(f["axis_dir"], float)
                R = Rotation.from_rotvec(ax / np.linalg.norm(ax) * ang * k)
                o = np.array(f["axis_origin"], float)
                c.x = np.array([*(R * Rotation.from_matrix(Rs)).as_rotvec(), *(R.apply(ts - o) + o)])

    def _source_and_mirror(self, c, shown):
        """The source document and, for an opposite-hand copy, the seed placement and mirror plane."""
        if not (c.derived and c.derived.get("mirror")):
            return c.doc(self.live_docs), None
        from build123d import Plane
        feature = next((f for f in self.features if f["name"] == c.derived.get("feature")), None)
        if feature is None:
            return None, None
        try:
            seed = self.component(c.derived.get("seed"))
        except DocumentError:
            return None, None
        seed_at = seed.location(self.shown_pose(seed) if shown else None)
        key = (tuple(self.shown_pose(seed) if shown else seed.x), tuple(feature["origin"]), tuple(feature["normal"]))
        return seed.doc(self.live_docs), (seed_at, Plane(origin=feature["origin"], z_dir=feature["normal"]), key)

    def _local_body(self, c: Component, shown: bool = False):
        """A component's geometry in its own frame (mirrored components: the reflected seed, placed at identity;
        shown: of the seed where it is shown, see shown_pose - for display only, never for mates)."""
        doc, mirror = self._source_and_mirror(c, shown)
        if doc is None:
            return None
        # (a subassembly comes assembled: its exploded view is a picture of its own, not where its parts are)
        return self._modified_body(c, doc.assembled_body if isinstance(doc, AssemblyDocument) else doc.body, mirror)

    def _modified_body(self, c, body, mirror):
        if mirror and body is not None:  # (kept while the seed's body, its place and the plane are the same)
            seed_at, plane, at = mirror
            cache = self.__dict__.setdefault("_mirror_cache", {})
            hit = cache.get((c.name, id(body), at))
            if hit is None or hit[0] is not body:
                if len(cache) > max(64, 4 * len(self.components)):
                    cache.clear()
                hit = cache[(c.name, id(body), at)] = (body, body.moved(seed_at).mirror(plane))
            body = hit[1]
        return self._apply_cuts(c, body)

    def _apply_cuts(self, c: Component, body):
        """Assembly cut features (Hole Series / assembly Extruded Cut) on a component, in its own frame: they
        belong to the assembly, the part file is untouched. Cached per pose and set of features."""
        cuts = [f for f in self.features if f["type"] == "cut" and (not f.get("components") or c.name in f["components"])]
        if body is None or not cuts:
            return body
        key = (c.name, id(body), tuple(np.round(c.x, 9)), json.dumps(cuts, sort_keys=True))
        cache = self.__dict__.setdefault("_cut_cache", {})
        hit = cache.get(key)
        if hit is not None and hit[0] is body:
            return hit[1]
        out = body
        inv = c.location().inverse()
        for f in cuts:
            res = out.cut(_cut_tool(f, self).moved(inv))
            out = Compound(list(res.solids())) if res is not None else out
        if len(cache) > max(64, 4 * len(self.components)):
            cache.clear()
        cache[key] = (body, out)
        return out

    def add_cut(self, kind: str, components: list[str] | None = None, **p) -> dict:
        """An assembly cut: kind 'hole' (position, direction, diameter, depth or through) or 'extrude' (a
        closed planar polygon `profile` of world points, cut along its normal - reverse flips - to depth or
        through). components: the ones it cuts (default: every component it meets)."""
        for name in components or []:
            self.component(name)
        self._checkpoint()
        feat = {"id": new_id(), "name": self._feature_name("Hole" if kind == "hole" else "Cut-Extrude"), "type": "cut", "kind": kind,
                "components": list(components or []), **p}
        _cut_tool(feat, self)  # validate
        self.features.append(feat)
        self.revision += 1
        self.dirty = True
        return feat

    def add_explode_step(self, components: list[str], direction, distance: float) -> dict:
        for n in components:
            self.component(n)
        d = np.array(direction, float)
        if np.linalg.norm(d) < 1e-12:
            raise DocumentError("explode direction is zero")
        self._checkpoint()
        step = {"name": f"Explode Step{len(self.explode['steps']) + 1}", "components": components,
                "direction": (d / np.linalg.norm(d)).tolist(), "distance": float(distance)}
        self.explode["steps"].append(step)
        self.explode["active"] = True
        self.revision += 1
        return step

    def set_exploded(self, on: bool, clear: bool = False) -> None:
        self._checkpoint()
        if clear:
            self.explode = {"steps": [], "active": False}
        else:
            self.explode["active"] = bool(on)
        self.revision += 1

    def _explode_offset(self, name: str) -> np.ndarray:
        off = np.zeros(3)
        if self.explode.get("active"):
            for st in self.explode["steps"]:
                if name in st["components"]:
                    off += np.array(st["direction"]) * st["distance"]
        return off

    def motion(self, mate: str, start: float, end: float, frames: int = 24) -> list[dict]:
        """Drive a distance/angle mate from start to end (a linear motor); returns each component pose per frame."""
        m = next((m for m in self.mates if m["name"] == mate), None)
        if m is None or m["type"] not in ("distance", "angle"):
            raise DocumentError("motion needs a distance or angle mate to drive")
        if frames < 2:
            raise DocumentError("frames must be at least 2")
        saved = (m["value"], [c.x.copy() for c in self.components], self.status, self.revision)
        out = []
        try:
            for k in range(frames):
                m["value"] = start + (end - start) * k / (frames - 1)
                st = self.solve()
                out.append({"value": m["value"], "ok": not set(st["failing"]) - set(st.get("malformed", ())),
                            "poses": {c.name: c.x.tolist() for c in self.components}})
        finally:
            m["value"] = saved[0]
            for c, x in zip(self.components, saved[1]):
                c.x = x
            self.status, self.revision = saved[2], saved[3]
        return out

    def add_mate(self, mtype: str, a: dict, b: dict, value: float | None = None, aligned: bool = False,
                 a2: dict | None = None, b2: dict | None = None, value2: float | None = None) -> dict:
        if mtype not in MATES:
            raise DocumentError(f"unknown mate {mtype!r}; expected one of {sorted(MATES)}")
        if mtype in ("distance", "angle") and value is None:
            raise DocumentError(f"{mtype} mate needs a value")
        if mtype == "width" and (a2 is None or b2 is None):
            raise DocumentError("a width mate needs two faces on each component")
        if mtype in ("symmetric", "slot") and a2 is None:
            raise DocumentError("symmetric needs a symmetry plane (entity3); slot needs the second slot face (entity3)")
        if mtype == "hinge" and (a2 is None or b2 is None):
            raise DocumentError("a hinge mate needs the two cylindrical faces and two planar faces (entity3, entity4)")
        if mtype in ("rack_pinion", "screw") and not value:
            raise DocumentError("rack_pinion needs the pinion pitch diameter; screw needs the pitch (mm per turn)")
        if mtype in ("limit_distance", "limit_angle"):
            if value is None or value2 is None or value2 < value:
                raise DocumentError("limit mates need value (minimum) <= value2 (maximum)")
        self._checkpoint()
        counter = self.mate_counter
        label = {"coincident": "Coincident", "parallel": "Parallel", "perpendicular": "Perpendicular",
                 "distance": "Distance", "angle": "Angle", "concentric": "Concentric", "tangent": "Tangent",
                 "lock": "Lock", "width": "Width", "gear": "Gear", "symmetric": "Symmetric", "slot": "Slot",
                 "limit_distance": "LimitDistance", "limit_angle": "LimitAngle", "cam": "CamMateTangent", "path": "PathMate",
                 "rack_pinion": "RackPinion", "screw": "Screw", "hinge": "Hinge", "universal_joint": "UniversalJoint",
                 "linear_coupler": "LinearCoupler", "connection": "Magnetic"}[mtype]
        name = self._mate_name(label)
        mate = {"id": new_id(), "name": name, "type": mtype, "a": a, "b": b, "value": value, "aligned": aligned}
        if a2 is not None:
            mate.update(a2=a2, b2=b2)
        if value2 is not None:
            mate["value2"] = value2
        if mtype == "gear":  # remember both components' starting orientations (rotation is measured from here)
            if value is None or value == 0:
                raise DocumentError("a gear mate needs a non-zero ratio (teeth B / teeth A)")
            mate["init"] = [self.component(a["component"]).x[:3].tolist(), self.component(b["component"]).x[:3].tolist()]
        if mtype in MOTION_MATES:  # rotations and travel are measured from these poses
            mate["init6"] = [self.component(a["component"]).x.tolist(), self.component(b["component"]).x.tolist()]
        if mtype == "lock":  # remember the current relative pose
            ca, cb = self.component(a["component"]), self.component(b["component"])
            Ra, ta = ca.matrix()
            Rb, tb = cb.matrix()
            mate["rel"] = [*Rotation.from_matrix(Ra.T @ Rb).as_rotvec(), *(Ra.T @ (tb - ta))]
        self.mate_counter = max(counter, int(name[len(label):]))  # (kept for older openswx reading the file)
        self.mates.append(mate)
        st = self.solve()
        if mate["name"] in st["failing"] and mate["name"] not in st.get("malformed", ()):  # (the solver's verdict)
            self.mates.pop()
            self._undo.pop()
            self.mate_counter = counter
            self.solve()
            raise DocumentError(f"{mate['name']} cannot be satisfied with the existing mates (over-defined)")
        return mate

    def _mate_name(self, label: str) -> str:
        """A new mate's name: `label` and one past the highest number among mate names `label<digits>` (parked
        mates included), as feature names are made: two users offline do not share a counter."""
        pat = re.compile(re.escape(label) + r"([0-9]+)")
        mates = [*self._all_mates(), *(m for _, m in getattr(self, "_bad_mates", []))]  # (a kept one's name too)
        used = [int(g.group(1)) for m in mates if isinstance(m, dict) and isinstance(m.get("name"), str)
                for g in [pat.fullmatch(m["name"])] if g]
        return f"{label}{max(used, default=0) + 1}"

    def edit_mate(self, name: str, value: float | None = None, aligned: bool | None = None) -> None:
        m = next((m for m in self.mates if m["name"] == name), None)
        if m is None:
            raise DocumentError(f"no mate {name!r}")
        self._checkpoint()
        if value is not None:
            if self.active_config != "Default":  # this configuration's own value; the others keep theirs
                m.setdefault("_base", m.get("value"))
                self.configurations[self.active_config].setdefault("mate_values", {})[name] = value
            m["value"] = value
        if aligned is not None:
            m["aligned"] = aligned
        self.solve()

    def delete_mate(self, name: str) -> None:
        self._checkpoint()
        self.mates = [m for m in self.mates if m["name"] != name]
        self.solve()

    def _local_entity(self, ref: dict):
        """Resolve a mate reference to local geometry: ('plane', p, n) or ('axis', p, d). Results are cached
        per component body and reference (resolving a face matches it against every face of the part)."""
        comp = self.component(ref["component"])
        body = self._local_body(comp) if ("face" in ref or "edge" in ref or "line" in ref) else None
        key = (comp.name, id(body), repr(sorted(ref.items())))
        cache = self.__dict__.setdefault("_ent_cache", {})
        hit = cache.get(key)
        if hit is not None and hit[0] is body:
            return (comp,) + hit[1]
        out = self._resolve_entity(comp, ref)
        if len(cache) > max(512, 8 * len(self.mates)):  # (room for every mate: a smaller cache never hits)
            cache.clear()
        cache[key] = (body, out[1:])
        return out

    def _resolve_entity(self, comp, ref: dict):
        if "edge" in ref:  # path mates: the local edge itself
            from openswx.core.geom import resolve_edge
            return comp, "edge", np.zeros(3), np.zeros(3), resolve_edge(self._local_body(comp), ref["edge"])
        if "line" in ref:  # a straight edge: a point on it + its direction
            from openswx.core.geom import resolve_edge
            e = resolve_edge(self._local_body(comp), ref["line"])
            p, d = e.position_at(0.5), e.tangent_at(0.5)
            return comp, "line", np.array([p.X, p.Y, p.Z]), np.array([d.X, d.Y, d.Z]), 0.0
        if "vertex" in ref:  # a vertex (part coordinates)
            return comp, "vertex", np.array(ref["vertex"], float), np.zeros(3), 0.0
        if "point" in ref:  # a connection point (magnetic mate): point + direction in the part
            return comp, "cpoint", np.array(ref["point"]["point"], float), np.array(ref["point"]["normal"], float), 0.0
        if "plane" in ref:  # a component reference plane (Front / Top / Right) given as point + normal
            return comp, "plane", np.array(ref["plane"]["point"], float), np.array(ref["plane"]["normal"], float), 0.0
        if "face" not in ref:  # whole component (lock mate)
            return comp, "component", np.zeros(3), np.zeros(3), 0.0
        body = self._local_body(comp)
        face = resolve_face(body, ref["face"])
        kind = face.geom_type.name.lower()
        if ref.get("as_shape"):  # cam mates: any face, queried by closest point
            return comp, "shape", np.zeros(3), np.zeros(3), face
        if kind == "plane":
            p = face.center()
            n = face_normal(face, p)
            return comp, "plane", np.array([p.X, p.Y, p.Z]), np.array([n.X, n.Y, n.Z]), 0.0
        for e in face.edges():
            if e.geom_type.name.lower() == "circle":
                c, d = e.arc_center, e.normal()
                return comp, "axis", np.array([c.X, c.Y, c.Z]), np.array([d.X, d.Y, d.Z]), float(e.radius)
        raise DocumentError("mate faces must be planar or cylindrical")

    def _mate_system(self, hold: dict, hold_pose: dict):
        """The mates as equations in the free components' poses: (free, idx, x0, ents, comp_x, residuals). A
        component that cannot be shown (an unshowable position, a placeholder) is not free, and its mates fail."""
        dup = self.duplicate_names()  # (never solved, and a mate naming one is never guessed: it fails)
        held = {c.name for c in self.components if c.unplaced or c.placeholder} | dup
        free = [c for c in self.components if not c.fixed and not c.derived and c.name not in held]
        idx = {c.name: i for i, c in enumerate(free)}
        x0 = np.concatenate([c.x for c in free]) if free else np.zeros(0)
        ents = []
        for m in self.mates:
            on = {m[k].get("component") for k in ("a", "b", "a2", "b2") if isinstance(m.get(k), dict)}
            if on & dup:
                ents.append((m, None, "more than one component has a name it uses", None))
                continue
            if on & held:
                ents.append((m, None, "a component it names cannot be shown", None))
                continue
            try:
                extra = (self._local_entity(m["a2"]), self._local_entity(m["b2"]) if m.get("b2") else None) if m.get("a2") else None
                ents.append((m, self._local_entity(m["a"]), self._local_entity(m["b"]), extra))
            except Exception as exc:  # missing face after a part edit
                ents.append((m, None, str(exc), None))

        def comp_x(comp, X):
            return X[6 * idx[comp.name]: 6 * idx[comp.name] + 6] if comp.name in idx else comp.x

        def mate_term(m, ea, eb, extra):
            def value(X):
                return _mate_residual(m, ea, eb, comp_x(ea[0], X), comp_x(eb[0], X), extra,
                                      (comp_x(extra[0][0], X), comp_x(extra[1][0], X) if extra[1] else None) if extra else None)
            on = [ea[0], eb[0], *(e[0] for e in extra or () if e)]
            return m["name"], value, tuple(dict.fromkeys(idx[c.name] for c in on if c.name in idx))

        terms = [mate_term(m, ea, eb, extra) for m, ea, eb, extra in ents if ea is not None]
        for name, rv in hold.items():
            if name in idx:
                terms.append(("(held)", lambda X, c=self.component(name), rv=np.asarray(rv, float):
                              list((comp_x(c, X)[:3] - rv) * 100.0), (idx[name],)))
        for name, xp in hold_pose.items():
            if name in idx:
                terms.append(("(held)", lambda X, c=self.component(name), xp=np.asarray(xp, float):
                              list((comp_x(c, X) - xp) * 100.0), (idx[name],)))
        residuals = _Equations(terms, len(free))
        return free, idx, x0, ents, comp_x, residuals

    def _mate_status(self, X, free, idx, ents, residuals) -> dict:
        """The status {failing, dof, state} at poses X (the free components' poses, concatenated); moves nothing
        and commits no unwrapped angle."""
        res, owners = residuals(X)
        # degrees of freedom per component (6 minus constrained directions)
        dof = {c.name: 6 for c in free}  # (a component no mate holds keeps all six)
        if len(X) and len(res):
            # Each orientation as its shortest rotation vector: at a whole number of turns (where the solver can end) the
            # vector's direction turns nothing, and a constrained rotation would count as free.
            X = np.array(X, float)
            for k in range(0, len(X), 6):
                X[k:k + 3] = Rotation.from_rotvec(X[k:k + 3]).as_rotvec()
            J = residuals.difference(X, np.full(len(X), 1e-7), np.full(len(X), 1e-7))
            rows = np.cumsum([0] + [len(r) for r in residuals._parts(X)])
            split = []  # mates that share no component are independent: one decomposition for each group of them
            for comps, terms in residuals.islands():
                at = [r for k in terms for r in range(rows[k], rows[k + 1])]
                if at:
                    part = J[np.ix_(at, [6 * i + k for i in comps for k in range(6)])]
                    split.append((comps, *np.linalg.svd(part)[1:]))
            top = max((s[0] for _, s, _ in split), default=0.0)  # (the largest singular value of the whole system)
            for comps, s, vt in split:
                null = vt[int((s > 1e-6 * max(1.0, top)).sum()):]
                for n, i in enumerate(comps):
                    dof[free[i].name] = int(np.linalg.matrix_rank(null[:, 6 * n:6 * n + 6], tol=1e-6)) if null.size else 0
        for m in self.mates:  # (trial evaluations: nothing to commit)
            m.pop("_pending", None)
        failing = sorted({owners[i] for i, r in enumerate(res) if abs(r) > 1e-6 and owners[i] != "(held)"})
        failing += [m["name"] for m, ea, eb, _x in ents if ea is None]
        bad = [self.bad_mate_name(i, m) for i, m in getattr(self, "_bad_mates", [])]  # (never solved)
        return {"failing": failing + bad, "malformed": bad, "dof": dof,
                "state": "over_defined" if failing else ("fully_defined" if not any(dof.values()) else "under_defined")}

    def evaluate(self) -> dict:
        """The mate status at the current positions, as solve() reports it, moving nothing: positions, pattern
        instances and mates' unwrapped angles stay as they are (a cloud assembly shows positions as given)."""
        free, idx, x0, ents, _comp_x, residuals = self._mate_system({}, {})
        self.status = self._mate_status(x0, free, idx, ents, residuals)
        self.revision += 1
        return self.status

    def solve(self, hold: dict | None = None, hold_pose: dict | None = None) -> dict:
        """Solve the mates. hold: {component: rotvec} orientations kept while the rest solves (Rotate
        Component drives mechanical mates this way: the turned part may still slide); hold_pose:
        {component: x} whole poses kept (a dragged part leading)."""
        self._solved_for = self._followed()
        free, idx, x0, ents, comp_x, residuals = self._mate_system(hold or {}, hold_pose or {})
        res0, owners = residuals(x0)

        def run(start):
            s = least_squares(lambda X: residuals(X)[0], start, jac=residuals.jacobian, method="trf", xtol=1e-12, ftol=1e-12, gtol=1e-12,
                              max_nfev=200 * (len(start) + 1))
            return s.x, float(np.abs(residuals(s.x)[0]).max(initial=0.0))

        if len(res0) and len(x0):
            X, worst = run(x0)
            if worst > 1e-6:
                # flipped mates start at a zero-gradient point: retry with each free component turned 180 degrees
                for c in free:
                    for axis in np.eye(3):
                        seed = X.copy()
                        k = 6 * idx[c.name]
                        r = Rotation.from_rotvec(axis * math.pi) * Rotation.from_rotvec(seed[k:k + 3])
                        seed[k:k + 3] = r.as_rotvec()
                        X2, w2 = run(seed)
                        if w2 < worst:
                            X, worst = X2, w2
                        if worst <= 1e-6:
                            break
                    if worst <= 1e-6:
                        break
        else:
            X = x0
        for m in self.mates:  # trial evaluations must not move the unwrapped angles
            m.pop("_pending", None)
        residuals(X)
        for m in self.mates:  # commit them from the solution
            if "_pending" in m:
                m["unwrap"] = m.pop("_pending")
        for c in free:
            c.x = comp_x(c, X).copy()
        self._update_derived()
        self.status = self._mate_status(X, free, idx, ents, residuals)
        self.revision += 1
        self.dirty = True
        return self.status

    def shown_pose(self, c: Component) -> np.ndarray:
        """Where component `c` is shown: its pose in the active alternate position when one is active and has
        it (this user's view: nothing moves), else `c.x`."""
        name = getattr(self, "active_alternate_position", None)
        if name:
            alt = (getattr(self, "alternate_positions", None) or {}).get(name)
            p = _pose_of(alt.get(c.name)) if isinstance(alt, dict) else None
            if p is not None:
                return np.array(p, float)
        return c.x

    def assembled_shapes(self, shown: bool = True) -> list:
        """(component, placed shape) of what the assembly is made of: no envelopes, and no exploded view (it only
        moves the picture). shown: where the active alternate position has them, else where the mates do."""
        return self._placed_shapes("shown" if shown else "mated", shown, False, [c for c in self.components if not c.envelope])

    @property
    def assembled_body(self):
        """`body` without the exploded view."""
        return self._one_body("_assembled_body", [s for _, s in self.assembled_shapes()])

    def world_shapes(self):
        """(component, shape) as they are on screen: exploded, envelopes included."""
        return self._placed_shapes("screen", True, True, self.components)

    def _placed_shapes(self, use: str, shown: bool, exploded: bool, components: list) -> list:
        """[(component, its body placed)]. A component whose body and place did not change since the last call for
        the same `use` gives the same shape object again, so what is kept per shape (its display mesh) is still found."""
        kept = self.__dict__.setdefault("_placed", {})
        out, placed, before = [], {}, kept.get(use, {})
        for c in components:
            body = self._local_body(c, shown)
            if body is None:
                continue
            pose, off = self.shown_pose(c) if shown else c.x, self._explode_offset(c.name) if exploded else np.zeros(3)
            at = (tuple(pose), tuple(off))
            hit = before.get(c.name)
            if hit is None or hit[0] is not body or hit[1] != at:
                shape = body.moved(c.location(pose))
                if off.any():
                    shape = shape.moved(Location(Vector(*off)))
                hit = (body, at, shape)
            placed[c.name] = hit
            out.append((c, hit[2]))
        kept[use] = placed
        return out

    @property
    def body(self):
        return self._one_body("_body", [s for c, s in self.world_shapes() if not c.envelope])  # (envelopes are reference only)

    def _one_body(self, use: str, shapes: list):
        """The shapes as one body: the same one while nothing in it changed, as a part has between rebuilds."""
        if not shapes:
            return None
        kept = self.__dict__.get(use)
        if kept is None or len(kept[0]) != len(shapes) or any(a is not b for a, b in zip(kept[0], shapes)):
            kept = self.__dict__[use] = (shapes, Compound([sol for s in shapes for sol in s.solids()]))
        return kept[1]

    def _mass_shapes(self):
        """Keep each leaf's density through nested placements, mirrors and assembly cuts."""
        for c in self.components:
            if c.envelope:
                continue
            doc, mirror = self._source_and_mirror(c, shown=False)
            if doc is None:
                continue
            if isinstance(doc, AssemblyDocument):
                bodies = doc._mass_shapes()
            else:
                bodies = [(doc.body, doc.material["density"])]
            for body, density in bodies:
                local = self._modified_body(c, body, mirror)
                if local is not None:
                    yield local.moved(c.location()), density

    def mass_properties(self):
        from openswx.core.features._base import assembly_mass_properties
        return assembly_mass_properties(self._mass_shapes())

    def _geometry_summary(self) -> dict:
        # Mass properties integrate every component. The viewport only needs the component tree.
        key = (self.revision, tuple((tuple(np.round(c.x, 9)), id(c.part), c.doc(self.live_docs).revision)
                                    for c in self.components), self._followed())
        cached = getattr(self, "_mp_cache", None)
        if cached and cached[0] == key:
            mp = cached[1]
        else:  # volume and body count do not depend on where components sit: sum the (cached) part values
            # a fast (fixed-order) volume for the summary; get_mass_properties integrates to full accuracy
            from nanocct.BRepGProp import BRepGProp
            from nanocct.GProp import GProp_GProps
            vol, nb = 0.0, 0
            before, volumes = self.__dict__.get("_volumes", {}), {}  # id(body) -> (body, volume of each solid)
            for c in self.components:
                body = None if c.envelope else self._local_body(c)  # (envelopes are reference only)
                if body is None:
                    continue
                hit = volumes.get(id(body)) or before.get(id(body))
                if hit is None or hit[0] is not body:
                    hit = (body, [])
                    for sol in body.solids():
                        g = GProp_GProps()
                        BRepGProp.VolumeProperties_s(sol.wrapped, g)
                        hit[1].append(g.Mass())
                volumes[id(body)] = hit
                for v in hit[1]:
                    vol, nb = vol + v, nb + 1
            self._volumes = volumes
            mp = {"volume": vol, "bodies": nb}
            self._mp_cache = (key, mp)
        return {"volume_mm3": round(mp["volume"], 6), "bodies": mp["bodies"]}

    def summary(self, *, include_volume: bool = True) -> dict:
        geometry = self._geometry_summary() if include_volume else {}
        coll = getattr(self, "_collab", None) if self.cloud else None
        marks = coll.update_marks() if coll is not None and hasattr(coll, "update_marks") else None
        cloud = {} if marks is None else {"cloud_updates": coll.cloud_banner()}
        pending = coll.pending_repin_ids() if marks is not None and hasattr(coll, "pending_repin_ids") else frozenset()
        dup = self.duplicate_names() if marks is not None else frozenset()
        return {**cloud, "kind": "assembly", "name": self.name, "path": self.path, "revision": self.revision,
                "dirty": self.dirty, "can_undo": bool(self._undo), "can_redo": bool(self._redo),
                "assembly_features": self.features, "explode": self.explode, "drawing": self.drawing,
                "components": [{"name": c.name, "fixed": c.fixed is True, "link": c.link, "dof": self.status.get("dof", {}).get(c.name, 0),
                                "derived": c.derived, "subassembly": c.is_subassembly, "pose": x.tolist(),
                                "position": [round(v, 6) for v in x[3:]],
                                "rotation_deg": [round(v, 6) for v in Rotation.from_rotvec(x[:3]).as_euler("xyz", degrees=True)],
                                "envelope": c.envelope, "speedpak": c.speedpak,
                                **({} if marks is None else {"cloud": self._cloud_of(self._seed_of(c, dup), marks, pending)})}
                               for c in self.components for x in [self.shown_pose(c)]],
                "alternate_positions": {k: None for k in getattr(self, "alternate_positions", {})},
                "active_alternate_position": getattr(self, "active_alternate_position", None),
                "large_assembly_mode": getattr(self, "large_assembly_mode", False),
                "mates": [{**m, "error": m["name"] in self.status.get("failing", [])} for m in self.mates]
                + [{"id": m.get("id") if isinstance(m, dict) else None, "name": self.bad_mate_name(i, m),
                    "type": m.get("type") if isinstance(m, dict) and isinstance(m.get("type"), str) else None,
                    "error": True, "malformed": True} for i, m in getattr(self, "_bad_mates", [])],
                "state": self.status.get("state"), **geometry,
                "errors": {m: "mate not satisfied" for m in self.status.get("failing", [])},
                "features": [], "material": {"name": None, "density": 1000.0}, "units": "mm", "rollback": None,
                "configurations": list(self.configurations), "active_config": self.active_config,
                "suppressed_components": [c.name for _, c in self._parked],
                "display_states": list(self.display_states), "display_state": self.display_state,
                "hidden_components": list(self.display_states.get(self.display_state, {}).get("hidden", [])) if self.display_state else [], "named_views": getattr(self, "named_views", {}),
                "render": getattr(self, "render", {})}

    def _seed_of(self, c: Component, dup: set[str] | frozenset = frozenset()) -> Component:
        """A pattern or mirror instance's seed (its state is the seed's: the cloud form says so), else `c` (and when
        two components have the seed's name, `dup`: never guessed)."""
        seed = c.derived.get("seed") if isinstance(c.derived, dict) else None
        if isinstance(seed, str) and seed not in dup:
            for x in self.components:
                if x.name == seed and x is not c:
                    return x
        return c

    @staticmethod
    def _cloud_of(c: Component, marks: dict, pending: frozenset = frozenset()) -> dict:
        """A cloud assembly's component in the summary: its pin, whether it can be shown (placeholder: "no_access" /
        "not_here"), whether its document is deleted, and whether that document has moved on ("version": a named
        version newer than the pin; "edits": newer edits; None)."""
        r = c.ref if isinstance(c.ref, dict) else {}
        return {"document": r.get("document"), "seq": r.get("seq"), "version": r.get("version"),
                "placeholder": c.placeholder, "deleted": c.deleted, "update": marks.get(c.id),
                "pending_repin": c.id in pending}

    def topology(self) -> dict:
        faces, edges = [], []
        from openswx.core.geom import edge_info, face_info
        for c, shape in self.world_shapes():
            for i, f in enumerate(shape.faces()):
                faces.append({**face_info(i, f), "id": f"{c.name}/Face{i}"})
            for i, e in enumerate(shape.edges()):
                edges.append({**edge_info(i, e), "id": f"{c.name}/Edge{i}"})
        return {"faces": faces, "edges": edges}

    def split_id(self, sel: str) -> tuple[str, str]:
        """'Part1-1/Face3' -> ('Part1-1', 'Face3'), and a component's own name -> (name, ''). The component's name may
        have slashes itself (a part of a subassembly in an imported assembly: 'Row-1/Block-1'), what follows never."""
        if "/" not in sel or any(c.name == sel for c in self.components):
            return sel, ""
        name, item = sel.rsplit("/", 1)
        return name, item

    def edge_ref_for(self, sel: str) -> dict:
        """'Part1-1/Edge3' -> component-local edge reference (path mates)."""
        from openswx.core.geom import edge_ref
        cname, eid = self.split_id(sel)
        comp = self.component(cname)
        body = self._local_body(comp)
        try:
            edge = body.edges()[int(eid.replace("Edge", ""))]
        except (ValueError, IndexError):
            raise DocumentError(f"unknown edge {sel!r}") from None
        return {"component": cname, "edge": edge_ref(edge, body)}

    def face_ref_for(self, sel: str) -> dict:
        """'Part1-1/Face3' (world topology id) -> component-local face reference for a mate."""
        if "/" not in sel:
            raise DocumentError("assembly faces are addressed as Component/Face#, see get_topology")
        cname, fid = self.split_id(sel)
        comp = self.component(cname)
        std = plane_ref(fid)
        if std is not None:  # 'Part1-1/Front Plane': the component's own reference plane
            return {"component": cname, "plane": std}
        body = self._local_body(comp)
        try:
            face = body.faces()[int(fid.replace("Face", ""))]
        except (ValueError, IndexError):
            raise DocumentError(f"unknown face {sel!r}") from None
        return {"component": cname, "face": face_ref(face, body)}

    def _embedded_key(self):
        """Inputs of the original frame that can change without replacing the loaded file."""
        if self.features or self.cloud or any(
                c.link or c.file or c.ref or c.derived or c.is_subassembly or c.speedpak or
                (c._doc is not None and c._doc.revision != c._loaded_revision) for c in self.components):
            return None
        return (self.revision, getattr(self, "large_assembly_mode", False),
                tuple((c, id(c.part), c.name, c.envelope,
                       tuple(self.shown_pose(c)), tuple(self._explode_offset(c.name)))
                      for c in self.components))

    def cache_source(self, raw: bytes) -> None:
        """Cache assemblies of embedded imported bodies that depend only on file bytes."""
        if not self.components or cache.folder() is None:
            return
        state = self._embedded_key()
        if state is None:
            return
        if any(c.import_brep() is None for c in self.components):
            return
        # The mate solver can choose different positions on different platforms.
        import nanocct
        poses = [self.shown_pose(c).tolist() for c in self.components]
        self._file_display = (state, cache.bytes_key(raw, nanocct.__version__, self.revision, poses))

    def mesh_key(self):
        """Inputs of the display mesh, including edits made in another tab.

        Local part bodies are immutable and replaced on rebuild. Keep the actual
        shapes in the key so a recycled Python id cannot match an older frame.
        """
        if self._file_display:
            state, digest = self._file_display
            if state == self._embedded_key():
                return digest
            self._file_display = None
        parts = []
        for c in self.components:
            body = self._local_body(c, shown=True)
            parts.append((c.name, body.wrapped if body is not None else None, c.envelope, c.speedpak,
                          tuple(self.shown_pose(c)), tuple(self._explode_offset(c.name))))
        return self.revision, getattr(self, "large_assembly_mode", False), parts

    def _parallel_meshes(self, tol, ang):
        """Mesh independent embedded imports on several cores on a large file's first display."""
        if not self._file_display or self._file_display[0] != self._embedded_key():
            return {}
        import multiprocessing as mp
        import os
        from concurrent.futures import ProcessPoolExecutor
        from concurrent.futures.process import BrokenProcessPool

        workers = min(6, (os.cpu_count() or 1) // 2)
        if workers < 2 or mp.current_process().daemon or mp.current_process().name != "MainProcess":
            return {}
        # Equal B-reps can have different feature settings. Share only identical saved parts.
        groups = {}
        for c in self.components:
            brep = c.import_brep()
            if brep is None:
                continue
            copies = groups.setdefault(brep, [])
            if copies and c.part != copies[0].part:
                continue
            copies.append(c)
        # Starting a fresh geometry kernel is expensive for small assemblies.
        if len(groups) < _PARALLEL_MIN_PARTS or sum(map(len, groups)) < _PARALLEL_MIN_BYTES:
            return {}
        try:
            with ProcessPoolExecutor(max_workers=min(workers, len(groups)), mp_context=mp.get_context("spawn")) as pool:
                tasks = [(pool.submit(_import_mesh, groups[k][0].part, tol, ang), groups[k])
                         for k in sorted(groups, key=len, reverse=True)]
                return {c: job.result() for job, copies in tasks for c in copies}
        except (BrokenProcessPool, OSError):
            # A machine that cannot start workers can still display the document serially.
            return {}

    def mesh(self, *, arrays: bool = False) -> dict:
        lam = getattr(self, "large_assembly_mode", False)
        out = {"faces": [], "edges": [], "sketches": [], "planes": [], "revision": self.revision, "components": [],
               "large_assembly_mode": lam}
        tol, ang = (0.5, 0.6) if lam else (0.05, 0.2)
        prepared = self._parallel_meshes(tol, ang) if arrays else {}
        meshes = {}
        for c in self.components:
            if c in prepared:
                local = prepared[c]
            else:
                body = self._local_body(c, shown=True)
                if body is None:
                    continue
                if c.speedpak:
                    body = self.speedpak_body(c, shown=True)
                if body not in meshes:
                    meshes[body] = tessellate_arrays(body, tol, ang)
                local = meshes[body]
            # Place points before rounding, keeping topology and picking in the same order.
            rotation, translation = c.matrix(self.shown_pose(c))
            if not c.speedpak:
                translation = translation + self._explode_offset(c.name)

            def placed(points):
                return (points @ rotation.T + translation).round(5).ravel()

            for f in local["faces"]:
                vertices = placed(f["v"])
                face = dict(f, id=f"{c.name}/{f['id']}", component=c.name,
                            v=vertices if arrays else vertices.tolist(), t=f["t"] if arrays else f["t"].tolist())
                if c.envelope:
                    face["envelope"] = True
                out["faces"].append(face)
            if not lam:
                for e in local["edges"]:
                    out["edges"].append(dict(e, id=f"{c.name}/{e['id']}", p=placed(e["p"]).tolist()))
        return out

    def speedpak_body(self, c, shown: bool = False):
        body = self._local_body(c, shown)
        cache = self.__dict__.setdefault("_speedpak", {})
        if cache.get(c.name, (None,))[0] is not body:
            cache[c.name] = (body, defeature_shape(body, max_hole=None, max_fillet=None))
        return cache[c.name][1]


def _import_mesh(part, tol, ang):
    component = Component("Part", part, None, [0.0] * 6, False)
    doc = component.doc()
    if doc.body is None:
        return {"faces": [], "edges": []}
    return tessellate_arrays(doc.body, tol, ang)


def _mate_residual(m, ea, eb, xa, xb, extra=None, xextra=None) -> list[float]:
    ca, ka, pa, na, ra = ea
    cb, kb, pb, nb, rb = eb
    t, aligned = m["type"], m.get("aligned", False)
    if t == "lock":
        Ra, ta = ca.matrix(xa)
        Rb, tb = cb.matrix(xb)
        rel_r = Rotation.from_matrix(Ra.T @ Rb).as_rotvec()
        rel_t = Ra.T @ (tb - ta)
        want = np.array(m["rel"], float)
        return list((rel_r - want[:3]) * 100.0) + list(rel_t - want[3:])
    Pa, Na = ca.to_world(pa, xa), ca.dir_to_world(na, xa)
    Pb, Nb = cb.to_world(pb, xb), cb.dir_to_world(nb, xb)
    if t == "connection":  # magnetic mate: the connection points meet, their directions face each other
        return list(Pb - Pa) + list(np.cross(Na, Nb) * 10.0) + [float(np.dot(Na, Nb) + 1.0) * 10.0]
    if t == "gear":  # rotation of B about its axis = -(1/ratio) x rotation of A about its axis
        def spin(x, rv0, axis):
            rel = Rotation.from_rotvec(x[:3]) * Rotation.from_rotvec(rv0).inv()
            return float(np.dot(rel.as_rotvec(), axis))
        tha = spin(xa, np.array(m["init"][0]), Na)
        thb = spin(xb, np.array(m["init"][1]), Nb)
        return [(thb + tha / float(m["value"])) * 100.0]
    if t in MOTION_MATES or t == "hinge":
        return _mechanical_residual(m, ea, eb, xa, xb, extra, xextra)
    if t == "width":  # centre B's two faces between A's two faces
        (ca2, _, pa2, na2, _), (cb2, _, pb2, nb2, _) = extra
        Pa2 = ca2.to_world(pa2, xextra[0])
        Pb2 = cb2.to_world(pb2, xextra[1])
        mid_a, mid_b = (Pa + Pa2) / 2, (Pb + Pb2) / 2
        return list(np.cross(Na, Nb)) + [float(np.dot(mid_b - mid_a, Na))]
    if t in ("cam", "path"):
        from build123d import Vector
        from openswx.core.geom import closest_point, face_normal
        if kb != "axis":
            raise DocumentError(f"{t} mates need the follower's cylindrical face as entity2")
        Ra, ta = ca.matrix(xa)
        q = Ra.T @ (Pb - ta)  # follower axis point in A's local frame
        cp, d = closest_point(ra, Vector(*q))
        if t == "path":  # follower point rides on the path edge
            return list(q - np.array([cp.X, cp.Y, cp.Z]))
        n = face_normal(ra, cp)  # cam: roller tangent to the cam face, axis parallel to it
        nloc = np.array([n.X, n.Y, n.Z])
        side = 1.0 if np.dot(q - np.array([cp.X, cp.Y, cp.Z]), nloc) >= 0 else -1.0
        return [side * d - rb, float(np.dot(Ra.T @ Nb, nloc))]
    if t == "symmetric":  # B is the mirror image of A in the symmetry plane (extra[0])
        cs, ks, ps, ns, _ = extra[0]
        Ps, Ns = cs.to_world(ps, xextra[0]), cs.dir_to_world(ns, xextra[0])
        Ns = Ns / np.linalg.norm(Ns)
        if ka == "plane" and kb == "plane":
            refl_n = Na - 2 * np.dot(Na, Ns) * Ns
            refl_p = Pa - 2 * np.dot(Pa - Ps, Ns) * Ns
            return list(Nb - refl_n) + [float(np.dot(refl_p - Pb, Nb))]
        if ka == "axis" and kb == "axis":
            refl_d = Na - 2 * np.dot(Na, Ns) * Ns
            refl_p = Pa - 2 * np.dot(Pa - Ps, Ns) * Ns
            w = Pb - refl_p
            return list(np.cross(refl_d, Nb)) + list(w - refl_d * np.dot(w, refl_d))
        raise DocumentError("symmetric mates need two planar or two cylindrical faces")
    if t == "slot":  # pin (cylinder B) centred between the slot's parallel side faces A and extra[0], free along it
        if kb != "axis" or ka != "plane":
            raise DocumentError("slot mates need a slot side face (entity1), the pin's cylindrical face (entity2) and "
                                "the other slot side face (entity3)")
        c2, _, p2, _, _ = extra[0]
        P2 = c2.to_world(p2, xextra[0])
        mid = (Pa + P2) / 2
        return [float(np.dot(Nb, Na)), float(np.dot(Pb - mid, Na))]
    if t == "limit_distance":  # gap between planar faces kept within [value, value2]
        gap = float(np.dot(Pb - Pa, Na))
        lo, hi = float(m["value"]), float(m["value2"])
        return list(np.cross(Na, Nb)) + [min(0.0, gap - lo) + max(0.0, gap - hi)]
    if t == "limit_angle":
        ang = math.degrees(math.acos(max(-1.0, min(1.0, float(np.dot(Na, Nb))))))
        lo, hi = float(m["value"]), float(m["value2"])
        return [(min(0.0, ang - lo) + max(0.0, ang - hi)) * math.pi / 180]
    if ka in ("line", "vertex") or kb in ("line", "vertex"):
        return _edge_point_residual(t, m, (ka, Pa, Na, ra), (kb, Pb, Nb, rb))
    if t == "tangent":  # planar face tangent to a cylindrical face
        if {ka, kb} != {"plane", "axis"}:
            raise DocumentError("tangent mates need one planar and one cylindrical face")
        (Pp, Np), (Pc, Dc, r) = ((Pa, Na), (Pb, Nb, rb)) if ka == "plane" else ((Pb, Nb), (Pa, Na, ra))
        return [float(np.dot(Dc, Np)), float(np.dot(Pc - Pp, Np)) - r]
    if t == "concentric":
        if ka != "axis" or kb != "axis":
            raise DocumentError("concentric mates need cylindrical faces")
        r = list(np.cross(Na, Nb))
        w = Pb - Pa
        r += list(w - Na * np.dot(w, Na))
        return r
    if ka == "axis" or kb == "axis":
        raise DocumentError(f"{t} mates need planar faces")
    if t == "parallel":
        return list(np.cross(Na, Nb))
    if t == "perpendicular":
        return [float(np.dot(Na, Nb))]
    if t == "angle":
        return [float(np.dot(Na, Nb)) - math.cos(math.radians(m["value"]))]
    target = Na if aligned else -Na  # coincident/distance: faces face each other unless aligned
    r = list(Nb - target)
    gap = float(np.dot(Pb - Pa, Na))
    want = 0.0 if t == "coincident" else float(m["value"]) * (-1.0 if aligned and False else 1.0)
    return r + [gap - want]


def _edge_point_residual(t: str, m: dict, a, b) -> list[float]:
    """Mates on straight edges ("line": point + direction) and vertices with planes, cylinder axes ("axis"),
    edges and vertices. coincident: the entities meet (a vertex on the plane / line, a line in the plane /
    along the line); distance: the gap is the value (signed along a plane's normal); parallel / perpendicular:
    of the directions."""
    order = {"plane": 0, "axis": 1, "line": 1, "vertex": 2}
    if a[0] not in order or b[0] not in order:
        raise DocumentError(f"{t} mates are not defined between a {a[0]} and a {b[0]}")
    (ka, Pa, Na, _), (kb, Pb, Nb, _) = sorted([a, b], key=lambda e: order[e[0]])
    ka = "line" if ka == "axis" else ka
    kb = "line" if kb == "axis" else kb
    want = float(m.get("value") or 0.0) if t == "distance" else 0.0
    w = Pb - Pa

    def off_line(v, d):  # the part of v across the line direction d
        d = d / np.linalg.norm(d)
        return v - d * np.dot(v, d)
    if t in ("coincident", "distance"):
        if ka == "plane" and kb == "vertex":
            return [float(np.dot(w, Na)) - want]
        if ka == "plane" and kb == "line":
            return [float(np.dot(Nb, Na)), float(np.dot(w, Na)) - want]
        if ka == "line" and kb == "line":
            o = off_line(w, Na)
            return list(np.cross(Na, Nb)) + (list(o) if t == "coincident" else [float(np.linalg.norm(o)) - want])
        if ka == "line" and kb == "vertex":
            o = off_line(w, Na)
            return list(o) if t == "coincident" else [float(np.linalg.norm(o)) - want]
        if ka == "vertex" and kb == "vertex":
            return list(w) if t == "coincident" else [float(np.linalg.norm(w)) - want]
    if t == "parallel" and "vertex" not in (ka, kb):
        return [float(np.dot(Na, Nb))] if ka == "plane" and kb == "line" else list(np.cross(Na, Nb))
    if t == "perpendicular" and "vertex" not in (ka, kb):
        return list(np.cross(Na, Nb)) if ka == "plane" and kb == "line" else [float(np.dot(Na, Nb))]
    raise DocumentError(f"{t} mates are not defined between a {ka} and a {kb}")


def _spin(x, x0, axis, m=None, key="") -> float:
    """A component's rotation (radians) about `axis` since pose x0; with a mate, unwrapped past half turns
    (the nearest to the mate's last value), so turning on keeps counting."""
    rel = Rotation.from_rotvec(np.asarray(x[:3], float)) * Rotation.from_rotvec(np.asarray(x0[:3], float)).inv()
    raw = float(np.dot(rel.as_rotvec(), axis))
    if m is None:
        return raw
    last = m.get("unwrap", {}).get(key, 0.0)  # committed by solve() from its final solution only
    th = raw + 2 * math.pi * round((last - raw) / (2 * math.pi))
    m.setdefault("_pending", {})[key] = th
    return th


def _mechanical_residual(m, ea, eb, xa, xb, extra, xextra) -> list[float]:
    """Mechanical mates. rack_pinion: A's linear edge (the rack) travels, relative to B, by B's turn x the
    pitch radius (value / 2). screw: concentric, and B advances along the axis by its turn relative to A x
    pitch / 2 pi. hinge: concentric + coincident. universal_joint: B's shaft turns with A's through a Cardan
    joint, tan(thB) cos(beta) = tan(thA), beta the angle between the shafts."""
    ca, ka, pa, na, ra = ea
    cb, kb, pb, nb, rb = eb
    t = m["type"]
    Pa, Na = ca.to_world(pa, xa), ca.dir_to_world(na, xa)
    Pb, Nb = cb.to_world(pb, xb), cb.dir_to_world(nb, xb)
    if t == "hinge":
        if ka != "axis" or kb != "axis":
            raise DocumentError("hinge mates need two cylindrical faces (entity1, entity2) and two planar faces")
        w = Pb - Pa
        conc = list(np.cross(Na, Nb)) + list(w - Na * np.dot(w, Na))
        (c3, _, p3, n3, _), (c4, _, p4, n4, _) = extra
        P3, N3 = c3.to_world(p3, xextra[0]), c3.dir_to_world(n3, xextra[0])
        P4, _N4 = c4.to_world(p4, xextra[1]), c4.dir_to_world(n4, xextra[1])
        return conc + [float(np.dot(P4 - P3, N3))]  # the faces touch (they are square to the hinge axis)
    xa0, xb0 = (np.array(v, float) for v in m["init6"])
    if t == "linear_coupler":  # B travels along its direction `ratio` times A's travel along its own
        def direction(c, k, n, r, x):
            if k == "edge":
                tl = r.tangent_at(0)
                n = np.array([tl.X, tl.Y, tl.Z])
            elif k != "plane":
                raise DocumentError("linear coupler mates need planar faces or linear edges for the directions")
            w = c.dir_to_world(n, x)
            return w / np.linalg.norm(w)
        Da, Db = direction(ca, ka, na, ra, xa), direction(cb, kb, nb, rb, xb)
        travel_a = float(np.dot(np.asarray(xa[3:]) - xa0[3:], Da))
        travel_b = float(np.dot(np.asarray(xb[3:]) - xb0[3:], Db))
        return [travel_b - float(m["value"] if m.get("value") is not None else 1.0) * travel_a]
    if t == "rack_pinion":
        if ka != "edge" or kb != "axis":
            raise DocumentError("rack-and-pinion mates need the rack's linear edge (entity1, 'Comp/EdgeN') and the "
                                "pinion's cylindrical face (entity2)")
        d_loc = ra.tangent_at(0)
        D = ca.dir_to_world(np.array([d_loc.X, d_loc.Y, d_loc.Z]), xa)
        travel = float(np.dot((np.asarray(xa[3:]) - np.asarray(xb[3:])) - (xa0[3:] - xb0[3:]), D))
        turn = _spin(xb, xb0, Nb / np.linalg.norm(Nb), m, "b") - _spin(xa, xa0, Nb / np.linalg.norm(Nb), m, "a")
        return [travel - turn * float(m["value"]) / 2.0]
    if ka != "axis" or kb != "axis":
        raise DocumentError(f"{t.replace('_', ' ')} mates need two cylindrical faces")
    axis = Na / np.linalg.norm(Na)
    if t == "screw":
        w = Pb - Pa
        conc = list(np.cross(Na, Nb)) + list(w - Na * np.dot(w, Na))
        advance = float(np.dot((np.asarray(xb[3:]) - np.asarray(xa[3:])) - (xb0[3:] - xa0[3:]), axis))
        turn = _spin(xb, xb0, axis, m, "b") - _spin(xa, xa0, axis, m, "a")
        return conc + [advance - turn / (2 * math.pi) * float(m["value"])]
    # universal joint
    nb_ = Nb / np.linalg.norm(Nb)
    beta = math.acos(max(-1.0, min(1.0, abs(float(np.dot(axis, nb_))))))
    tha, thb = _spin(xa, xa0, axis, m, "a"), _spin(xb, xb0, nb_, m, "b")
    want = math.atan2(math.sin(tha), math.cos(tha) * math.cos(beta))  # tan(thB) cos(beta) = tan(thA)
    want += 2 * math.pi * round((tha - want) / (2 * math.pi))  # the branch that stays with the input shaft
    return [(thb - want) * 100.0]


def _cut_tool(f: dict, asm=None):
    """The solid an assembly cut removes, in world coordinates."""
    from build123d import Face, Plane, Solid, Wire
    reach = 10000.0  # 'through': far past any assembly
    if f["kind"] == "hole":
        d = np.asarray(f["direction"], float)
        if np.linalg.norm(d) < 1e-12 or float(f["diameter"]) <= 0:
            raise DocumentError("a hole needs a direction and a positive diameter")
        d = d / np.linalg.norm(d)
        length = float(f["depth"]) if f.get("depth") else reach
        return Solid.make_cylinder(float(f["diameter"]) / 2, length, Plane(origin=tuple(f["position"]), z_dir=tuple(d)))
    if f["kind"] == "extrude":
        pts = [Vector(*q) for q in f["profile"]]
        if len(pts) < 3:
            raise DocumentError("an assembly cut profile needs at least 3 points")
        face = Face(Wire.make_polygon(pts, close=True))
        n = face.normal_at(face.center()) * (-1.0 if f.get("reverse") else 1.0)
        length = float(f["depth"]) if f.get("depth") else reach
        return Solid.extrude(face, n * length)
    raise DocumentError(f"unknown assembly cut {f['kind']!r}")
