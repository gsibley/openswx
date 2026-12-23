"""FastAPI server: SOLIDWORKS-style web UI, JSON command API, live events (SSE) and MCP over HTTP."""
from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import logging
import os
import re
import secrets
import sys
import tempfile
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

from openswx import session as S
from openswx.icons import sprite as icon_sprite
from openswx.server.mesh_binary import VERSION as MESH_VERSION, encode_mesh
from openswx.system import cache

_log = logging.getLogger("openswx.web")

WEB = Path(__file__).parent.parent / "web"

SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
}
CSP = (
    "default-src 'self'; "
    "script-src 'self' 'nonce-{nonce}'{eval}; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob:; "
    "font-src 'self'; "
    "connect-src 'self'; "
    "worker-src 'self' blob:; "
    "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
)
# the page and every static file, vendored libraries included, are revalidated on each load (a 304 when
# unchanged): their names carry no version, so a long-lived cache would serve an old copy after an upgrade
UI_CACHE = "no-cache"
_UI_EVAL = os.environ.get("OPENSWX_UI_EVAL", "").strip().lower() not in ("", "0", "false", "no")
_INLINE_SCRIPT = re.compile(r'<script(?=[\s>])(?![^>]*\bsrc=)(?![^>]*\bnonce=)', re.I)


@contextlib.contextmanager
def _at_rest():
    """The command lock, for a route that reads more than one thing or a document itself: no other client's command
    comes between, and no preview's copy stands in for the document. It is the only lock taken here, and the
    commands called inside take it again (it is re-entrant)."""
    if not S.APP.lock.acquire(timeout=30):
        raise HTTPException(status_code=503, detail="openswx is busy, try again")
    try:
        yield
    finally:
        S.APP.lock.release()


def _viewport_mesh() -> bytes:
    """Keep one packed frame per open assembly across tab switches."""
    with _at_rest():
        doc = S.APP.active_doc
        key = doc.mesh_key() if getattr(doc, "kind", "part") == "assembly" else None
        cached = getattr(doc, "_packed_mesh", None)
        if key is not None and cached and cached[0] == key:
            return cached[1]
        disk_key = key if isinstance(key, str) else None
        kind = f"assembly-mesh-v{MESH_VERSION}"
        if disk_key:
            data = cache.get_bytes(kind, disk_key)
            if data is not None:
                doc._packed_mesh = (key, data)
                return data
        mesh = doc.mesh(arrays=True) if key is not None else S.get_mesh()
    data = encode_mesh(mesh)
    if disk_key:
        cache.put_bytes(kind, disk_key, data)
    # Publish the bytes together with the key captured under the lock. A subsequent edit
    # changes that key, even if it happened while the bytes were being packed.
    if key is not None:
        doc._packed_mesh = (key, data)
    return data


def create_app(mount_mcp: bool = True, token: str | None = "auto", host: str = "127.0.0.1",
               view_token: str | None = None, *, desktop_user_agent: str | None = None) -> FastAPI:
    """The server application. `token`: what /api/ and /mcp ask for ("auto": the user's saved token; None: no
    token, for tests and --no-token). `host`: the address being served; anything but loopback also accepts
    requests addressed to other names (see security.py). The macOS shell identifies its own webview
    with desktop_user_agent so regular browsers keep the default script policy."""
    from openswx.server import security
    if token == "auto":
        token = security.user_token()
    mcp = None
    if mount_mcp:
        from openswx.server.mcp_server import build_mcp
        mcp = build_mcp()
        mcp_app = mcp.streamable_http_app(streamable_http_path="/", host=host)

    @contextlib.asynccontextmanager
    async def lifespan(app):
        if mcp is not None:
            async with mcp.session_manager.run():
                yield
        else:
            yield

    app = FastAPI(title="openswx", lifespan=lifespan)
    app.add_middleware(security.Guard, token=token, loopback_only=security.is_loopback(host), view_token=view_token)
    # large JSON (the mesh, the model) about 6x smaller on the wire; the event stream is left uncompressed
    from starlette.middleware.gzip import GZipMiddleware
    app.add_middleware(GZipMiddleware, minimum_size=4096, compresslevel=1)

    @app.middleware("http")
    async def ui_headers(request: Request, call_next):
        """Every response gets the headers above, and the UI's files are revalidated on each load (UI_CACHE). The
        per-response nonce is what the inline import map in the page carries."""
        nonce = secrets.token_urlsafe(16)
        request.state.csp_nonce = nonce
        response = await call_next(request)
        for name, value in SECURITY_HEADERS.items():
            response.headers[name] = value
        path = request.url.path
        # Cocoa pywebview builds its API with new Function and returns results through eval.
        # The user agent selects a policy only after the normal token check.
        bridge = (desktop_user_agent and token and security.is_loopback(host)
                  and path == "/" and response.status_code == 200 and not request.scope.get("openswx.view_only")
                  and request.headers.get("user-agent") == desktop_user_agent)
        response.headers["Content-Security-Policy"] = CSP.format(nonce=nonce, eval=" 'unsafe-eval'" if _UI_EVAL or bridge else "")
        if path == "/" or path.startswith("/static/"):
            response.headers["Cache-Control"] = UI_CACHE
        return response

    if mcp is not None:
        app.mount("/mcp", mcp_app)
    app.mount("/static", StaticFiles(directory=WEB), name="static")

    @app.get("/")
    def index(request: Request):
        html = (WEB / "index.html").read_text(encoding="utf-8")
        nonce = request.state.csp_nonce
        html = _INLINE_SCRIPT.sub(lambda m: f'{m.group(0)} nonce="{nonce}"', html)  # the inline import map: allowed
        html = html.replace("<!-- icon-sprite -->", icon_sprite(), 1)  # one page request, no icon requests
        if S.home_at_start():  # Home up from the first paint: no frame of the empty graphics area before it
            html = html.replace('<div id="home" class="hidden">', '<div id="home" class="starting">', 1)
        return HTMLResponse(html)

    @app.get("/api/health")
    def health():
        """Lock-free status: which command (if any) is running and for how long."""
        import time as _t
        busy = getattr(S.APP, "busy", None)
        return {"app": "openswx", "version": S.APP.version, "pid": os.getpid(), "busy": busy[0] if busy else None,
                "busy_seconds": round(_t.time() - busy[1], 2) if busy else 0.0}

    @app.get("/api/commands")
    def commands():
        return {n: {"doc": m["doc"], "category": m["category"], "mutates": m["mutates"]} for n, m in S.COMMANDS.items()}

    @app.post("/api/command")
    async def run_command(req: Request):
        body = await req.json()
        if req.scope.get("openswx.view_only"):  # a view-only link: queries only, and none that writes a file
            meta = S.COMMANDS.get(body.get("name"))
            if meta is None or meta["mutates"] or meta["category"] != "query" or body.get("name") in S.FILE_ARGS:
                return JSONResponse({"ok": False, "error": "this is a view-only link: the model cannot be changed from it"},
                                    status_code=403)
        if not isinstance(body, dict) or not isinstance(body.get("name"), str):
            return JSONResponse({"ok": False, "error": "a command needs a name"}, status_code=400)
        try:
            result = await asyncio.to_thread(S.call, body["name"], body.get("args") or {}, "ui")
        except S.CommandError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
        except Exception:  # noqa: BLE001 - a fault outside the command itself: the page still gets an answer it can show
            _log.exception("command %s failed", body.get("name"))
            return JSONResponse({"ok": False, "error": f"{body.get('name')} failed inside openswx (details in the log)"},
                                status_code=500)
        return {"ok": True, "result": result, "version": S.APP.version}

    @app.post("/api/preview")
    async def run_preview(req: Request):
        body = await req.json()
        try:
            return await asyncio.to_thread(S.preview, body.get("name"), body.get("args") or {}, not body.get("if_idle"))
        except Exception:  # noqa: BLE001 - (as above)
            _log.exception("preview of %s failed", body.get("name"))
            return {"ok": False, "error": f"no preview for {body.get('name')}"}

    @app.get("/api/state")
    def state(include_volume: bool = True):
        with _at_rest():  # (the model and the list of documents of one moment)
            return {"version": S.APP.version, "model": S.get_model(include_volume=include_volume), "documents": S.list_documents()}

    def collab_module():
        # Home can be importing the optional client on another thread when
        # the first event stream starts. Its status API is defined last.
        mod = sys.modules.get("openswx.collab.doc")
        return mod if hasattr(mod, "status") else None

    @app.get("/api/collab")
    def collab():
        """Live collaboration state for the UI, without waiting for a running command: {"revision", "documents":
        [per cloud document, keyed by document_id: state, sync_state, seq, role, peers (presence, draft), locks,
        broken, conflicts, recent, ...]}.
        `revision` goes up whenever any of it changes (the event stream carries it as "collab", and the fields
        that changed since it last said as "collab_status": see collab_changes)."""
        mod = collab_module()
        return mod.status() if mod is not None else {"revision": 0, "documents": []}

    @app.post("/api/collab/presence")
    async def collab_presence(req: Request):
        """collab_presence for the UI's pointer and drafts (about 20 a second): it reads no document, so it does
        not queue behind the command lock (a rebuild would otherwise freeze your pointer on the others' screens)."""
        if req.scope.get("openswx.view_only"):
            return JSONResponse({"ok": False, "error": "this is a view-only link"}, status_code=403)
        body = await req.json()
        args = body.get("args") if isinstance(body, dict) else None
        if not isinstance(args, dict):
            return JSONResponse({"ok": False, "error": "give args"}, status_code=400)
        mod = sys.modules.get("openswx.collab.commands_collab")
        if mod is None:
            return JSONResponse({"ok": False, "error": "live collaboration is not running"}, status_code=400)
        problem = _presence_problem(args, mod.PRESENCE_ARGS)
        if problem:
            return JSONResponse({"ok": False, "error": problem}, status_code=400)
        try:
            return {"ok": True, "result": await asyncio.to_thread(mod.send_presence, **args)}
        except S.DocumentError:  # (not a cloud document, or collaboration not installed): the reason goes to the log
            _log.info("presence not sent", exc_info=True)
            return JSONResponse({"ok": False, "error": "presence not sent: the active document is not a live cloud "
                                                       "document (details in the log)"}, status_code=400)

    @app.get("/api/mesh")
    def mesh():
        return S.get_mesh()

    @app.get("/api/mesh.bin")
    def mesh_binary():
        """The same mesh as /api/mesh, with its big number arrays as little-endian typed-array buffers."""
        return Response(_viewport_mesh(), media_type="application/octet-stream")

    def collab_revision() -> int:
        mod = collab_module()
        return mod.REVISION[0] if mod is not None else 0

    def collab_live() -> bool:
        """Is a cloud document open (others' pointers may move)?"""
        mod = collab_module()
        return mod is not None and any(not c.closed for c in list(mod.CLIENTS.values()))

    pages: dict[str, int] = {}  # a page's id -> its open event streams
    visits: dict[str, int] = {}  # a page's id -> how many streams it has opened (a later one: not gone after all)
    gone_tasks: set = set()

    async def page_gone(page: str) -> None:
        """A page's event stream ended: once it has not come back for a while (a closed or crashed tab, not a
        reconnect), the collaboration locks it took are freed."""
        try:
            grace = float(os.environ.get("OPENSWX_COLLAB_PAGE_GRACE", "15"))
        except ValueError:
            grace = 15.0
        visit = visits.get(page)
        await asyncio.sleep(max(0.0, grace))
        if pages.get(page, 0) == 0 and visits.get(page) == visit:  # (back meanwhile and gone again: a new grace)
            pages.pop(page, None)
            visits.pop(page, None)
            mod = collab_module()
            if mod is not None:
                await asyncio.to_thread(mod.release_owner, page)

    @app.get("/api/events")
    async def events(request: Request, page: str | None = None):
        page = page if page and re.fullmatch(r"[A-Za-z0-9-]{8,64}", page) else None

        async def stream():
            last, last_collab = -1, 0
            sent: dict[str, dict[str, str]] = {}  # (per cloud document: each field as last sent on this stream)
            first = True
            if page:
                pages[page] = pages.get(page, 0) + 1
                visits[page] = visits.get(page, 0) + 1
            try:
                while True:
                    if await request.is_disconnected():
                        break
                    # (read once: a change while the status below is awaited is the next event's, not lost)
                    version, rev = S.APP.version, collab_revision()
                    if version != last or rev != last_collab:
                        entry = S.APP.log[-1] if S.APP.log else None
                        event = {"version": version, "last": entry}
                        if rev != last_collab:  # (collaboration: only what changed since this stream last said)
                            st = await asyncio.to_thread(collab)
                            event["collab"] = st.get("revision", rev)
                            event["collab_status"] = collab_changes(sent, st, first)
                            first = False
                        last, last_collab = version, rev
                        yield f"data: {json.dumps(event, default=str)}\n\n"
                    await asyncio.sleep(0.05 if collab_live() else 0.15)  # (others' pointers: ~20 a second)
            finally:
                if page:
                    pages[page] -= 1
                    task = asyncio.get_running_loop().create_task(page_gone(page))
                    gone_tasks.add(task)
                    task.add_done_callback(gone_tasks.discard)
        return StreamingResponse(stream(), media_type="text/event-stream")

    @app.post("/api/upload")
    async def upload(req: Request):
        """Open/import a file sent by the browser: {"filename": ..., "data": base64, "mode": "open" | "import" |
        "stage"}. "stage" only stores it and returns {"path": ...}: the page then opens it as a job, so a long open
        (a SOLIDWORKS history rebuild) shows its progress."""
        body = await req.json()
        try:
            content = base64.b64decode(body["data"])
            tmp = _temp_path(str(body.get("filename") or ""), "upload")
            tmp.write_bytes(content)
        except (KeyError, TypeError, ValueError):
            return JSONResponse({"ok": False, "error": "the file did not arrive whole; try again"}, status_code=400)
        except OSError as exc:  # (a full disk, say)
            from openswx.system import safefile
            return JSONResponse({"ok": False, "error": safefile.why(exc)}, status_code=500)
        if body.get("mode") == "stage":
            return {"ok": True, "result": {"path": str(tmp)}}
        cmd = "import_file" if body.get("mode") == "import" else "open_part"
        try:
            result = await asyncio.to_thread(S.call, cmd, {"path": str(tmp)}, "ui")  # (the user's own Open, not an agent)
        except S.CommandError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
        return {"ok": True, "result": result}

    @app.get("/api/download")
    def download(format: str = "oswprt"):
        if format == "oswprt":
            with _at_rest():
                doc = S.APP.doc
                name, content = doc.name, json.dumps(doc.to_dict(), indent=1)
            return Response(content, media_type="application/json",
                            headers={"Content-Disposition": f'attachment; filename="{name}.oswprt"'})
        from openswx.exchange import formats
        spec = formats.by_id(format)
        if spec is None or not spec.export:
            raise HTTPException(400, "format must be oswprt or one of " + ", ".join(f.id for f in formats.all_formats() if f.export))
        format = spec.id
        ext = "igs" if format == "iges" else spec.extensions[0].lstrip(".")
        with _at_rest():  # (the file is named after the document it is of)
            tmp = _temp_path(f"{S.APP.active_doc.name}.{ext}", f"model.{ext}")  # assemblies export too
            try:
                S.export_file(str(tmp), format)
            except S.CommandError as exc:
                raise HTTPException(400, str(exc)) from exc
        return FileResponse(tmp, filename=tmp.name)

    @app.get("/api/drawing")
    def drawing(sheet: str = "A3", projection: str = "third"):
        try:
            res = S.create_drawing(sheet=sheet, projection=projection)
        except S.CommandError as exc:
            raise HTTPException(400, str(exc)) from exc
        return Response(res["svg"], media_type="image/svg+xml")

    @app.get("/api/drawing_export")
    def drawing_export(format: str = "pdf", inline: bool = False):
        fmt = format.lower() if format.lower() in ("pdf", "dxf", "dwg", "svg") else "pdf"
        with _at_rest():
            tmp = _temp_path(f"{S.APP.active_doc.name}.{fmt}", f"drawing.{fmt}")
            try:
                S.call("export_drawing", {"path": str(tmp), "format": fmt}, "ui")
            except S.CommandError as exc:
                raise HTTPException(400, str(exc)) from exc
        return FileResponse(tmp, filename=tmp.name, content_disposition_type="inline" if inline else "attachment")

    @app.get("/api/image")
    def image(view: str = "isometric", width: int = 800, height: int = 600):
        res = S.get_view_image(view=view, width=width, height=height)
        return Response(base64.b64decode(res["png_base64"]), media_type="image/png")

    return app


def collab_changes(sent: dict[str, dict[str, str]], st: dict, reset: bool = False) -> dict:
    """What of the collaboration status `st` (GET /api/collab) differs from what this event stream sent before
    (`sent`, updated): {"documents": {document id: {changed fields only}}, "gone": [ids no longer open]}, with
    "reset": true and every field when `reset` (the stream's first event: the page replaces what it had)."""
    docs: dict[str, dict] = {}
    seen = set()
    for d in st.get("documents") or []:
        did = d.get("document_id")
        if not isinstance(did, str):
            continue
        seen.add(did)
        had = sent.setdefault(did, {})
        changed = {}
        for k, v in d.items():
            j = json.dumps(v, sort_keys=True, default=str)
            if reset or had.get(k) != j:
                changed[k] = v
                had[k] = j
        for k in [k for k in had if k not in d]:  # (a field that went: sent as null)
            changed[k] = None
            del had[k]
        if changed:
            docs[did] = changed
    gone = [did for did in list(sent) if did not in seen]
    for did in gone:
        del sent[did]
    return {"documents": docs, "gone": gone, **({"reset": True} if reset else {})}


def _presence_problem(args: dict, allowed: dict[str, type]) -> str | None:
    """What is wrong with presence `args` (None: nothing). Checked before the call; the message is built from
    the allowed names and types only, never from what the client sent."""
    if any(k not in allowed for k in args):
        return f"collab_presence takes only {', '.join(allowed)}"
    for name, kind in allowed.items():
        v = args.get(name)
        if v is not None and not isinstance(v, kind):
            return f"collab_presence: {name} must be a {kind.__name__}"
    return None


_SAFE_CHARS = re.compile(r"[^\w .()+-]")  # letters and digits of any script survive


def _temp_path(filename: str, fallback: str) -> Path:
    """A path for `filename` in a new private temporary folder. Only the name's last part is kept and odd
    characters become "_", so a name sent by a client (or a document name) cannot point anywhere else."""
    name = _SAFE_CHARS.sub("_", os.path.basename(filename.replace("\\", "/"))).strip(" .") or fallback
    folder = os.path.realpath(tempfile.mkdtemp(prefix="openswx_"))
    full = os.path.normpath(os.path.join(folder, name[:180]))
    if not full.startswith(folder + os.sep):
        raise HTTPException(400, "bad file name")
    return Path(full)


def run(host: str = "127.0.0.1", port: int = 8765, mount_mcp: bool = True, log_level: str = "warning",
        token: str | None = "auto", view_token: str | None = None) -> None:
    import uvicorn
    uvicorn.run(create_app(mount_mcp, token=token, host=host, view_token=view_token), host=host, port=port, log_level=log_level)
