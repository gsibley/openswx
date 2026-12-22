// openswx UI controller: the App class core (the command API, refresh loop and sketch loading) and the
// bootstrap that installs the mixins in ./mixins. Each mixin owns one part of the window.

import { Viewport, decodeMeshBinary } from "./viewport.js";
import { PropertyManager, UNITS, el, escapeHtml } from "./propman.js";
import { Sketcher } from "./sketcher.js";
import { DrawingEditor } from "./drawing.js";
import { installMore } from "./more.js";
import { installMfg } from "./mfg.js";
import { installHome } from "./home.js";
import { installBrowser } from "./files.js";
import { installCollab } from "./collab.js";
import { installAsmCloud } from "./asmcloud.js";
import { installBuild } from "./build.js";
import { installMarks } from "./marks.js";
import { installPhotos } from "./photos.js";
import { installUi } from "./mixins/ui.js";
import { installTree } from "./mixins/tree.js";
import { installSketchPm } from "./mixins/sketch-pm.js";
import { installInput } from "./mixins/input.js";
import { installFeatures } from "./mixins/features.js";
import { installPanels } from "./mixins/panels.js";
import { installFiles } from "./mixins/files.js";
import { installSettings } from "./mixins/settings.js";
import { installDocTabs } from "./mixins/doctabs.js";
import { JOB_CANCEL_NOTE, JOB_TOAST_DELAY, LONG_JOBS } from "./lib/constants.js";
import { $ } from "./lib/dom.js";

class App {
  constructor() {
    this.graphics = $("#graphics");
    this.vp = new Viewport($("#view"), $("#overlay"), $("#triad"));
    this.overlayDims = el("div", ""); this.overlayDims.style.cssText = "position:absolute;inset:0;pointer-events:none"; $("#overlay").append(this.overlayDims);
    this.overlayLabels = el("div", ""); this.overlayLabels.style.cssText = "position:absolute;inset:0;pointer-events:none"; $("#overlay").append(this.overlayLabels);
    this.pm = new PropertyManager($("#pm"));
    this.sk = new Sketcher(this);
    this.dwg = new DrawingEditor(this);
    this.selection = []; this.selDims = new Set(); this.version = -1; this.model = null; this.mesh = null;
    this.showRelations = true; this.polygonSides = 6; this.tab = "Features"; this.expanded = new Set(); this.activity = [];
    this.filter = null; this.lastMouse = { x: 0, y: 0 }; this.hiddenComps = new Set(); this.skFilletR = 5; this.skChamferD = 5;
    this.status = { coords: (uv) => { $("#sb-coords").textContent = uv ? `${uv[0].toFixed(2)}mm  ${uv[1].toFixed(2)}mm  0mm` : ""; } };
    this.vp.frameHooks.push(() => this.renderPlaneLabels());
    this.overlayHandle = el("div", ""); this.overlayHandle.style.cssText = "position:absolute;inset:0;pointer-events:none"; $("#overlay").append(this.overlayHandle);
    this.vp.frameHooks.push(() => this.renderHandle());
    this.buildMenus(); this.buildQuickAccess(); this.buildHeadsUp(); this.buildLeftTabs(); this.buildTaskPane(); this.buildDocTabs();
    this.bindViewport(); this.bindKeys(); this.bindSearch(); this.bindFileInput();
    this.renderCommandManager(); this.renderConfirm();
    this.initCollab();
    this.connect();
    this.loadUserSettings();
    this.homeStart();
    this.checkRecovery();
    // a failure nothing else showed: run() has said its own by the time it throws, a fault in the page has not
    window.addEventListener("unhandledrejection", (e) => { if (this.unseen(e.reason)) this.toast(this.unseen(e.reason), "err"); });
    // leaving with unsaved changes asks first (the desktop window has its own check on close)
    window.addEventListener("beforeunload", (e) => { if (!this.desk && (this.docs?.documents || []).some((d) => d.dirty)) { e.preventDefault(); e.returnValue = ""; } });
  }

  // the words for an error nobody has been shown yet, or null (one from run(): its toast is up already)
  unseen(err) {
    if (err?.unseen) return err.message;
    return [TypeError, ReferenceError, RangeError, SyntaxError].some((k) => err instanceof k) ? `Something went wrong in openswx: ${err.message}` : null;
  }

  // Document Recovery: autosaved copies left by a session that crashed or was killed
  async checkRecovery() {
    const r = await this.api("/api/command", { name: "list_recovered", args: {} }).catch(() => null);
    const list = r?.ok ? r.result.recovered : [];
    if (!list.length) return;
    const rows = list.map((d) => `<tr><td><input type="checkbox" class="rcv" value="${escapeHtml(d.id)}" checked></td><td><b>${escapeHtml(d.name)}</b></td><td>${escapeHtml(d.kind)}</td><td>${new Date(d.saved * 1000).toLocaleString()}</td><td>${escapeHtml(d.path || "(never saved)")}</td></tr>`).join("");
    this.modal("Document Recovery", `<p>openswx found autosaves from a previous session.</p>
      <table class="dw-bom"><tr><th></th><th>Document</th><th>Type</th><th>Autosaved</th><th>File</th></tr>${rows}</table>
      <p>OK opens checked documents and deletes unchecked autosaves. Save recovered documents to keep your changes.</p>
      <p>Cancel skips recovery and keeps all autosaves for later.</p>`, () => {
      const inputs = $("#modal-box").querySelectorAll(".rcv");
      const choices = new Map(Array.from(inputs, (c) => [c.value, c.checked]));
      // Let OK close the dialog immediately. The event stream refreshes the view after each restore.
      void this.applyRecovery(list, choices);
    }, "open");
  }

  async applyRecovery(list, choices) {
    const progress = el("div", "toast");
    $("#toasts").append(progress);
    const restore = list.filter((d) => choices.get(d.id) === true);
    const discard = list.filter((d) => choices.get(d.id) === false);
    try {
      // Finish the requested restores before deleting any unchecked copies.
      for (const d of [...restore, ...discard]) {
        const recover = choices.get(d.id);
        progress.textContent = recover ? `Recovering ${d.name}…` : `Discarding autosave for ${d.name}…`;
        const name = recover ? "recover_document" : "discard_recovered";
        const res = await this.api("/api/command", { name, args: { id: d.id } });
        if (!res.ok) throw new Error(res.error);
      }
    } catch (err) {
      this.toast(`${progress.textContent} ${err.message}`, "err");
    } finally {
      progress.remove();
    }
  }

  // What was asked for by a command, a preview or an upload always comes back as { ok, ... }: with no answer, or one
  // that cannot be read, ok is false and `error` says so, for whoever asked to show. Other requests throw.
  async api(path, body) {
    let error;
    try {
      const r = await fetch(path, body ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : {});
      error = `openswx could not answer that (error ${r.status}). Details are in the log.`;
      return await r.json();
    } catch (err) {
      console.error(path, body?.name || "", err);
      error ||= "openswx is not answering. Check that it is still running, then try again.";
      if (["/api/command", "/api/preview", "/api/upload"].includes(path)) return { ok: false, error };
      throw Object.assign(new Error(error), { unseen: true });
    }
  }

  // The mesh travels as one binary document (/api/mesh.bin): the big number arrays are typed-array buffers, so
  // they skip JSON's text on the wire and its parsing here. An older server, or a document this build cannot
  // read, falls back to the JSON route, which stays unchanged.
  async fetchMesh() {
    try {
      const r = await fetch("/api/mesh.bin");
      if (!r.ok) throw new Error(`${r.status} ${r.statusText}`);
      const mesh = decodeMeshBinary(await r.arrayBuffer());
      if (!mesh || !Array.isArray(mesh.faces)) throw new Error("no faces in the document");
      return mesh;
    } catch (err) {
      console.warn("binary mesh unavailable, using JSON:", err);
      return this.api("/api/mesh");
    }
  }

  // Sketch items go to commands by label (Line3, P4, D1; "Sketch1/Line3"), never by their long ids
  // (<user>.<client>.<n>): what a person sees, and what a recorded macro replays in another part, where the ids
  // differ. Every command takes a label or an id, and what it stores is resolved to ids. A label two items of a
  // sketch share (a clash not yet relabelled) keeps the id. Face and edge names are not sketch items: untouched.
  byLabel(args) {
    const names = new Map(), count = new Map(); // id -> [sketch, label]; sketch + label -> how many items have it
    const add = (sketch, id, label) => {
      if (typeof id !== "string" || typeof label !== "string" || !label || label === id || names.has(id)) return;
      names.set(id, [sketch, label]);
      const k = `${sketch}\u0000${label}`; count.set(k, (count.get(k) || 0) + 1);
    };
    const D = this.sk?.active ? this.sk.detail?.sketch : null;
    if (D) {
      const s = this.sk.name;
      for (const [id, l] of Object.entries(D.point_labels || {})) add(s, id, l);
      for (const [id, e] of Object.entries(D.entities || {})) add(s, id, e?.label);
      for (const c of [...(D.relations || []), ...(D.dimensions || [])]) add(s, c?.id, c?.label);
    }
    for (const o of this.vp?.sketchEnts || []) add(o.userData?.sketch, o.userData?.id, o.userData?.label);
    if (!names.size) return args;
    const one = (id) => { const n = names.get(id); return n && count.get(`${n[0]}\u0000${n[1]}`) === 1 ? n : null; };
    const fix = (v, depth) => {
      if (typeof v === "string") {
        const n = one(v); if (n) return n[1];
        const i = v.indexOf("/"), m = i > 0 ? one(v.slice(i + 1)) : null;
        return m && m[0] === v.slice(0, i) ? `${m[0]}/${m[1]}` : v;
      }
      if (depth > 8 || v === null || typeof v !== "object") return v;
      if (Array.isArray(v)) return v.map((x) => fix(x, depth + 1));
      return Object.fromEntries(Object.entries(v).map(([k, x]) => [k, fix(x, depth + 1)]));
    };
    return fix(args, 0);
  }

  // Long solves run as background jobs (start_job): a progress toast with Cancel, and the UI stays usable. A job that
  // is usually quick (most opens) shows its toast only after JOB_TOAST_DELAY, so it does not flash.
  async commandOrJob(name, args = {}) {
    args = this.byLabel(args);
    if (["open_part", "files_open", "open_component", "activate_document"].includes(name)) {
      args = { include_volume: false, ...args };
    }
    if (!LONG_JOBS.has(name)) return this.api("/api/command", { name, args });
    const started = await this.api("/api/command", { name: "start_job", args: { name, args } });
    if (!started.ok) return started;
    const id = started.result.id;
    const title = name === "open_part" && args.path ? `${LONG_JOBS.get(name)} ${String(args.path).split(/[\\/]/).pop()}` : LONG_JOBS.get(name);
    const t = el("div", "toast"); t.style.minWidth = "260px";
    t.innerHTML = `<div><b>${escapeHtml(title)}</b> <span class="jb-msg"></span></div>
      <div style="height:6px;background:#0002;border-radius:3px;margin:6px 0"><div class="jb-bar" style="height:6px;width:0;background:#2b7de9;border-radius:3px"></div></div>
      <button class="btn jb-cancel">Cancel</button>`;
    let cancelled = false;
    t.querySelector(".jb-cancel").onclick = () => {
      this.api("/api/command", { name: "cancel_job", args: { id } });
      cancelled = true; t.querySelector(".jb-msg").textContent = JOB_CANCEL_NOTE.get(name) || "cancelling...";
    };
    const t0 = performance.now(), delay = JOB_TOAST_DELAY.get(name) || 0;
    if (!delay) $("#toasts").append(t);
    try {
      for (let wait = 100; ; wait = Math.min(400, wait * 2)) {
        await new Promise((r) => setTimeout(r, wait));
        const st = await this.api("/api/command", { name: "job_status", args: { id } });
        if (!st.ok) return st;
        const j = st.result;
        if (j.state === "done") return { ok: true, result: j.result };
        if (j.state !== "running") return { ok: false, error: j.state === "cancelled" ? `${LONG_JOBS.get(name)} cancelled` : j.error };
        if (!t.isConnected && performance.now() - t0 >= delay) $("#toasts").append(t);
        t.querySelector(".jb-bar").style.width = `${Math.round((j.progress ?? 0) * 100)}%`;
        if (!cancelled) t.querySelector(".jb-msg").textContent = [j.message, `${Math.round(j.seconds)} s`].filter(Boolean).join(" · ");
      }
    } finally { t.remove(); }
  }

  async run(name, args = {}, { quiet = false } = {}) {
    const res = await this.commandOrJob(name, args);
    if (!res.ok) { if (!quiet) this.toast(res.error, "err"); throw new Error(res.error); }
    await this.refresh();
    return res;
  }

  connect() {
    $("#sb-agent").textContent = `MCP: ${location.origin}/mcp`;
    const es = new EventSource(`/api/events?page=${encodeURIComponent(this.cl.page)}`); // (the page: its collaboration locks)
    es.onmessage = (m) => {
      const d = JSON.parse(m.data);
      if (d.version !== this.version) {
        const agent = d.last && d.last.origin === "agent" && this.version >= 0;
        if (agent) this.onAgent(d.last);
        const done = this.refresh();
        if (agent) done.then(() => { if (!this.cl.follow) this.vp.followModel(); }); // (keep what it builds in view)
      }
      if (d.collab_status) this.collabMerge(d.collab, d.collab_status); // (peers, locks: only what changed)
      else if (d.collab !== undefined && d.collab !== this.cl.rev) this.refreshCollab();
    };
    es.onerror = () => { $("#sb-agent").textContent = "Disconnected - retrying..."; };
    es.onopen = () => { $("#sb-agent").textContent = `MCP: ${location.origin}/mcp`; };
  }

  // One refresh at a time: a command's own refresh and the event stream's for the same change used to fetch and
  // rebuild everything twice. Calls while one runs are merged into one more pass, and the mesh is fetched and
  // rebuilt only when the model's version has moved since it was last shown.
  refresh() {
    if (this.refreshing) { this.refreshAgain = true; return this.refreshing; }
    this.refreshing = (async () => {
      do { this.refreshAgain = false; await this.refreshOnce(); } while (this.refreshAgain);
    })().finally(() => { this.refreshing = null; });
    return this.refreshing;
  }

  async refreshOnce() {
    const st = await this.api("/api/state?include_volume=false");
    const meshFresh = this.mesh && st.version === this.meshVersion && this.model && this.model.name === st.model.name;
    const mesh = meshFresh ? this.mesh : await this.fetchMesh();
    const was = this.model?.name, now = st.documents.documents, other = this.version >= 0 && was !== st.model.name // (not the same one, renamed)
      && (now.length !== this.docs.documents.length || now.some((d) => d.name === was));
    // a panel or sketch open on the document before belongs to that one (checked before this.model changes)
    if (other) { if (this.pm.active) this.closePM(); if (this.sk.active) await this.exitSketch(true); }
    const first = this.version < 0 || (this.model && this.model.name !== st.model.name);
    this.version = st.version; this.model = st.model; this.docs = st.documents; this.mesh = mesh; this.meshVersion = st.version;
    if (UNITS.name !== (this.model.units || "mm")) { UNITS.set(this.model.units || "mm"); if (this.pm?.active) this.pm.render(); }
    if (this.sk.active && !this.model.features.some((f) => f.name === this.sk.name)) this.exitSketch(true);
    if (first) { // another document: its own selection and display state
      this.selection = []; this.vp.setSelection([]); this.sk.showDims = null;
      this.hiddenComps.clear(); this.vp.hiddenComponents = new Set();
    }
    if (!meshFresh) this.vp.setMesh(mesh); // (unchanged geometry: the scene, its colours and selection stay as they are)
    if ((this.model.kind || "part") === "assembly" && (this.model.display_state || null) !== (this.shownDisplayState ?? null)) {
      this.shownDisplayState = this.model.display_state || null; // a display state was activated: show what it shows
      this.hiddenComps = new Set(this.model.hidden_components || []); this.vp.setHiddenComponents([...this.hiddenComps]);
    }
    this.afterRefreshMore();
    if (this.sk.active) await this.loadSketch();
    if (this.sk.showDims) await this.showFeatureDims(this.sk.showDims.feature, true);
    if (this.measureOpen) this.updateMeasure();
    if (this.lastKind !== (this.model.kind || "part")) { this.lastKind = this.model.kind || "part"; this.renderCommandManager(); }
    this.renderTree(); this.renderTitle(); this.renderStatus(); this.renderQuickAccessState(); this.renderTaskPane(); this.renderConfirm();
    this.homeCheck();
    this.syncNativeMenu(); // (the Window menu lists the open documents)
    if (this.model.drawing_document && this.openedDrawingDoc !== this.model.drawing_document) { // a .oswdrw was opened: show it
      this.openedDrawingDoc = this.model.drawing_document; this.dwg.open();
    } else if (this.model.show_drawing) this.dwg.open(); // a SOLIDWORKS drawing was opened
    // Fit before the first render so a tab switch does not draw the whole scene twice.
    if (first) { this.vp.resize(); this.vp.zoomFit(false); }
    this.renderViewOnly();
    this.collabApply();
    await this.loadPhotos();
    await this.loadMarks(); // (last: the page is up to date before this asks for more)
  }

  async loadSketch() {
    const res = await this.api("/api/command", { name: "get_feature", args: { name: this.sk.name } });
    if (!res.ok) return;
    const overlay = (this.mesh.sketches || []).find((s) => s.name === this.sk.name);
    this.sk.update(res.result, overlay);
    this.renderSketchPM();
  }

  onAgent(entry) {
    this.homeHide(); // (an agent at work: show what it does)
    const tab = document.querySelector('.tp-tab[data-pane="agent"]');
    const watching = !$("#taskpane").classList.contains("collapsed") && tab?.classList.contains("active");
    if (watching) return; // (the Agent activity pane is open and already lists it: no toast on top)
    const what = String(entry.command || "").replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase()); // sketch_circle -> Sketch circle
    const msg = entry.ok ? `<b>Agent</b>&ensp;${escapeHtml(what)}` : `<b>Agent</b>&ensp;${escapeHtml(what)} failed: ${escapeHtml(entry.message || "")}`;
    this.toast(msg, entry.ok ? "agent" : "err", { html: true });
    if (tab && !tab.querySelector(".dot")) tab.append(el("span", "dot")); // (unread, until the pane is opened)
  }

  get desk() { return window.pywebview?.api; } // present when running as the desktop app (openswx.exe)
}

// install each mixin on the App class, then the ones that add menus, manufacturing, Home and collaboration
installUi(App);
installTree(App);
installSketchPm(App);
installInput(App);
installFeatures(App);
installPanels(App);
installFiles(App);
installSettings(App);
installDocTabs(App);
App.prototype.newPartChoosers = [];
installMore(App);
installMfg(App);
installHome(App);
installBrowser(App);
installCollab(App);
installAsmCloud(App);
installMarks(App);
installBuild(App);
installPhotos(App);
window.app = new App();
