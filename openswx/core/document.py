"""Part document: ordered feature tree with parametric rebuild, rollback, suppression and undo."""
from __future__ import annotations

import copy
import dataclasses
import hashlib
import json
import re
import time
from pathlib import Path

from openswx.core.equations import FEATURE_DIMS, EquationError, Evaluator, feature_param_path, get_path, is_expr, parse_target, set_path
from openswx.core import naming
from openswx.core.features import BUILDERS, NAME_PREFIX, Ctx, FeatureError, mass_properties
from openswx.core.geom import edge_info, face_info, tessellate
from openswx.collab.ids import new_id
from openswx.core.sketch import Sketch, SketchError, dim_name

from openswx.system import snapshots  # noqa: E402

FORMAT = "openswx-part"
VERSION = 2  # (the shipped part format; migrate.CURRENT[FORMAT] is the one in use: see migrate.py before changing it)


def part_version() -> int:
    """The part format this openswx reads and writes (migrate.CURRENT: VERSION, unless a test set another)."""
    from openswx.exchange import migrate
    return migrate.CURRENT[FORMAT]
_KNOWN_KEYS = {"format", "version", "name", "units", "material", "appearance", "properties", "drawing", "study", "features",
               "rollback", "counters", "next_id", "variables", "configurations", "active_config", "folders",
               "design_table", "named_views", "pmi", "render", "tolerances", "journal", "requirements", "blocks", "display_states", "display_state",
               "history_report", "photos"}
# container types load_dict reads; a file that gives any of them another type is refused before it is used
_PART_TYPES = {"name": str, "units": str, "material": dict, "appearance": dict, "properties": dict,
               "drawing": dict, "study": dict, "features": list, "counters": dict, "variables": dict,
               "configurations": dict, "folders": list, "named_views": dict, "pmi": list, "render": dict,
               "tolerances": dict, "requirements": list, "blocks": dict, "display_states": dict,
               "history_report": dict, "photos": list}
_TYPE_WORDS = {str: "a string", bool: "true or false", list: "a list", dict: "an object"}
_FEATURE_TYPES = {"name": str, "type": str, "params": dict}

DEFAULT_TREE = ["History", "Sensors", "Annotations", "Material", "Front Plane", "Top Plane", "Right Plane", "Origin"]
CONSUMES_SKETCH = {"extrude", "cut_extrude", "revolve", "cut_revolve", "sweep", "cut_sweep", "loft", "cut_loft",
                   "base_flange", "structural_member", "sketched_bend", "revolved_surface", "swept_surface",
                   "lofted_surface", "planar_surface", "filled_surface", "wrap", "jog", "miter_flange"}


# what a part without the key has (load_dict of a file that leaves it out; collab/patch.py on an unset)
_DEFAULTS = {"units": "mm", "material": {"name": None, "density": 1000.0},
             "appearance": {"part": None, "features": {}, "faces": []}, "properties": {}, "drawing": {},
             "study": {"fixtures": [], "loads": [], "element_size": None}, "features": [], "rollback": None,
             "counters": {}, "variables": {}, "configurations": {"Default": {"suppressed": {}, "values": {}}},
             "active_config": "Default", "folders": [], "design_table": None, "named_views": {}, "pmi": [],
             "render": {}, "tolerances": {}, "requirements": [], "blocks": {}, "display_states": {},
             "display_state": None, "journal": None, "history_report": None, "photos": []}


def default_value(key: str):
    """A fresh copy of the value a part without top-level `key` has (None for keys without one)."""
    return copy.deepcopy(_DEFAULTS.get(key))


def _coerce(features: list, configurations: dict) -> None:
    """The forms load_dict stores, in place: suppressed as true or false (files may hold 0 / 1)."""
    for f in features:
        f["suppressed"] = bool(f.get("suppressed", False))
    for cfg in configurations.values():
        cfg["suppressed"] = {k: bool(v) for k, v in (cfg.get("suppressed") or {}).items()}


def consumed_sketches(f: dict) -> list[str]:
    """Sketches absorbed by a feature (shown nested under it in the FeatureManager tree). Besides the sketches
    its geometry is built from, a feature can name sketches it absorbs in `absorbs` (a feature imported from a
    SOLIDWORKS part's stored body keeps the sketch SOLIDWORKS made it from that way)."""
    p = f["params"]
    extra = [s for s in p.get("absorbs") or [] if s]
    if f["type"] not in CONSUMES_SKETCH:
        return extra
    profile = p.get("profile_sketch") if f["type"] == "structural_member" else p.get("profile")  # (there: the kind)
    own = [s for s in [p.get("sketch"), p.get("path"), profile, p.get("boundary"), *p.get("profiles", [])] if s]
    return own + [s for s in extra if s not in own]


# params that name another feature (a sketch, a plane, an axis...): what renaming a feature rewrites, and what a
# change to a feature relies on (collab/doc.py's reads). `profile` names a sketch except where it is a kind
# (structural_member: profile_sketch is the sketch; profile_fillet and others: a shape name), see _profile_sketch.
REF_KEYS = ("sketch", "path", "plane", "reference", "neutral", "axis", "direction", "csys", "origin", "profile_sketch",
            "boundary")
REF_LISTS = ("profiles", "absorbs", "features")


def _profile_is_ref(f: dict) -> bool:
    return f.get("type") in CONSUMES_SKETCH and f.get("type") != "structural_member"


def feature_refs(f: dict) -> list[str]:
    """The names of the features a feature's params refer to (an axis `Sketch1/Line3` names Sketch1)."""
    p = f.get("params")
    if not isinstance(p, dict):
        return []
    out = [p.get(k) for k in REF_KEYS]
    if _profile_is_ref(f):
        out.append(p.get("profile"))
    for k in REF_LISTS:
        if isinstance(p.get(k), list):
            out += p[k]
    if isinstance(p.get("axis"), str) and "/" in p["axis"]:
        out.append(p["axis"].split("/", 1)[0])
    return [n for n in dict.fromkeys(x for x in out if isinstance(x, str) and x)]


def rename_refs(features: list, folders: list, old: str, new: str) -> None:
    """References to feature `old` renamed to `new`, in place: in `features`' params and in `folders`' member
    lists (the feature itself is renamed by the caller). Plain data: also used on documents as they travel."""
    for fd in folders or []:
        if isinstance(fd, dict) and isinstance(fd.get("features"), list):
            fd["features"] = [new if n == old else n for n in fd["features"]]
    for f in features:
        p = f.get("params") if isinstance(f, dict) else None
        if not isinstance(p, dict):
            continue
        for key in REF_KEYS:
            if p.get(key) == old:
                p[key] = new
        if _profile_is_ref(f) and p.get("profile") == old:
            p["profile"] = new
        for key in REF_LISTS:
            if isinstance(p.get(key), list):
                p[key] = [new if x == old else x for x in p[key]]
        if isinstance(p.get("axis"), str) and p["axis"].startswith(old + "/"):
            p["axis"] = new + p["axis"][len(old):]


def rename_dimension_refs(values, sketch: str, old: str, new: str):
    """`<old>@<sketch>` (a dimension's name in expressions) renamed to `<new>@<sketch>` in every string and map
    key of `values`, in place (keys starting "~" are derived data and left alone); returns the value (a string
    comes back renamed)."""
    pat = re.compile(rf"(?<![\w.]){re.escape(f'{old}@{sketch}')}(?!\w)")
    return _sub_all(values, pat, f"{new}@{sketch}")


def _sub_all(obj, pat, new: str):
    if isinstance(obj, str):
        return pat.sub(new, obj)
    if isinstance(obj, dict):
        for k in list(obj):
            if isinstance(k, str) and k.startswith("~"):
                continue
            v = _sub_all(obj[k], pat, new)
            nk = pat.sub(new, k) if isinstance(k, str) else k
            if nk != k:
                del obj[k]
            obj[nk] = v
        return obj
    if isinstance(obj, list):
        for i, v in enumerate(obj):
            obj[i] = _sub_all(v, pat, new)
    return obj


class DocumentError(ValueError):
    pass



def _ctx_copy(ctx: Ctx) -> Ctx:
    """A copy of a rebuild context that later features can add to without touching the original (shapes are
    immutable and shared; the dictionaries and lists holding them are copied)."""
    out = copy.copy(ctx)
    for fld in dataclasses.fields(ctx):
        v = getattr(ctx, fld.name)
        if isinstance(v, dict):
            setattr(out, fld.name, {k: (list(x) if isinstance(x, list) else dict(x) if isinstance(x, dict) else x)
                                    for k, x in v.items()})
        elif isinstance(v, list):
            setattr(out, fld.name, list(v))
    return out

def _keep_solved(f: dict, solved: dict, ev) -> None:
    """A sketch feature keeps the solver's answer under params.sketch["~solved"] (points, radii, dimension
    values, status), never over its input; each dimension's value is published as `<label>@<feature>`."""
    orig = f["params"].setdefault("sketch", {})
    out = solved.get("~solved")
    if out is not None:
        orig["~solved"] = out
    values = (out or {}).get("values", {})
    for d in solved.get("dimensions", []):
        ev.values[f"{dim_name(d)}@{f['name']}"] = values.get(d["id"], d["value"])


def _input_only(ftype: str, params: dict) -> dict:
    """A feature's parameters without a sketch's last answer ("~solved"): what a rebuild depends on. (The
    builder still gets the answer: when its key matches the input it is taken instead of solving again.)"""
    if ftype != "sketch" or not isinstance(params.get("sketch"), dict) or "~solved" not in params["sketch"]:
        return params
    return {**params, "sketch": {k: v for k, v in params["sketch"].items() if k != "~solved"}}


# parameters naming a sketch line ("Sketch1/<label or id>") as an axis or direction
_LINE_KEYS = ("axis", "direction", "angle_axis", "reference", "x_axis", "y_axis")


def _sketch_input(data):
    """A sketch given whole (a new sketch feature, an edit replacing it, an importer's dictionary) in the stored
    form: point maps with labels, labels on everything. A dictionary that is not a sketch is left for the
    rebuild to refuse."""
    if not isinstance(data, dict):
        return data
    try:
        return Sketch(data).to_dict()
    except (SketchError, KeyError, TypeError, ValueError, IndexError, AttributeError):
        return data


class PartDocument:
    def __init__(self, name: str = "Part1"):
        self.name = name
        self.path: str | None = None
        self.units = "mm"
        self.material = {"name": None, "density": 1000.0}
        self.appearance: dict = {"part": None, "features": {}, "faces": []}  # colours "#rrggbb"
        self.properties: dict[str, str] = {}  # custom properties (File > Properties)
        self.drawing: dict = {}  # drawing sheet state: offsets, notes, datums, gdt, model_items, sheet...
        self.study: dict = {"fixtures": [], "loads": [], "element_size": None}  # Simulation (static study)
        self.features: list[dict] = []
        self.rollback: int | None = None  # number of active features; None = all
        self.counters: dict[str, int] = {}
        self.next_id = 1
        self.state: dict[str, dict] = {}
        self.variables: dict[str, str] = {}  # global variables: name -> expression
        self.configurations: dict[str, dict] = {"Default": {"suppressed": {}, "values": {}}}
        self.active_config = "Default"
        self.flattened = False  # sheet metal Flatten
        # a part opened from another CAD file: why features are not editable (imported, left out) and where a
        # partial open stopped ({"source", "partial": {feature, class, reason, rest} | None, "neutral", "notes"})
        self.history_report: dict | None = None
        self.photos: list[dict] = []  # reference photos on planes (commands/photos.py)
        self.folders: list[dict] = []  # FeatureManager folders: {"name", "features": [names]}
        self.design_table: dict | None = None  # {"columns": [...], "rows": [{"name", "values": [...]}]}
        self.dim_values: dict[str, float] = {}
        self.ctx = Ctx()
        self.revision = 0
        self.dirty = False
        self._undo: list = []  # (snapshots.Snapshot: long strings shared between steps)
        self._redo: list = []
        self.journal: list | None = []  # (a new document: everything done to it gets recorded)
        self.rebuild()

    def to_dict(self) -> dict:
        return {
            "format": FORMAT, "version": part_version(), "name": self.name, "units": self.units,
            "material": self.material, "appearance": self.appearance, "properties": self.properties, "drawing": self.drawing,
            "study": self.study, "features": self.features, "rollback": self.rollback,
            "counters": self.counters, "next_id": self.next_id,
            "variables": self.variables, "configurations": self.configurations, "active_config": self.active_config,
            "folders": self.folders, "design_table": self.design_table, "named_views": getattr(self, "named_views", {}),
            "pmi": getattr(self, "pmi", []), "render": getattr(self, "render", {}),
            "tolerances": getattr(self, "tolerances", {}),  # {"D1@Sketch1": {"type": ...}} (tolerance.py)
            "requirements": getattr(self, "requirements", []),
            "blocks": getattr(self, "blocks", {}),  # sketch blocks (commands_blocks.py)
            "display_states": getattr(self, "display_states", {}), "display_state": getattr(self, "display_state", None),
            **({"history_report": self.history_report} if getattr(self, "history_report", None) else {}),
            **({"photos": self.photos} if getattr(self, "photos", None) else {}),
            # the commands that built the document, when all of them are known (export_script replays them)
            **({"journal": self.journal} if getattr(self, "journal", None) is not None else {}),
            **getattr(self, "_extra", {}),  # (keys of the file this version does not use: written back)
        }

    @staticmethod
    def _validate(d: dict) -> None:
        """Refuse the container types load_dict relies on, so a damaged file fails here and not halfway through."""
        for key, typ in _PART_TYPES.items():
            if key in d and not isinstance(d[key], typ):
                raise DocumentError(f"{key} must be {_TYPE_WORDS[typ]}, not {type(d[key]).__name__}")
        features = d.get("features") or []
        rollback = d.get("rollback")
        if rollback is not None:
            if isinstance(rollback, bool) or not isinstance(rollback, int):
                raise DocumentError(f"rollback must be an integer or null, not {type(rollback).__name__}")
            if not 0 <= rollback <= len(features):
                raise DocumentError(f"rollback {rollback} is outside the feature tree (0 to {len(features)})")
        if "next_id" in d and (isinstance(d["next_id"], bool) or not isinstance(d["next_id"], int)):
            raise DocumentError(f"next_id must be an integer, not {type(d['next_id']).__name__}")
        for key, typ in (("active_config", str), ("design_table", dict), ("display_state", str), ("journal", list)):
            if key in d and d[key] is not None and not isinstance(d[key], typ):
                raise DocumentError(f"{key} must be {_TYPE_WORDS[typ]} or null, not {type(d[key]).__name__}")
        for i, f in enumerate(features):
            if not isinstance(f, dict):
                raise DocumentError(f"feature {i} must be an object, not {type(f).__name__}")
            for key, typ in _FEATURE_TYPES.items():
                if not isinstance(f.get(key), typ):
                    raise DocumentError(f"feature {i} ({f.get('name') or 'unnamed'}): "
                                        f"{key} must be {_TYPE_WORDS[typ]}, not {type(f.get(key)).__name__}")
            suppressed = f.get("suppressed")  # (0 / 1 as well: files written while it could be stored as a number)
            if not (isinstance(suppressed, bool) or (isinstance(suppressed, int) and suppressed in (0, 1))):
                raise DocumentError(f"feature {i} ({f.get('name') or 'unnamed'}): "
                                    f"suppressed must be true or false, not {type(suppressed).__name__}")
            if f.get("id") is not None and not isinstance(f["id"], str):
                raise DocumentError(f"feature {i} ({f['name']}): id must be a string, not {type(f['id']).__name__}")
        for name, cfg in (d.get("configurations") or {}).items():
            if not isinstance(cfg, dict):
                raise DocumentError(f"configuration {name!r} must be an object, not {type(cfg).__name__}")
            for key in ("suppressed", "values"):
                if key in cfg and not isinstance(cfg[key], dict):
                    raise DocumentError(f"configuration {name!r}: {key} must be an object, "
                                        f"not {type(cfg[key]).__name__}")
        for name, n in (d.get("counters") or {}).items():
            if not isinstance(n, int):
                raise DocumentError(f"counter {name!r} must be an integer, not {type(n).__name__}")

    def load_dict(self, d: dict) -> None:
        """`d` (a file's dictionary) shown in this document. A newer version than this program reads is refused,
        unless the document was opened view-only for it (`newer_format`, set by open_part and the cloud part): then
        it is read as it is and keeps its version, written back by to_dict."""
        from openswx.exchange import migrate
        newer = getattr(self, "newer_format", None)
        try:  # (a copy: never share feature lists between documents)
            d = migrate.migrate(copy.deepcopy(d), FORMAT, newer_ok=bool(newer))
        except migrate.FormatError as exc:
            raise DocumentError(str(exc)) from exc
        self._validate(d)
        self._extra = migrate.extras(d, _KNOWN_KEYS)
        if newer and migrate.newer(d, FORMAT):
            self._extra["version"] = d["version"]
        self.name = d.get("name", self.name)
        self.material = d.get("material", self.material)
        for key in ("units", "appearance", "properties", "drawing", "study", "features", "rollback", "counters",
                    "variables", "configurations", "active_config", "folders", "design_table", "named_views", "pmi",
                    "render", "tolerances", "requirements", "blocks", "display_states", "history_report", "photos"):
            setattr(self, key, d[key] if key in d else default_value(key))
        _coerce(self.features, self.configurations)
        self.next_id = d.get("next_id", len(self.features) + 1)
        self.display_state = d.get("display_state") if d.get("display_state") in self.display_states else None
        self.journal = d.get("journal")  # (None: the file does not say how it was built)
        self.rebuild()

    def save(self, path: str | None = None) -> str:
        path = path or self.path
        if not path:
            raise DocumentError("no file path given")
        from openswx.system import safefile
        p = safefile.with_ext(path, ".oswprt")
        safefile.write_text(p, json.dumps(self.to_dict(), indent=1))
        self.path, self.name, self.dirty = str(p), p.stem, False
        return str(p)

    def save_copy(self, path: str) -> str:
        """Write the part to `path` (.oswprt) as a copy: the open document keeps its name, file and state."""
        from openswx.system import safefile
        p = safefile.with_ext(path, ".oswprt")
        safefile.write_text(p, json.dumps(self.to_dict(), indent=1))
        return str(p)

    @classmethod
    def open(cls, path: str, newer_ok: bool = False) -> "PartDocument":
        """The part in file `path`. newer_ok: a file of a newer format opens as it is (`newer_format` says its
        version), for open_part to show it view-only, and `newer_source` keeps the file's bytes as they were read
        (what Save a copy writes, even if the file changes on disk meanwhile); otherwise it is refused."""
        from openswx.exchange import migrate
        raw = Path(path).read_bytes()
        data = json.loads(raw.decode("utf-8"))
        doc = cls(Path(path).stem)
        if newer_ok:
            doc.newer_format = migrate.newer(data, FORMAT)
            if doc.newer_format:
                doc.newer_source = raw
        doc.load_dict(data)
        doc.path = str(path)
        doc.dirty = False
        return doc

    def _checkpoint(self) -> None:
        self._undo.append(snapshots.pack(self.to_dict()))
        self._undo = self._undo[-100:]
        self._redo.clear()

    def undo(self) -> None:
        if not self._undo:
            raise DocumentError("nothing to undo")
        self._redo.append(snapshots.pack(self.to_dict()))
        self.load_dict(snapshots.unpack(self._undo.pop()))
        self.dirty = True

    def redo(self) -> None:
        if not self._redo:
            raise DocumentError("nothing to redo")
        self._undo.append(snapshots.pack(self.to_dict()))
        self.load_dict(snapshots.unpack(self._redo.pop()))
        self.dirty = True

    def find(self, name: str) -> dict:
        for f in self.features:
            if f["name"] == name or f["id"] == name:
                return f
        raise DocumentError(f"no feature named {name!r}")

    def index(self, name: str) -> int:
        return self.features.index(self.find(name))

    # Who hands out feature ids and names when it is not this document: a cloud document's (live collaboration)
    # come from the server, through an object with take_id(doc) and take_name(doc, prefix).
    allocator = None

    def _new_id(self) -> str:
        if self.allocator is not None:
            return self.allocator.take_id(self)
        return new_id()  # <user id>.<client id>.<n> (next_id is no longer used: kept in old files)

    def _new_name(self, ftype: str) -> str:
        prefix = NAME_PREFIX[ftype]
        if self.allocator is not None:
            return self.allocator.take_name(self, prefix)
        n = self.counters.get(prefix, 0) + 1
        names = {f["name"] for f in self.features}
        while f"{prefix}{n}" in names:
            n += 1
        self.counters[prefix] = n
        return f"{prefix}{n}"

    def _sketch_ref(self, sketch: str, name):
        """The id of the sketch item `name` (a label or an id) in the sketch feature `sketch`, read from its
        parameters (it need not be built: rolled back, suppressed); `name` itself when it names nothing there."""
        f = next((x for x in self.features if x["name"] == sketch and x["type"] == "sketch"), None)
        data = f["params"].get("sketch") if f else None
        if not isinstance(name, str) or not isinstance(data, dict):
            return name
        if name in (data.get("points") or {}) or name in (data.get("entities") or {}):
            return name
        for pid, v in (data.get("points") or {}).items():
            if isinstance(v, dict) and v.get("label") == name:
                return pid
        for eid, e in (data.get("entities") or {}).items():
            if isinstance(e, dict) and e.get("label") == name:
                return eid
        return name

    def _stored_refs(self, ftype: str, params: dict) -> dict:
        """Sketch lines named as axes, directions or segments are stored by id: a label given
        ("Sketch1/Line3") becomes the line's id, so relabelling a line (after an offline clash) never moves an
        axis. Every path that stores parameters (add_feature, edit_feature) goes through here."""
        def line(spec, own_sketch=None):
            if not isinstance(spec, str):
                return spec
            head, sep, item = spec.partition("/")
            if sep:
                return f"{head}/{self._sketch_ref(head, item)}" if any(
                    f["name"] == head and f["type"] == "sketch" for f in self.features) else spec
            if own_sketch:  # (revolve: a bare name is a line of the profile sketch)
                return self._sketch_ref(own_sketch, spec)
            return spec
        for key in _LINE_KEYS:
            if key in params:
                own = params.get("sketch") if key == "axis" and ftype in ("revolve", "cut_revolve") else None
                params[key] = line(params[key], own if isinstance(own, str) else None)
        d2 = params.get("direction2")
        if isinstance(d2, dict) and "direction" in d2:
            params["direction2"] = {**d2, "direction": line(d2["direction"])}
        if ftype == "structural_member" and isinstance(params.get("segments"), list) and isinstance(params.get("sketch"), str):
            params["segments"] = [self._sketch_ref(params["sketch"], x) for x in params["segments"]]
        return params

    def add_feature(self, ftype: str, params: dict, name: str | None = None, rebuild: bool = True) -> dict:
        if ftype not in BUILDERS:
            raise DocumentError(f"unknown feature type {ftype!r}")
        self._checkpoint()
        params = self._stored_refs(ftype, copy.deepcopy(params))
        if ftype == "sketch" and "sketch" in params:
            params["sketch"] = _sketch_input(params["sketch"])
        feat = {"id": self._new_id(), "name": name or self._new_name(ftype), "type": ftype,
                "params": params, "suppressed": False}
        at = len(self.features) if self.rollback is None else self.rollback
        self.features.insert(at, feat)
        if self.rollback is not None:
            self.rollback += 1
        if rebuild:
            self.rebuild()
            err = self.state.get(feat["name"], {}).get("error")
            if err:
                # keep SOLIDWORKS semantics simple for agents: refuse a feature that fails on creation
                self.features.remove(feat)
                if self.rollback is not None:
                    self.rollback -= 1
                self._undo.pop()
                self.rebuild()
                raise DocumentError(f"{feat['name']}: {err}")
        return feat

    def edit_feature(self, name: str, params: dict, replace: bool = False) -> dict:
        feat = self.find(name)
        self._checkpoint()
        old = copy.deepcopy(feat["params"])
        params = copy.deepcopy(params)
        if feat["type"] == "sketch" and "sketch" in params:
            params["sketch"] = _sketch_input(params["sketch"])
        feat["params"] = self._stored_refs(feat["type"], params if replace else {**feat["params"], **params})
        self.rebuild()
        err = self.state.get(feat["name"], {}).get("error")
        if err:
            feat["params"] = old
            self._undo.pop()
            self.rebuild()
            raise DocumentError(f"{feat['name']}: {err}")
        return feat

    def edit_sketch(self, name: str, fn) -> dict:
        """Apply fn(Sketch) to a sketch feature and rebuild."""
        feat = self.find(name)
        if feat["type"] != "sketch":
            raise DocumentError(f"{name} is not a sketch")
        self._checkpoint()
        old = copy.deepcopy(feat["params"])
        sk = Sketch(feat["params"].get("sketch"))
        try:
            result = fn(sk)
            sk.solve()
        except (SketchError, KeyError) as exc:
            self._undo.pop()
            raise DocumentError(str(exc)) from exc
        feat["params"]["sketch"] = sk.to_dict()
        self.rebuild()
        err = self.state.get(feat["name"], {}).get("error")
        if err:
            feat["params"] = old
            self._undo.pop()
            self.rebuild()
            raise DocumentError(f"{name}: {err}")
        return {"result": result, "status": sk.status}

    def delete_feature(self, name: str, with_children: bool = True) -> list[str]:
        feat = self.find(name)
        self._checkpoint()
        removed = [feat["name"]]
        self.features.remove(feat)
        if with_children:
            for sk in consumed_sketches(feat):
                if not any(sk in consumed_sketches(f) for f in self.features):
                    try:
                        self.features.remove(self.find(sk)); removed.append(sk)
                    except DocumentError:
                        pass
        if self.rollback is not None:
            self.rollback = min(self.rollback, len(self.features))
        self.rebuild()
        return removed

    def reorder(self, name: str, after: str | None) -> None:
        """Drag a feature to another place in the FeatureManager: it (with the sketches it consumes) goes right
        after `after` (None: to the top). Refused, as in SOLIDWORKS, when it would come before something it
        depends on or something depending on it would come first (the rebuild gets new errors)."""
        feat = self.find(name)
        group = [self.find(sk) for sk in consumed_sketches(feat) if any(f["name"] == sk for f in self.features)] + [feat]
        if after is not None and any(after == g["name"] for g in group):
            return
        before_errors = {k for k, v in self.state.items() if v.get("error")}
        self._checkpoint()
        old = list(self.features)
        rest = [f for f in self.features if f not in group]
        at = 0 if after is None else rest.index(self.find(after)) + 1
        self.features = rest[:at] + group + rest[at:]
        self.rebuild()
        new_errors = {k for k, v in self.state.items() if v.get("error")} - before_errors
        if new_errors:
            self.features = old
            self._undo.pop()
            self.rebuild()
            raise DocumentError(f"cannot move {name} there: {', '.join(sorted(new_errors))} would fail "
                                "(a feature must come after what it references)")

    def add_folder(self, name: str, features: list[str]) -> None:
        """Add to New Folder: group features in the FeatureManager (display only)."""
        if any(fd["name"] == name for fd in self.folders):
            raise DocumentError(f"a folder named {name!r} already exists")
        names = [self.find(n)["name"] for n in features]
        self._checkpoint()
        for fd in self.folders:  # a feature lives in one folder
            fd["features"] = [n for n in fd["features"] if n not in names]
        self.folders.append({"name": name, "features": names})
        self.dirty = True

    def remove_folder(self, name: str) -> None:
        """Dissolve a folder (its features stay)."""
        if not any(fd["name"] == name for fd in self.folders):
            raise DocumentError(f"no folder named {name!r}")
        self._checkpoint()
        self.folders = [fd for fd in self.folders if fd["name"] != name]
        self.dirty = True

    def rename(self, name: str, new_name: str) -> None:
        if any(f["name"] == new_name for f in self.features):
            raise DocumentError(f"{new_name} already exists")
        feat = self.find(name)
        self._checkpoint()
        old = feat["name"]
        feat["name"] = new_name
        rename_refs(self.features, getattr(self, "folders", []), old, new_name)  # (keep references working)
        self.rebuild()

    def set_suppressed(self, name: str, suppressed: bool, config: str | None = None) -> None:
        """Suppress in the given (default: active) configuration; Default writes the feature flag."""
        feat = self.find(name)
        self._checkpoint()
        config = config or self.active_config
        if config == "Default":
            feat["suppressed"] = bool(suppressed)
        else:
            self._config(config)["suppressed"][feat["name"]] = bool(suppressed)
        self.rebuild()

    def set_variable(self, name: str, expression) -> None:
        if not name.isidentifier():
            raise DocumentError("global variable names must be identifiers (letters, digits, _)")
        self._checkpoint()
        old = dict(self.variables)
        self.variables[name] = str(expression)
        try:
            Evaluator(self.variables)
        except EquationError as exc:
            self.variables = old
            self._undo.pop()
            raise DocumentError(str(exc)) from exc
        self.rebuild()

    def delete_variable(self, name: str) -> None:
        if name not in self.variables:
            raise DocumentError(f"no global variable {name!r}")
        self._checkpoint()
        del self.variables[name]
        self.rebuild()

    def _target_slot(self, target: str):
        owner, key = parse_target(target)
        feat = self.find(owner)
        if feat["type"] == "sketch":
            for d in feat["params"].get("sketch", {}).get("dimensions", []):
                if dim_name(d) == key or d["id"] == key:
                    return feat, ("dim", d)
            raise DocumentError(f"{owner} has no dimension {key}")
        return feat, ("param", feature_param_path(feat["type"], key))

    def set_equation(self, target: str, expression: str) -> None:
        """Drive a dimension/parameter by an equation, e.g. set_equation('D1@Sketch1', '"width"/2')."""
        feat, (kind, slot) = self._target_slot(target)
        expr = expression if str(expression).strip().startswith("=") else "=" + str(expression)
        self._checkpoint()
        old = copy.deepcopy(feat["params"])
        if kind == "dim":
            slot["expr"] = expr
        else:
            set_path(feat["params"], slot, expr)
        self.rebuild()
        err = self.state.get(feat["name"], {}).get("error")
        if err:
            feat["params"] = old
            self._undo.pop()
            self.rebuild()
            raise DocumentError(f"{feat['name']}: {err}")

    def clear_equation(self, target: str) -> None:
        feat, (kind, slot) = self._target_slot(target)
        self._checkpoint()
        if kind == "dim":
            slot.pop("expr", None)
        else:
            cur = self.dim_values.get(f"{target.split('@')[0]}@{feat['name']}") if "@" in target else None
            set_path(feat["params"], slot, cur if cur is not None else get_path(feat["params"], slot))
        self.rebuild()

    def equations(self) -> dict:
        ev_globals = {}
        try:
            ev_globals = Evaluator(self.variables).globals
        except EquationError:
            pass
        eqs = []
        for f in self.features:
            if f["type"] == "sketch":
                for d in f["params"].get("sketch", {}).get("dimensions", []):
                    if d.get("expr"):
                        eqs.append({"target": f"{dim_name(d)}@{f['name']}", "expression": d["expr"],
                                    "value": self.dim_values.get(f"{dim_name(d)}@{f['name']}")})
            else:
                for i, path in enumerate(FEATURE_DIMS.get(f["type"], []), 1):
                    v = get_path(f["params"], path)
                    if is_expr(v):
                        eqs.append({"target": f"D{i}@{f['name']}", "parameter": path, "expression": v,
                                    "value": self.dim_values.get(f"D{i}@{f['name']}")})
        return {"global_variables": [{"name": k, "expression": v, "value": ev_globals.get(k)} for k, v in self.variables.items()],
                "equations": eqs, "dimensions": self.dim_values}

    def _config(self, name: str) -> dict:
        if name not in self.configurations:
            raise DocumentError(f"no configuration {name!r}")
        return self.configurations[name]

    def _effective_config(self, name: str) -> dict:
        """What a configuration amounts to: its own suppression states and values over its parent's, and so on
        up the chain (a derived configuration follows its parent wherever it does not say otherwise)."""
        chain, seen = [], set()
        while name in self.configurations and name not in seen:
            seen.add(name)
            chain.append(self.configurations[name])
            name = self.configurations[name].get("parent")
        out = {"suppressed": {}, "values": {}}
        for cfg in reversed(chain):
            out["suppressed"].update(cfg.get("suppressed", {}))
            out["values"].update(cfg.get("values", {}))
        return out

    def add_configuration(self, name: str, copy_from: str | None = None, derived_from: str | None = None) -> None:
        if not name or name in self.configurations:
            raise DocumentError(f"configuration {name!r} already exists" if name else "give the configuration a name")
        if derived_from is not None:
            self._config(derived_from)
            self._checkpoint()
            self.configurations[name] = {"suppressed": {}, "values": {}, "parent": derived_from}
        else:
            self._checkpoint()
            src = self._config(copy_from or self.active_config)
            self.configurations[name] = copy.deepcopy(src)
        self.active_config = name
        self.rebuild()

    def activate_configuration(self, name: str) -> None:
        self._config(name)
        self.active_config = name
        self.rebuild()

    def delete_configuration(self, name: str) -> None:
        if name == "Default":
            raise DocumentError("the Default configuration cannot be deleted")
        self._config(name)
        children = [n for n, c in self.configurations.items() if c.get("parent") == name]
        if children:
            raise DocumentError(f"{name} has derived configurations ({', '.join(children)}): delete those first")
        self._checkpoint()
        del self.configurations[name]
        if self.active_config == name:
            self.active_config = "Default"
        self.rebuild()

    def save_display_state(self, name: str, hidden: list | None = None) -> None:
        if not name:
            raise DocumentError("give the display state a name")
        self._checkpoint()
        states = dict(getattr(self, "display_states", {}))
        states[name] = {"appearance": copy.deepcopy(self.appearance)}
        self.display_states, self.display_state = states, name
        self.dirty = True
        self.revision += 1

    def activate_display_state(self, name: str | None) -> None:
        states = getattr(self, "display_states", {})
        if name is not None and name not in states:
            raise DocumentError(f"no display state {name!r}; this part has {list(states)}")
        self._checkpoint()
        if name is not None:
            self.appearance = copy.deepcopy(states[name]["appearance"])
        self.display_state = name
        self.dirty = True
        self.revision += 1

    def delete_display_state(self, name: str) -> None:
        states = dict(getattr(self, "display_states", {}))
        if name not in states:
            raise DocumentError(f"no display state {name!r}")
        self._checkpoint()
        del states[name]
        self.display_states = states
        if getattr(self, "display_state", None) == name:
            self.display_state = None
        self.dirty = True
        self.revision += 1

    def _config_key(self, target: str) -> str:
        owner, key = parse_target(target)
        owner = self.find(owner)["name"]
        return f"{key}@{owner}" if key.startswith("D") and key[1:].isdigit() else f"{owner}.{key}"

    def set_configuration_value(self, config: str, target: str, value) -> None:
        """Override a dimension/parameter in one configuration (value or '=expression'); None removes the
        override (the configuration then uses the base value)."""
        self._config(config)
        k = self._config_key(target)
        self._checkpoint()
        if value is None:
            self.configurations[config]["values"].pop(k, None)
        else:
            self.configurations[config]["values"][k] = value
        self.rebuild()

    def get_design_table(self) -> dict:
        """The design table: the stored one, or one made from the configurations (a column per overridden
        value and per feature suppressed somewhere; $STATE@Feature cells are S / U)."""
        if self.design_table:
            return copy.deepcopy(self.design_table)
        cols: list[str] = []
        for c in self.configurations.values():
            for k in c.get("values", {}):
                if k not in cols:
                    cols.append(k)
            for n in c.get("suppressed", {}):
                if f"$STATE@{n}" not in cols:
                    cols.append(f"$STATE@{n}")
        rows = []
        for name, c in self.configurations.items():
            vals = []
            for col in cols:
                if col.startswith("$STATE@"):
                    feat = col[7:]
                    base = next((f["suppressed"] for f in self.features if f["name"] == feat), False)
                    vals.append("S" if c.get("suppressed", {}).get(feat, base) else "U")
                else:
                    v = c.get("values", {}).get(col)
                    vals.append("" if v is None else v)
            rows.append({"name": name, "values": vals})
        return {"columns": cols, "rows": rows}

    def apply_design_table(self, columns: list[str], rows: list[dict]) -> list[str]:
        """Design Table: each row is a configuration (made if missing), each column a dimension ("D1@Sketch1",
        "Boss-Extrude1.depth") or "$STATE@Feature" (S suppressed / U unsuppressed); an empty cell keeps the
        base value. The table is kept with the part."""
        keys = []
        for col in columns:
            if col.startswith("$STATE@"):
                keys.append(("state", self.find(col[7:])["name"]))
            else:
                keys.append(("value", self._config_key(col)))
        self._checkpoint()
        made = []
        for row in rows:
            name = str(row["name"]).strip()
            if not name:
                continue
            if name not in self.configurations:
                self.configurations[name] = {"suppressed": {}, "values": {}}
                made.append(name)
            cfg = self.configurations[name]
            for (kind, key), cell in zip(keys, row.get("values", [])):
                cell = "" if cell is None else cell
                if kind == "state":
                    if str(cell).strip():
                        cfg["suppressed"][key] = str(cell).strip().upper().startswith("S")
                    else:
                        cfg["suppressed"].pop(key, None)
                elif str(cell).strip() == "":
                    cfg["values"].pop(key, None)
                else:
                    cfg["values"][key] = cell if isinstance(cell, (int, float)) else (
                        str(cell).strip() if str(cell).strip().startswith("=") else float(cell))
        self.design_table = {"columns": list(columns), "rows": copy.deepcopy(rows)}
        self.rebuild()
        return made

    def delete_design_table(self) -> None:
        """Delete the design table (the configurations it made stay)."""
        self._checkpoint()
        self.design_table = None
        self.dirty = True

    def _effective_params(self, f: dict, ev: Evaluator, cfg: dict) -> dict:
        p = copy.deepcopy(f["params"])
        name, overrides = f["name"], cfg.get("values", {})
        if f["type"] == "sketch":
            for d in p.get("sketch", {}).get("dimensions", []):
                key = f"{dim_name(d)}@{name}"
                val = overrides.get(key, d.get("expr"))
                if val is not None and not d.get("driven"):
                    d["value"] = ev.eval(val)
            return p
        for i, path in enumerate(FEATURE_DIMS.get(f["type"], []), 1):
            key = f"D{i}@{name}"
            val = overrides.get(key, overrides.get(f"{name}.{path}", get_path(p, path)))
            if val is None:
                continue
            if is_expr(val) or isinstance(val, (int, float)):
                v = ev.eval(val)
                set_path(p, path, int(v) if "count" in path else v)
                ev.values[key] = v
        for k, v in list(p.items()):  # any other parameter given as an expression or overridden
            if f"{name}.{k}" in overrides:
                v = overrides[f"{name}.{k}"]
            if is_expr(v):
                p[k] = ev.eval(v)
        return p

    def rollback_to(self, name: str | None) -> None:
        """Move the rollback bar to just after `name` (None = end of tree)."""
        self._checkpoint()
        self.rollback = None if name is None else self.index(name) + 1
        if self.rollback is not None and self.rollback >= len(self.features):
            self.rollback = None
        self.rebuild()

    def set_material(self, name: str, density: float | None = None, properties: dict | None = None) -> None:
        """Library (or custom library) material by name; density / properties override its values (elastic
        modulus, Poisson ratio, strengths, conductivity, specific heat, colour), as an edited copy does."""
        from openswx.core.materials import FIELDS, lookup
        lib = lookup(name) or {}
        props = {k: v for k, v in (properties or {}).items() if k in FIELDS and k != "category" and v is not None}
        if density is None and not lib and not props.get("density"):
            raise DocumentError(f"{name!r} is not in the material library; give its density")
        self._checkpoint()
        self.material = {**lib, **props, "name": lib.get("name", name),
                         "density": float(density if density is not None else props.get("density", lib.get("density")))}
        self.revision += 1

    def set_appearance(self, color: str | None, target: str = "part", ref=None) -> None:
        """Colour the whole part, one feature's faces, or a single face (ref = face reference dict)."""
        if color is not None and not (isinstance(color, str) and len(color) == 7 and color.startswith("#")):
            raise DocumentError("colour must be '#rrggbb' or null to clear")
        self._checkpoint()
        a = self.appearance
        if target == "part":
            a["part"] = color
        elif target == "feature":
            self.find(ref)
            if color is None:
                a["features"].pop(ref, None)
            else:
                a["features"][ref] = color
        elif target == "face":
            a["faces"] = [x for x in a["faces"] if x["ref"] != ref]
            if color is not None:
                a["faces"].append({"ref": ref, "color": color})
        else:
            raise DocumentError("target must be part, feature or face")
        self.revision += 1

    def face_colors(self) -> list:
        """Per-face display colour (None = default), in body.faces() order: face > feature > part."""
        from openswx.core.geom import resolve_face
        body = self.body
        if body is None:
            return []
        faces = body.faces()
        cols = [self.appearance.get("part") or None] * len(faces)
        named = [f["name"] for f in self.features if f["name"] in self.appearance.get("features", {})]
        if named:
            from openswx.core.geom import interior_point
            pts = [interior_point(f) for f in faces]
        for name in named:  # a face belongs to a feature when it lies on that feature's tool boundary
            tools = [tf for _, t in self.ctx.tools.get(name, []) for tf in t.faces()]
            for i, c in enumerate(pts):
                if any(tf.distance_to(c) < 1e-5 for tf in tools):
                    cols[i] = self.appearance["features"][name]
        for item in self.appearance.get("faces", []):
            try:
                target = resolve_face(body, item["ref"])
            except Exception:  # the face no longer exists after an edit
                continue
            for i, f in enumerate(faces):
                if f.is_same(target):
                    cols[i] = item["color"]
        return cols

    def rebuild(self) -> dict:
        t0 = time.perf_counter()
        ctx = Ctx(flat=getattr(self, "flattened", False))
        state: dict[str, dict] = {}
        active = self.features if self.rollback is None else self.features[: self.rollback]
        cfg = self._effective_config(self.active_config)
        # sheet metal Unfold: the bends it lists (those before it) are built flat from the start; its Fold bends
        # them back, wrapping onto the bends whatever was cut in between
        seen: set[str] = set()
        for f in active:
            if f["type"] == "unfold" and not cfg.get("suppressed", {}).get(f["name"], f["suppressed"]):
                for b in f["params"].get("bends") or []:
                    if b in seen and b not in ctx.unfold:
                        ctx.unfold[b] = f["name"]
            seen.add(f["name"])
        try:
            ev = Evaluator(self.variables)
        except EquationError as exc:
            ev = Evaluator({})
            state["__equations__"] = {"status": "error", "error": str(exc)}
        # incremental: the state after each feature is kept under a hash of everything up to it, so a rebuild
        # after an edit picks up from the first feature that changed (the history before it is not rebuilt)
        cache = self.__dict__.setdefault("_rb_cache", {})
        if len(cache) > 600:  # (the oldest half goes, instead of all of it)
            for k in list(cache)[:300]:
                cache.pop(k, None)
        chain = hashlib.sha256(repr((ctx.flat, sorted(ctx.unfold.items()))).encode())
        reuse = True
        bodies: list[tuple[str, object]] = []  # (feature, body after it): which feature made each face
        for f in self.features:
            if f not in active:
                state[f["name"]] = {"status": "rolled_back"}
                chain.update(b"\0rolled back " + f["name"].encode())
                continue
            if cfg.get("suppressed", {}).get(f["name"], f["suppressed"]):
                state[f["name"]] = {"status": "suppressed"}
                chain.update(b"\0suppressed " + f["name"].encode())
                continue
            key = None
            try:
                params = self._effective_params(f, ev, cfg)
                chain.update(json.dumps([f["name"], f["type"], _input_only(f["type"], params)], sort_keys=True, default=str).encode())
                key = chain.hexdigest()
                hit = cache.get(key) if reuse else None
                if hit is not None:
                    ctx, ev.values = _ctx_copy(hit[0]), dict(hit[2])
                    state[f["name"]] = dict(hit[1])
                    if hit[3] is not None:  # (the solved sketch goes back into the feature, as when built)
                        _keep_solved(f, copy.deepcopy(hit[3]), ev)
                    bodies.append((f["name"], ctx.body))
                    continue
                reuse = False
                before = ctx.body
                BUILDERS[f["type"]](ctx, params, f["name"])
                if ctx.body is not None and ctx.body is not before:  # persistent face names (openswx/core/naming.py)
                    sks = [(s, *ctx.sketches[s]) for s in consumed_sketches(f) if s in ctx.sketches]
                    try:
                        naming.register(ctx.body, naming.name_faces(ctx.body, before, f["name"], sks))
                    except Exception:  # (unnamed faces are found by geometry, as before)
                        pass
                if f["type"] == "sketch":  # keep solved geometry, preserve expressions
                    _keep_solved(f, params["sketch"], ev)
                state[f["name"]] = {"status": "ok", **ctx.info.get(f["name"], {})}
            except (FeatureError, SketchError, KeyError, ValueError, EquationError) as exc:
                state[f["name"]] = {"status": "error", "error": str(exc)}
            except Exception as exc:  # kernel failures
                state[f["name"]] = {"status": "error", "error": f"geometry kernel error: {exc}"}
            if key is not None:
                solved = copy.deepcopy(params["sketch"]) if f["type"] == "sketch" and params else None
                cache[key] = (_ctx_copy(ctx), dict(state[f["name"]]), dict(ev.values), solved)
            bodies.append((f["name"], ctx.body))
        self.ctx, self.state, self.dim_values = ctx, state, dict(ev.values)
        self._feature_bodies, self._face_owner = bodies, None
        self.revision += 1
        self.dirty = True
        return {"seconds": round(time.perf_counter() - t0, 3), "errors": {k: v["error"] for k, v in state.items() if "error" in v}}

    @property
    def body(self):
        return self.ctx.body

    def _absorbers(self) -> dict[str, list[str]]:
        """Sketch name -> the features that absorb it, in tree order."""
        out: dict[str, list[str]] = {}
        for g in self.features:
            for s in consumed_sketches(g):
                out.setdefault(s, []).append(g["name"])
        return out

    def sketch_hidden(self, name: str, absorbers: dict[str, list[str]] | None = None) -> bool:
        """Whether a sketch is hidden in the graphics area: as last set with set_sketch_visibility, otherwise the
        SOLIDWORKS default - hidden while a feature that builds without error absorbs it (an extrude's profile),
        shown when nothing uses it. Native and imported parts follow the same rule."""
        explicit = self.find(name)["params"].get("hidden")
        if explicit is not None:
            return bool(explicit)
        return self.sketch_default_hidden(name, absorbers)

    def sketch_default_hidden(self, name: str, absorbers: dict[str, list[str]] | None = None) -> bool:
        """A sketch's state when nobody chose one: hidden while a feature that builds absorbs it."""
        users = (absorbers if absorbers is not None else self._absorbers()).get(name, [])
        return any(self.state.get(g, {}).get("status") == "ok" for g in users)

    def tree(self) -> list[dict]:
        items = []
        absorbers = self._absorbers()
        for i, f in enumerate(self.features):
            st = self.state.get(f["name"], {})
            items.append({
                "id": f["id"], "name": f["name"], "type": f["type"], "suppressed": f["suppressed"],
                "status": st.get("status"), "error": st.get("error"), "sketch_state": st.get("sketch_state"),
                "absorbed_by": (absorbers.get(f["name"]) or [None])[0],
                # (sketches: shown or hidden in the graphics area; None for features that are not sketches)
                "hidden": self.sketch_hidden(f["name"], absorbers) if f["name"] in self.ctx.sketches else None,
                "rolled_back": self.rollback is not None and i >= self.rollback,
                # (an imported SOLIDWORKS body: why its feature history was not rebuilt)
                **({"history_not_rebuilt": f["params"]["history_not_rebuilt"]}
                   if f["params"].get("history_not_rebuilt") else {}),
            })
        return items

    def summary(self, *, include_volume: bool = True) -> dict:
        # Exact integration of spline surfaces can take minutes. Tab navigation
        # needs the body count, but never uses the volume.
        mp = mass_properties(self.body, self.material["density"], cached_only=not include_volume)
        if mp is not None:
            geometry = {"bodies": mp["bodies"], "volume_mm3": round(mp["volume"], 6)}
        else:
            geometry = {"bodies": len(self.body.solids()) if self.body is not None else 0}
        return {
            "name": self.name, "path": self.path, "units": self.units, "material": self.material,
            "appearance": self.appearance, "properties": self.properties, "drawing": self.drawing, "study": self.study,
            "revision": self.revision, "dirty": self.dirty, "rollback": self.rollback,
            "can_undo": bool(self._undo), "can_redo": bool(self._redo),
            "default_tree": DEFAULT_TREE, "features": self.tree(),
            "configurations": list(self.configurations), "active_config": self.active_config,
            "flattened": getattr(self, "flattened", False), "sheet_metal": self.ctx.sheet is not None,
            "global_variables": self.variables, "tolerances": getattr(self, "tolerances", {}),
            "requirements": getattr(self, "requirements", []), "folders": self.folders,
            "display_states": list(getattr(self, "display_states", {})), "display_state": getattr(self, "display_state", None),
            "derived_configurations": {n: c["parent"] for n, c in self.configurations.items() if c.get("parent")}, "design_table": self.design_table is not None,
            "named_views": getattr(self, "named_views", {}), "pmi": getattr(self, "pmi", []),
            "render": getattr(self, "render", {}),
            **({"history_report": self.history_report} if getattr(self, "history_report", None) else {}),
            **geometry,
            "errors": {k: v["error"] for k, v in self.state.items() if v.get("error")},
        }

    def feature_detail(self, name: str) -> dict:
        f = self.find(name)
        out = copy.deepcopy(f)
        out["state"] = self.state.get(f["name"], {})
        if f["type"] == "sketch":
            out["sketch"] = Sketch(f["params"].get("sketch")).summary()  # (as solved: ~solved, with labels)
        return out

    def face_features(self) -> dict[str, str]:
        """Which feature made each face of the part ({"Face3": "Boss-Extrude1"}): the first feature after
        which a face of the same kind lies at the face's interior point. Used to highlight a feature's faces
        and a face's feature in the FeatureManager, as SOLIDWORKS does."""
        if getattr(self, "_face_owner", None) is not None:
            return self._face_owner
        from openswx.core.geom import geom_name, interior_point
        out: dict[str, str] = {}
        body = self.body
        if body is not None:
            import numpy as np
            steps, prev = [], None
            for name, b in getattr(self, "_feature_bodies", []):
                if b is not None and b is not prev:
                    faces = b.faces()
                    boxes = [g.bounding_box() for g in faces]
                    lo = np.array([[q.min.X, q.min.Y, q.min.Z] for q in boxes]) - 1e-4
                    hi = np.array([[q.max.X, q.max.Y, q.max.Z] for q in boxes]) + 1e-4
                    steps.append((name, faces, np.array([geom_name(g) for g in faces]), lo, hi))
                prev = b
            for i, f in enumerate(body.faces()):
                kind, p = geom_name(f), interior_point(f)
                q = np.array([p.X, p.Y, p.Z])
                for name, faces, kinds, lo, hi in steps:
                    cand = np.nonzero((kinds == kind) & (lo <= q).all(axis=1) & (q <= hi).all(axis=1))[0]
                    if any(faces[j].distance_to(p) < 1e-5 for j in cand):
                        out[f"Face{i}"] = name
                        break
        self._face_owner = out
        return out

    def topology(self) -> dict:
        body = self.body
        if body is None:
            return {"faces": [], "edges": []}
        from openswx.core.naming import labels_of
        body_faces, body_edges = body.faces(), body.edges()
        faces = [face_info(i, f) for i, f in enumerate(body_faces)]
        edges = [edge_info(i, e) for i, e in enumerate(body_edges)]
        labels = labels_of(body) or {}
        sides: dict[int, list] = {}  # edge hash -> [(edge, name of a face it bounds)]: one pass over the faces
        for info, f in zip(faces, body_faces):  # persistent names: valid after later edits, unlike the ids
            label = labels.get(hash(f))
            if label:
                info["name"] = label
            for e in f.edges():
                sides.setdefault(hash(e), []).append((e, label))
        for info, e in zip(edges, body_edges):
            names = [lab for other, lab in sides.get(hash(e), ()) if other.is_same(e)]
            if len(names) == 2 and all(names):
                info["name"] = "|".join(sorted(names))  # an edge is named by the two faces it lies between
        return {"faces": faces, "edges": edges}

    def mesh(self) -> dict:
        m = tessellate(self.body)
        for sname, surf in self.ctx.surfaces.items():  # surface bodies (shown, not pickable as solid faces)
            sm = tessellate(surf)
            m.setdefault("surfaces", []).extend({**f, "id": f"{sname}/{f['id']}"} for f in sm["faces"])
            m["edges"].extend({**e, "id": f"{sname}/{e['id']}"} for e in sm["edges"])
        for f, c in zip(m["faces"], self.face_colors()):
            if c:
                f["color"] = c
        m["material_color"] = self.material.get("color")
        m["sketches"] = self.sketch_overlays()
        m["planes"] = self.plane_overlays()
        m["refs"] = self.ref_overlays()
        m["revision"] = self.revision
        return m

    def sketch_overlays(self) -> list[dict]:
        out = []
        absorbers = self._absorbers()
        for name, (sk, plane) in self.ctx.sketches.items():
            st = sk.status.get("entities", {})
            ents = []
            for eid, e in sk.entities.items():
                if e["type"] == "point":
                    p = plane.from_local_coords(_v(sk.coords(e["p"])))
                    ents.append({"id": eid, "label": sk.label(eid), "type": "point", "p": [p.X, p.Y, p.Z], "state": st.get(eid)})
                    continue
                from openswx.core.sketch import _entity_edges
                for edge in _entity_edges(sk, e, plane):
                    n = 2 if edge.geom_type.name.lower() == "line" else (12 if e["type"] == "text" else 48)
                    pts = [edge.position_at(t / (n - 1)) for t in range(n)]
                    ents.append({"id": eid, "label": sk.label(eid), "type": e["type"], "construction": e.get("construction", False),
                                 "state": st.get(eid), "p": [c for q in pts for c in (q.X, q.Y, q.Z)]})
            out.append({"name": name, "entities": ents, "state": sk.status.get("state"),
                        "origin": list(plane.origin), "x": list(plane.x_dir), "z": list(plane.z_dir),
                        "absorbed": any(self.state.get(g, {}).get("status") == "ok" for g in absorbers.get(name, [])),
                        "hidden": self.sketch_hidden(name, absorbers)})
        return out

    def ref_overlays(self) -> list[dict]:
        """Reference axes, points and coordinate systems for the viewport (hidden ones flagged)."""
        out = []
        hidden = {f["name"] for f in self.features if f["params"].get("hidden")}
        for name, ax in self.ctx.axes.items():
            out.append({"kind": "axis", "name": name, "origin": list(ax.position), "dir": list(ax.direction), "hidden": name in hidden})
        for name, q in self.ctx.points.items():
            out.append({"kind": "point", "name": name, "p": list(q), "hidden": name in hidden})
        for name, edges in self.ctx.curves.items():
            pts = []
            for e in edges:
                n = 2 if e.geom_type.name.lower() == "line" else min(2000, max(16, int(e.length / 2)))
                pts.append([c for t in range(n) for c in e.position_at(t / (n - 1))])
            out.append({"kind": "curve", "name": name, "polylines": pts, "hidden": name in hidden})
        for name, pl in self.ctx.csys.items():
            out.append({"kind": "csys", "name": name, "origin": list(pl.origin), "x": list(pl.x_dir), "y": list(pl.y_dir),
                        "z": list(pl.z_dir), "hidden": name in hidden})
        return out

    def plane_overlays(self) -> list[dict]:
        """Planes for the viewport: shown (translucent) unless hidden - a plane feature's own flag, the standard
        planes' in appearance["hidden"]."""
        out = []
        hidden = set(self.appearance.get("hidden", [])) | {f["name"] for f in self.features if f["params"].get("hidden")}
        for name, pl in self.ctx.planes.items():
            out.append({"name": name, "origin": list(pl.origin), "x": list(pl.x_dir), "z": list(pl.z_dir),
                        "standard": name in ("Front", "Top", "Right"), "hidden": name in hidden})
        return out


def _v(xy):
    from build123d import Vector
    return Vector(xy[0], xy[1], 0)
