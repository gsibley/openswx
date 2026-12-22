# openswx

<!-- mcp-name: io.github.DukeOfCheese/openswx -->

**Open-source parametric CAD where your team and your AI agents work on the same part at the same time.
A familiar layout, a built-in MCP server so agents can design while you watch, and live collaboration: everyone's
edits, pointers and open features show up for the others as they happen.**

[![tests](https://github.com/DukeOfCheese/openswx/actions/workflows/test.yml/badge.svg)](https://github.com/DukeOfCheese/openswx/actions/workflows/test.yml)
[![licence: Apache-2.0](https://img.shields.io/badge/licence-Apache--2.0-blue.svg)](https://github.com/DukeOfCheese/openswx/blob/main/LICENSE)
![platforms](https://img.shields.io/badge/platforms-Windows%20%7C%20macOS%20%7C%20Linux-lightgrey)
![status: alpha](https://img.shields.io/badge/status-alpha-orange)

https://github.com/user-attachments/assets/68aa6fa0-0bcd-48a0-8974-c54b89322d02

<sub>37 s ([4K original](https://github.com/DukeOfCheese/openswx/blob/main/docs/media/demo.mp4)). Recorded in
openswx: Claude shares the part with the team through a local
[openswx-collab](https://github.com/DukeOfCheese/openswx-collab) server, then builds it while two teammates
work in the same part from their own openswx: their pointers move over it, one fillets the boss and the other
has the boss open, which locks it. Every feature is a real command, Claude's through MCP (the same calls it
makes through Claude Code or any other MCP client) and the teammates' through their own openswx. The chat panel
illustrates the conversation and is replayed by a script
([`tools/demo/`](https://github.com/DukeOfCheese/openswx/blob/main/tools/demo)); the people are made-up demo
accounts. Claude is made by [Anthropic](https://www.anthropic.com/).</sub>

openswx is an alternate CAD program for engineers. Its screen is laid out the way many mechanical engineers
already know from SOLIDWORKS: a command bar across the top, a design tree on the left, a property panel for
the active command, the same mouse navigation and shortcuts. If you can model a part there, you can model one
here without retraining. Underneath, it is a different program, built on different foundations; the section
[How it differs from SOLIDWORKS](#how-it-differs-from-solidworks) lists what that means in practice.

Two things set it apart. **Agents are first-class users**: every command is also an MCP tool, so Claude or
any other MCP client builds the part in your open window while you watch. And **a part can be shared live**:
move it to the cloud (a small [openswx-collab](https://github.com/DukeOfCheese/openswx-collab) server you or
your team host) and several people open it at once, each in their own openswx, with agents working through
any of them. Each change reaches everyone as it is made. The **People** pane shows who is in the part, in
their pointer colour, with their role, the tool they are using and the features they have open, which are
locked for the others; click someone to follow their view. Undo takes back only your own changes, and the
history keeps every change with its author. See [Work together live](#work-together-live).

> **Not affiliated with Dassault Systèmes.** openswx is an independent open-source project. It is not
> affiliated with, endorsed by, sponsored by or connected to Dassault Systèmes or SOLIDWORKS Corporation.
> SOLIDWORKS is a registered trademark of Dassault Systèmes SolidWorks Corporation; Parasolid is a
> trademark of Siemens Industry Software; Claude is a trademark of Anthropic, which is not affiliated with
> openswx either. The names are used only to describe compatibility and the familiar layout. openswx is a clean-room implementation: it contains no SOLIDWORKS code, icons or artwork, and it
> does not need SOLIDWORKS installed to run or to open SOLIDWORKS files. See [NOTICE](https://github.com/DukeOfCheese/openswx/blob/main/NOTICE).

## Contents

- [What it does](#what-it-does)
- [Install](#install)
- [Your first part](#your-first-part)
- [Agents: how they get access](#agents-how-they-get-access)
- [Work together live](#work-together-live)
- [How it differs from SOLIDWORKS](#how-it-differs-from-solidworks)
- [Status and limitations](#status-and-limitations)
- [Contributing](#contributing)
- [Project layout](#project-layout)
- [Licence](#licence)

## What it does

- **Agents**: <!-- counts -->501 commands, 478 of them MCP tools ([full list](https://github.com/DukeOfCheese/openswx/blob/main/docs/commands.md))<!-- /counts -->,
  over stdio or streamable HTTP, shown live in the UI's Agent activity pane.
- **Live collaboration**: several people, and the agents working with them, in one part at once, on a server
  you host yourself ([openswx-collab](https://github.com/DukeOfCheese/openswx-collab)). Edits appear for
  everyone as they are made and others' pointers glide over the model. The People pane lists who is in the
  part with their colour, role (editor or viewer), current tool, the features they have open and whether
  they are idle; click someone to follow their view. An open sketch or feature is locked for the others, and
  undo takes back only your own changes. Edit history, named versions and restore; organisations, projects,
  invitations and roles in the Cloud on Home's file browser. See [Work together live](#work-together-live).
- **Parts**: constrained 2D and 3D sketches; extrude / revolve / sweep / loft (boss and cut, with the
  familiar end conditions), fillets and chamfers of every kind, shell, draft, rib, dome, wrap, Hole Wizard,
  threads, patterns (linear, circular, curve, sketch, table, fill), mirror, multibody tools, reference
  geometry. Full parametric rebuild, rollback bar, suppress, reorder, folders, undo / redo.
- **Design intent**: equations and global variables (`"D1@Sketch1" = "width"/2`), configurations, design
  tables, materials, custom properties.
- **Sheet metal, surfaces, weldments, mold tools**: flanges, hems, jogs, forming tools and flat patterns;
  the surface toolbox (extrude to boundary, knit, trim, thicken); structural members with cut lists;
  parting lines and tooling split.
- **Assemblies**: linked parts, standard / advanced / mechanical mates with DOF status, patterns, exploded
  views, motion studies, interference and clearance checks, a fastener library, pipe and cable routing.
- **Drawings**: sheets with model, projected, section, detail, auxiliary, broken and cropped views; smart
  dimensions, GD&T, hole tables, BOM and balloons; PDF / DXF / SVG export (DWG through the ODA converter).
- **Analysis**: static (on curvature-based tetrahedra), frequency, buckling, thermal, nonlinear, fatigue and
  drop studies; lattice-Boltzmann flow; plastics fill; 3-axis CAM with G-code; costing; inspection reports.
  Long solves run as background jobs.
- **Rendering**: real-time PBR, or path traced for soft shadows and reflections.
- **Review**: design review, requirements checked like tests, tolerance stack-up, design studies, document
  compare.
- **Files**: native `.oswprt` / `.oswasm` / `.oswdrw` (versioned JSON). Reads SOLIDWORKS `.sldprt` / `.sldasm` /
  `.slddrw` natively (tested on files saved by SOLIDWORKS 2025; see
  [Compatibility](#how-it-differs-from-solidworks)); clean-room Parasolid reader (`.x_t`, `.x_b`) and writer (`.x_t`); STEP and
  IGES in and out; STL, 3MF, glTF, BREP out; DXF in and out. Home is a file browser: the documents folder
  (and any folders added in Tools > User Settings) beside the Cloud, with folders, rename, move, delete (to the
  recycle bin) and Recent. A file you cannot write, or one saved by a newer openswx, opens view only.
- **Safety**: crash recovery copies, optional autosave of local parts, an application log, a per-user token and
  origin checks on the local server, and an optional folder that agents are confined to.

Geometry kernel: [OpenCASCADE](https://dev.opencascade.org/) through
[build123d](https://github.com/gumyr/build123d) and its nanocct bindings.

## Install

### Desktop app (Windows, macOS)

Installers are attached to each [release](https://github.com/DukeOfCheese/openswx/releases):

| | Installer | Portable |
|---|---|---|
| Windows 10/11 (x64) | `openswx-setup-<ver>.exe` | `openswx-<ver>-win64.zip` → `openswx.exe` |
| macOS (Apple silicon / Intel) | `openswx-<ver>-macos-<arch>.pkg` → `/Applications/openswx.app` and `openswx-cli` | `openswx-<ver>-macos-<arch>.zip` |

The builds are not code-signed yet. Windows SmartScreen asks for confirmation on first launch (*More info →
Run anyway*). On macOS, right-click `openswx.app` → *Open*, or run
`xattr -dr com.apple.quarantine /Applications/openswx.app`.

File types on Windows: the installer makes openswx's own files (`.oswprt`, `.oswasm`, `.oswdrw`) open in openswx
and offers openswx in *Open with* for STEP, IGES and Parasolid files. SOLIDWORKS files (`.sldprt`, `.sldasm`,
`.slddrw`) are added to *Open with* only if you tick that box in setup (it is unticked); openswx never becomes their
default program. Uninstalling removes every association openswx added. With the portable zip,
`openswx-cli register-file-types` does the same (add `--solidworks` for SOLIDWORKS files) and
`openswx-cli unregister-file-types` undoes it.

### From source (any platform, browser UI)

Python 3.12 or newer:

```bash
git clone https://github.com/DukeOfCheese/openswx.git
cd openswx
python -m venv .venv
.venv/bin/pip install -e .[dev]            # Windows: .venv\Scripts\pip install -e .[dev]
.venv/bin/python -m openswx serve --open   # prints the UI link and opens it; MCP is at /mcp
```

The server answers only this computer and asks for your token, a per-user secret kept in
`~/.openswx/token`. Open the UI through the link `serve` prints, which stores the token as a cookie.

To build the desktop app yourself: `pip install -e .[desktop]`, then `python packaging/build.py --zip`
(builds for the platform it runs on, into `dist/`).

## Your first part

**Extruded Boss/Base** → pick *Top Plane* → draw a rectangle (R) → **Exit Sketch** (top-right corner) → set
*Depth* → **OK**. Click a face → mini toolbar → *Sketch* to sketch on it. Double-click a dimension while
editing a sketch to change it.

## Agents: how they get access

Every action in openswx is a **command**: a typed Python function registered once and exposed in four ways
from the same list. Whatever the UI can do, an agent can do, and what it does appears live in the open
window.

| Route | For | Access control |
|---|---|---|
| MCP over HTTP, `http://127.0.0.1:8765/mcp` | agents that reach this computer over HTTP (Claude Code, Cursor) while the app or `openswx serve` runs | `Authorization: Bearer <token>`; local connections only unless started with `--allow-remote` |
| MCP over stdio, `openswx mcp` | chat apps that start local programs (Claude Desktop); with openswx open it relays to that window | relays with your token; on its own, the UI it starts is token-protected |
| REST, `POST /api/command` | scripts and other programs | same token as MCP over HTTP |
| Python, `openswx.api` | notebooks and scripts in the same process | none (your own process) |

**Claude Code** (HTTP, while openswx runs; the token stays the same between runs, so this is done once):

```bash
claude mcp add --transport http openswx http://127.0.0.1:8765/mcp \
  --header "Authorization: Bearer $(python -m openswx token)"
```

With the desktop app, Help > Agent (MCP) Setup shows the token and copies this command with it filled in; the
Windows installer can also add openswx to PATH, after which `openswx-cli token` works in place of `python -m openswx token`.

**Claude Desktop** (and other chat apps that start local MCP servers): add openswx to its config (Claude
Desktop: *Settings → Desktop App → Extensions → Manage → Edit Config*) and restart it. While openswx is open, `openswx mcp` relays to
the open window, so you watch the agent's edits live, and the parts it makes appear as document tabs. Without a window, it
starts its own copy, and the agent asks you whether to work in a window instead; if you open openswx later, the agent is
told and asks whether to move there (its `connect_window` tool). With several windows open, it asks which one.

```json
{ "mcpServers": { "openswx": { "command": "openswx-cli", "args": ["mcp"] } } }
```

`openswx-cli` is the desktop app's command-line program (on Windows give its full path: *Help → Agent (MCP)
Setup* shows the exact entry for your installation); from source use `"command": "python", "args": ["-m",
"openswx", "mcp"]`.

The chat app keeps `openswx mcp` running in the background for as long as it runs itself, often from when the
computer starts. While it does, the openswx icon sits in the system tray (Windows, Linux desktops); its menu opens
the live UI or quits openswx. From source the icon needs `pip install openswx[tray]`.

**Claude on the web (claude.ai)** cannot connect: its connectors call MCP servers from Anthropic's servers,
which cannot reach an app running on your computer. Use Claude Desktop or Claude Code.

**Python**:

```python
from openswx.api import Part

part = Part("Bracket")
part.sketch("Top").rectangle([0, 0], [80, 40]).circle([20, 20], 5).extrude(10)
part.fillet(2, part.edges(type="circle"))
print(part.volume, part.mass)
part.save("bracket.oswprt"); part.export("bracket.step")
```

What an agent sees and can do:

- **Toolsets.** A connection starts with the `core` tools (under 50: part-modelling essentials) plus `batch`,
  `list_toolsets` and `enable_toolset`. `enable_toolset("assembly")` adds an area (sketch, features, surfaces,
  sheet_metal, weldments, document, assembly, drawing, simulation, manufacturing, ecosystem, collab, plugins);
  `--toolsets core,drawing`, `--toolsets all` or `OPENSWX_TOOLSETS` sets the starting list.
- **Atomic batches.** `batch` runs several commands in one call: if one fails, every open document goes back
  to how it was; if all succeed, the batch is a single Undo step.
- **Stable references.** `get_topology` gives every face and edge an id and a persistent name that survives
  later edits, so an agent can select geometry reliably.
- **Pointing at things.** Circle a spot on the model (M) and write what to change there; `list_marks` gives the
  agent your note, the faces and edges in the loop and a picture of it, and `resolve_mark` ticks it off.
- **Starting from a photo.** Put a photo or a scanned drawing on a plane (Insert > Reference Photos), set its size from
  one real length, and sketch over it. The agent sees it too (`list_reference_photos`), with how its pixels map to
  the plane, so you can ask for a part modelled from a picture.
- **Seeing the model.** `get_view_image` returns a picture; `get_mass_properties` and the `openswx://model`
  and `openswx://feature/{name}` resources return numbers and the feature tree.
- **Tool hints.** Each tool carries MCP annotations (read-only, destructive) so clients can ask before
  saving over or deleting something.
- **Limits you can set.** `--workspace DIR` (or `OPENSWX_WORKSPACE`) confines agents' file reads and writes to
  one folder (the Home file browser's Local files and Sync issue files included). `--share` prints a separate view-only link for people watching. The rules are in
  [`openswx/server/security.py`](https://github.com/DukeOfCheese/openswx/blob/main/openswx/server/security.py).
- **Your own tools.** A Python package can add commands and file formats through the `openswx.plugins` entry
  point: commands become MCP tools in the `plugins` toolset, and a format opens and exports everywhere the built-in
  ones do ([`docs/plugins.md`](https://github.com/DukeOfCheese/openswx/blob/main/docs/plugins.md), [`openswx/system/plugins.py`](https://github.com/DukeOfCheese/openswx/blob/main/openswx/system/plugins.py),
  example: [`examples/openswx-gears/`](https://github.com/DukeOfCheese/openswx/tree/main/examples/openswx-gears)).

Try: *"Make a 120×60×10 mm mounting plate with four Ø8 holes 12 mm from the edges and a Ø36 boss with a
counterbored hole, fillet the corners R6, material 6061."* [`tools/agent_demo.py`](https://github.com/DukeOfCheese/openswx/blob/main/tools/agent_demo.py) is a
scripted agent that does exactly that. Every command and its arguments: [`docs/commands.md`](https://github.com/DukeOfCheese/openswx/blob/main/docs/commands.md).

## Work together live

Several people can edit the same part at the same time. It is built into the desktop app (from source:
`pip install openswx[collab]`) and is off until you sign in to a server.

1. Run an [openswx-collab](https://github.com/DukeOfCheese/openswx-collab) server 0.3 or later (the Rust
   server: one program, `openswx-collab-server`; a 0.2 server works without libraries and project copies), or use
   one your team runs. This openswx speaks collaboration
   protocol 2 and names an older (0.1.x) server as too old. The server is small (it never runs a geometry
   kernel: each person's openswx applies the edits locally) and stores everything in SQLite or PostgreSQL, with
   files in a folder or an S3 bucket. The first account on a server is its admin; others join by invitation.
2. In openswx, click **Cloud** in Home's file browser and sign in with the server's address (email and password,
   Google or GitHub). Your organisations, projects, folders and parts are listed there beside your Local folders,
   with each part's sync state and who is in it right now.
3. **New Part** in a project or folder, drag a local part, assembly or a whole folder onto a cloud folder (it
   moves into the Cloud), or **Collaborate → Move to Cloud** on a part or assembly you have open. Everyone in the
   project can open it, at any time. A part moved in goes to the Cloud first and its local file to the recycle
   bin only once the server has it; if local assemblies use it, openswx lists them and offers to copy it
   instead. Dragging a cloud part, assembly or folder onto a Local folder copies it to this computer and leaves
   the cloud one alone.

Folders in the Cloud are shared with everyone in the project: making, renaming and moving them needs the editor
role, and deleting a cloud folder deletes everything in it, for everyone, after a confirmation that says how many
parts go. Each cloud part shows its sync state in the browser and, when open, in the status bar: **Up to date**,
**3 waiting**, **Offline, 3 waiting**, **Not on this computer** (never opened here, so it opens only online),
**View only**, **Sync issue** or **Out of date**.

**Sync issues**, in the browser's tree with a count, lists everything about your cloud parts that needs you: a
change the server refused (with who changed it first), changes held on this computer, a kept copy, a move into
the Cloud that did not finish. **Open** shows your version, **Apply again** makes your refused edit again on top
of the part as it is now (one change, judged by the server like any other, and one Undo step), and **Dismiss**
removes the entry (the kept copy file stays unless you ask for it to go). The list belongs to the account you are
signed in with: someone else signing in on the same computer does not see or apply yours.

A part you can only look at opens **view only**, with a banner saying why: you are a viewer in the project, the
part was made with a newer openswx, changes are held from another account, or (for a local file) the file is read
only on this computer. The edit tools are hidden or switched off; viewing, measuring, section views, exports and
Save a Copy still work. When an editor with a newer openswx opens a cloud part saved in an older part format, the
part moves to the newer format for everyone; anyone still on an older openswx then sees it view only until they
update, and changes they had waiting on it are kept as a copy in the old format, with a Sync issue.

While you work, each change reaches the others as it is made and their pointers glide over the model with a
name bubble. The **People** pane in the Task Pane on the right (its tab shows how many are in the part) lists
everyone, with what each is editing; click someone to follow their view. A sketch or feature someone has open is locked for everyone else, and Undo takes back only your
own changes. **Collaborate → History** lists every change with its author; name a version, restore one, or take
back one change.

Your edits never wait for the server. If someone changed the same thing first, yours is undone a moment later
and a toast says who. A cloud part you have opened on this computer before also opens and edits **offline**:
the People pane says how many changes wait ("Offline: 3 changes waiting"), they are kept on disk (closing
openswx, or a crash, loses none), and they go in when the connection is back. If the server refuses changes you
made offline, the part as you had it is kept as a file in `Documents/openswx/Sync copies`, named
`<part> (your edits, <date> <time>).oswprt`, and the toast opens it. A feature you made offline whose name
someone took meanwhile gets the next free name, and two people drawing in one sketch at once get distinct
labels (`P4`, `Line3`, `D2`). Cloud parts and kept copies are in part format 2, which openswx 0.5 and earlier
cannot open.

**Assemblies** live in the Cloud too. A cloud assembly opens from the Cloud like a part and is edited live by
everyone in the project, offline too once it has been opened on this computer. Each component is pinned to a
state of a cloud part or subassembly of the same organisation, so someone editing a part never moves anything in
your assembly: when a part moves on, its components are marked and a banner says how many parts have newer
changes. **Review** shows what each would change (who changed it, and which mates would fail) and **Update**
re-pins the components for everyone as one change, which Undo takes back. **Insert Component** offers the
organisation's parts and assemblies; the parts an assembly uses are kept on this computer (Tools > User Settings,
"Space for parts of cloud assemblies"), and one that is not here yet, or that you cannot open, is shown as a
placeholder. A local part goes into a cloud assembly once it is moved to the Cloud. **Edit Part** in context
works on a cloud part too: when you return to the assembly, the components you edited are re-pinned to your
last edit. In the Cloud on Home, **New Assembly** makes an assembly in the folder you are in, assemblies show
beside parts, and a part or assembly that others use cannot be deleted (the message names where it is used).

A **local assembly moves in** with everything it uses: drag its `.oswasm` (or a folder holding some) onto a cloud
folder. **Move to the Cloud** first lists each part and subassembly that will go, once however many components use
it, and where: the cloud folders keep the local layout. A part an earlier move or copy already put in the Cloud
is reused at its latest state rather than made again (if its file changed since it was copied, **Changed since
copied** asks which to keep), and a part whose file is gone, or one imported from STEP, is made from the copy the
assembly keeps. Unsaved changes are saved first, the local files go to the recycle bin only once the server has
the whole assembly, and an open assembly reopens as the cloud one. **Collaborate → Move to Cloud** on an open
assembly copies it into the Cloud as it is on screen and leaves every local file alone. A cloud assembly dragged
onto a Local folder is copied into a new folder, one file for each part and subassembly, and opens as a local
assembly (offline too, from what is kept on this computer).

Roles decide who can do what: an organisation has owners, admins and members, and each project gives people
the role of owner, editor or viewer (a viewer follows along but cannot change the part). Invitations go by
email or by a code.

Agents take part too. An agent connected to your openswx edits the cloud part you have open the way you do,
so its changes reach everyone live, and the `collab` toolset gives it the same commands as the menus: open
cloud parts and assemblies, see who is in them, read the history, name versions, make cloud assemblies and
take their parts' newer changes (`collab_new_assembly`, `collab_insertable`, `collab_fetch_state`,
`insert_component(document_id=...)`, `collab_updates`, `collab_update`, `collab_apply_repins`), and work through
Sync issues (`collab_issues`, `collab_issue_apply`). The file browser's
operations are the `files_*` tools (`files_list`, `files_move`, `files_copy`, `files_delete`, ...).

## How it differs from SOLIDWORKS

openswx is alternate CAD software, not a copy. It borrows the layout because engineers already know it;
everything else is its own. If you are coming from SOLIDWORKS, these are the differences that matter.

**Different by design**

| | SOLIDWORKS | openswx |
|---|---|---|
| Licence and cost | commercial, per seat | open source (Apache-2.0), free |
| Platforms | Windows | Windows, macOS, Linux; desktop app or any browser |
| Geometry kernel | Parasolid | OpenCASCADE. Fillets, shells and boolean edge cases can resolve differently, and very small or tangent features may fail where Parasolid succeeds (or the other way round) |
| Native files | binary `.sldprt` / `.sldasm` / `.slddrw` | versioned JSON `.oswprt` / `.oswasm` / `.oswdrw` that hold the commands that built the model. Diffable in Git; `openswx script` prints a part as a script and `openswx diff` compares two |
| Automation | COM API, VBA / VSTA macros, add-ins | every command is an MCP tool, a REST call and a Python call; macros record commands; plugins are ordinary Python packages |
| AI agents | none built in | MCP server built in, with toolsets, atomic batches and persistent face and edge names |
| Headless use | needs the full application | `openswx convert`, `render`, `massprops`, `check`, `drawing`, `script` and `diff` run without a window, for example in CI |
| Requirements | not part of the model | requirements live in the document and are checked like tests (`openswx check` exits non-zero on failure) |
| Collaboration | PDM server, check-in / check-out | live: several people edit one part at once through a self-hosted [openswx-collab](https://github.com/DukeOfCheese/openswx-collab) server, with feature locks, history and named versions. Also a local vault with check-in / check-out and a view-only share link |
| Rendering | PhotoView 360 / Visualize | in the browser: real-time PBR, or path traced on the GPU |

**Compatibility with SOLIDWORKS files**

- `.sldprt`, `.sldasm` and `.slddrw` open without SOLIDWORKS installed. openswx reads the stored body and, where
  it can decode it, the feature history, and rebuilds that history to check it against the stored body. In the
  survey of 2026-11-23, 584 of the 841 sample parts that ship with SOLIDWORKS 2025 rebuilt exactly (352 fully
  parametric). Parts whose features are not decoded yet (many sweeps, lofts, sheet-metal and surface features)
  open as an imported solid that you can still measure, mate, draw and add features to.
- **Tested on SOLIDWORKS 2025 files only.** Every part in that survey was saved by SOLIDWORKS 2025. Files saved
  by other releases, 2026 included, have not been tested: their feature history may not rebuild (they then open
  as an imported solid), and they may not open at all. If one doesn't open as you expect, please
  [report it](https://github.com/DukeOfCheese/openswx/issues/new/choose).
- SOLIDWORKS files are **read-only**. Save as openswx files, or exchange through STEP, Parasolid `.x_t` or IGES.
- Equations, end conditions (by name or by `swEndConditions_e` number) and dimension names (`D1@Sketch1`) use
  the same syntax, so existing design intent carries over.

**Not the same yet (see [Status](#status-and-limitations))**

- Simulation: every structural and thermal study (static, frequency, buckling, thermal, nonlinear, drop,
  harmonic and step response; bonded assemblies, contact, springs and bolts) meshes with curvature-based
  quadratic tetrahedra when the optional mesher is installed (`pip install openswx[mesh]`; included in the
  Windows and macOS installers): peak stresses at holes and fillets within a few percent of
  closed-form results. Without it the finite-cell voxel mesh is used, whose stresses at curved boundaries are
  approximate. Flow is lattice-Boltzmann with a large-eddy turbulence model, without wall functions.
- CAM is 3-axis: roughing, flat floors and drilling, and 3D finishing with ball, bull-nose or flat mills; no
  4- or 5-axis.
- DWG needs the free ODA File Converter installed. Models are shared as a self-contained HTML viewer
  (eDrawings-style, opens in any browser) rather than in a separate viewer application.
- Toolbox and the Design Library are openswx's own, smaller sets (ISO metric and ANSI inch fasteners, pins
  and washers). The material library has about 100 common grades with typical handbook values; add your own
  as custom materials.
- Icons are original, and some commands sit in slightly different places.

## Status and limitations

openswx is **alpha**: usable for real parts, with rough edges. Save often (a recovery copy is kept, by default
every minute: Tools > User Settings changes it, and `OPENSWX_AUTOSAVE` sets the interval in seconds, or `off`), or turn on **Save local parts automatically**
in Tools > User Settings (off by default): a local part that has a file is then written a moment after each change
and when it closes, so closing it saves it even if you choose not to. Cloud parts save every change by themselves.

- **SOLIDWORKS feature history**: see the numbers above; tested on files saved by SOLIDWORKS 2025 only;
  `.sldprt` is read-only.
- **Simulation and CAM**: see the list above.
- **Builds** are not code-signed yet.
- CI runs the test suite on Linux, Windows and macOS, and UI smoke tests in a headless browser.

Where things stand on one screen: [`docs/STATUS.md`](https://github.com/DukeOfCheese/openswx/blob/main/docs/STATUS.md). What is missing, with a spec for each
item: [`docs/GAPS.md`](https://github.com/DukeOfCheese/openswx/blob/main/docs/GAPS.md). Release notes: [`CHANGELOG.md`](https://github.com/DukeOfCheese/openswx/blob/main/CHANGELOG.md).

## Contributing

Contributions from people and from coding agents are both welcome. Read
[`CONTRIBUTING.md`](https://github.com/DukeOfCheese/openswx/blob/main/CONTRIBUTING.md) first; above all, the **clean-room rule**: no SOLIDWORKS code, artwork or
sample files, ever. Bugs, SOLIDWORKS files that don't open correctly, and feature requests each have an issue
form that asks for exactly what is needed to act on them. Coding agents should also read
[`AGENTS.md`](https://github.com/DukeOfCheese/openswx/blob/main/AGENTS.md). Security problems: [`SECURITY.md`](https://github.com/DukeOfCheese/openswx/blob/main/SECURITY.md), never a public issue.

## Project layout

| | |
|---|---|
| `openswx/session.py` | the application object, the `@command` registry and dispatcher |
| `openswx/commands/` | the commands, by area |
| `openswx/core/document.py`, `assembly.py` | part and assembly models: rebuild, undo, save / load |
| `openswx/core/sketch.py`, `openswx/core/features/`, `geom.py`, `naming.py` | constraint solver, feature builders, references, persistent names |
| `openswx/drawing/` | drawings, sheets, annotations and PDF/DXF export |
| `openswx/analysis/` | FEA, CFD, tolerances, inspection and headless rendering |
| `openswx/manufacturing/` | CAM, plastics, piping, electrical routing and the ecosystem tools |
| `openswx/exchange/sldprt.py`, `sw_*.py`, `parasolid*.py` | SOLIDWORKS and Parasolid readers / writer (clean-room; notes in [`docs/re/`](https://github.com/DukeOfCheese/openswx/blob/main/docs/re/README.md)) |
| `openswx/system/` | settings, recovery, undo storage, jobs, cache and plugins |
| `openswx/server/web_server.py`, `mcp_server.py`, `security.py` | REST + live-update server, MCP server, access rules |
| `openswx/shell/` | CLI and desktop entry points |
| `openswx/web/` | the UI (three.js) |
| `tools/` | command reference generator, conformance cases, benchmarks, SOLIDWORKS survey |
| `tests/` | the test suite (`python -m pytest`) |

How those pieces fit together — the command lifecycle from UI or MCP to rebuild, mesh and SSE, plus jobs,
undo, persistence, MCP and collaboration — is in [`docs/ARCHITECTURE.md`](https://github.com/DukeOfCheese/openswx/blob/main/docs/ARCHITECTURE.md).

## Licence

Apache License 2.0: see [`LICENSE`](https://github.com/DukeOfCheese/openswx/blob/main/LICENSE). Third-party components and their licences: [`NOTICE`](https://github.com/DukeOfCheese/openswx/blob/main/NOTICE).
