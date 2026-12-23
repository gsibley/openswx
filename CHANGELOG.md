# Changelog

User-visible changes, newest first. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and versions follow [Semantic Versioning](https://semver.org/) (before 1.0, a minor version may change file
formats or commands; files are migrated automatically and the change is listed here).

## Unreleased

### Fixed

- Large embedded imports can mesh independent parts concurrently on first display.
- Reopening assemblies of embedded imports can reuse a validated display mesh from disk.
- Repeated parts share local display geometry across assembly placements.
- Opening the home page while the collaboration client is loading can no longer interrupt the first event stream.
- Assembly mass, centre of mass and inertia use each part’s density and assembled position, including in subassemblies.
- Opening a part for display and switching tabs skip uncached part volume calculations.
  Returning to an unchanged assembly reuses its display mesh. Mass Properties still gives exact values.
- Assembly volume leaves envelopes out, and assemblies follow a part edited in its own tab when it sits in a
  subassembly, also one that is not open.
- Interference, clearance and studies use the assembled position, also in an exploded view, and leave envelopes out.
- Study results are only shown for the model that was solved, and mesh convergence refuses runs of different models.
  Editing a part while a study runs no longer mixes the two. Toolpaths, fill results and harness lengths no longer
  outlive the model they came from.
- The simulation report gives the right Poisson ratio, mass, materials and mesh.
- The design review reports faces without draft, and Compare notices changes in mass, material and assembly parts.
- Costing counts holes (also with a keyway or breaking out through an edge) and bends correctly, and uses the given
  price for printing.
- The BOM lists a replaced component as its new part, and drawings leave envelopes out of it.
- H7 limits are right for holes above 180 mm. Inspection reports work out the limits of the fit a hole note names,
  also for notes saved by earlier versions (above 500 mm, run DimXpert again).
- Tolerances, angles and hole callouts follow the drawing's units, and the Dimension Tolerances dialog shows and takes
  values in the document's units.
- Measure gives the square distance between parallel holes and the angle from the face. The viewer file measures in
  the unit it names.
- Large assemblies are much faster to open, mate, solve, move and undo.
- Interference checks skip components that are too far apart to touch.
- Selecting many faces in a large assembly is faster.
- The degrees of freedom shown for a mated component are right also when solving turned it by one or more full turns.
- A command is recorded in the document it changed, also when another client switches documents as it ends, and a command
  that worked is no longer reported as failed when it cannot be recorded in a macro or script.
- The page's state and downloads always describe one document at one moment, never an unconfirmed preview, and a change
  made while the page is being told of another is no longer missed.
- A preview while the last document closes no longer leaves a nameless document.
- A page that reconnects keeps its cloud locks for the full grace period.
- Cancelling a job as it finishes gives one clear outcome, and a failed job always shows its reason.
- Settings changed from two places at once are both kept. A settings file that is briefly locked or unreadable no longer
  resets your other settings, and a damaged one is kept under another name.
- Clearing recent files while one is being added keeps the list cleared.
- Undo data is no longer dropped while another snapshot of the same body is made.
- Autosave no longer overwrites a newer save, and writes your edits also on drives that report a different file time at
  every look. Recovery copies are tried again after a failed write, and none are left after a normal exit.
- Double-clicking New Part, New Assembly, a recent file or a cloud part makes or opens one document. Asking for a sketch
  or sending a mark twice makes only one.
- Switching documents, or leaving a sketch, while a feature, its dimensions or a sketch loads no longer shows them on the
  wrong document or turns the view. Measure and the face-to-feature lookup ignore out-of-date answers.
- Home stays open when it is opened while the page is starting.

## 0.7.3 (2026-12-24)

Save As works again in the desktop app, which could not save a new document since 0.5.0. Open Part opens a part of an
assembly in its own tab.

### Added

- **Open Part** from an assembly: right-click a part in the tree, or a face or edge in the view, to open it in its
  own tab. A part with its own file opens that file, and the assembly shows your edits. A part stored only in the
  assembly opens as an independent "(copy)"; use Edit Part in context to change it in the assembly. For agents:
  `open_component`.

### Fixed

- The desktop app opens its Save As dialog again, so a new part or assembly can be saved. Since 0.5.0 it showed
  "not a valid file filter" instead, as did exporting 3MF and GLB and importing DXF/DWG.
- Closing a part's tab after saving it no longer puts the part back, in an open assembly, to how it was when the
  assembly was last saved.
- After a part is edited in its own tab, the assembly's mates and volume follow when you go back to it.
- Home stays open if you go back to it while a new cloud part or assembly is still opening.

## 0.7.2 (2026-12-23)

Fixes for the macOS desktop window, for assembly tools that ignored part of the selection, and for path-traced renders.

### Fixed

- On macOS the desktop window can call native menus and file dialogs, and signs in again if WebKit
  reloads the editor without its cookie.
- Component Pattern, Mirror Components, Explode Step and Smart Fasteners now use all highlighted
  components, including those selected by a face or edge in the view.
- Path tracing waits for the GPU between passes so the window stays responsive while finishing the image.
  Render Tools saves the resulting PNG through the desktop app's Save dialog.

## 0.7.1 (2026-12-23)

Point an agent at a spot on the model with Mark for Agent, get parts, print advice and assembly steps from Build it, and
sketch over a photo at real size. Many fixes for failures that lost work, changed the document or went unseen.

### Added

- **Mark for Agent.** Circle a spot on the model (M, the toolbar over the model, or Tools > Mark for Agent) and
  write what to change there. Marks show as numbered pins and in the Agent activity pane. An agent reads them with
  `list_marks` (your note, the faces and edges in the loop by persistent name, so they stay right after other edits,
  and a picture of the view with your loop on it) and answers with `resolve_mark`, which ticks the mark off with its
  reply. Marks are kept while the document is open and are not saved in the file.
- **Build it**, in the Task Pane (and Tools > Build it): the parts to make and to buy, which way up to 3D print each
  one and whether it fits your printer and needs supports, and the assembly one step at a time with the model showing
  what goes on. The order comes from the exploded view, or from the mates when there is none. Save Build Files writes
  a .3mf turned ready for the bed and a .step for each part, a parts list and the steps. For agents: `build_guide`
  and `build_files`.
- **Reference photos** (Insert > Reference Photos): put a photo or a scanned drawing on a plane, click two points on it
  and type how far apart they really are, and sketch over it at real size. Agents see the picture too, so you can ask
  for a part modelled from a photo: `add_reference_photo`, `edit_reference_photo`, `list_reference_photos` and
  `delete_reference_photo`. Photos are saved in the part, without the camera's data such as where they were taken.
- **Regions.** On a collaboration server that keeps organisations in several regions, openswx sends each
  organisation's requests to its own region, and `collab_create_org` takes `region` (the New Organisation dialog
  asks when there is more than one). The Team page shows an organisation's region. The sign-in token goes only to
  the server you signed in to and to the regions that server lists, over https. When one region cannot be reached,
  only its organisations are marked offline, and no part is treated as deleted until every region has been asked.
  An organisation whose region the server no longer lists keeps what is on this computer. A region that answers
  502, 503 or 504 counts as unreachable for listings and for opening a kept part. Errors name the region.
  `collab` needs websockets 13.1 or later.

### Fixed

- On Linux without GTK or Qt for Python, as in the packed Linux build, `openswx` opens in the default browser instead
  of ending with an error. Its tray icon, where the desktop shows one, opens the page again and quits openswx.
- The packed Linux build no longer passes its own library path to the browser and file manager it starts.
- Home stays open when you go back to it while a recent file is still opening.
- Dragging a file in Home no longer does nothing now and then: the list was drawn again, unchanged, just as the file
  was picked up.
- Document Recovery closes on OK and shows progress while opening autosaves. If a restore fails, the failed
  copy and any unchecked copies are kept for another attempt.
- Inserting a cloud part right after editing it no longer inserts it without your last edits: the insert waits for them
  to reach the server. When they cannot be sent (offline, say), it tells you instead of using the older state.
- Saving an assembly through a directory symlink keeps references to parts beside it relative to the
  assembly's actual folder, so they still resolve when the folder is moved.
- Selecting a component in the assembly tree highlights it in the view. Picking a face or edge highlights
  the same component and brings its tree row into view.
- Saving no longer risks the file you already had: a part, assembly or drawing is written beside it and put in its
  place when complete, so a full disk or a crash halfway leaves the old file whole.
- A name with a dot in it keeps it: "Bracket v1.5" and "Bracket v1.6" were both saved as `Bracket v1.oswprt`, the
  second over the first. The same for exports.
- An export that could not be written (a read-only or open file, a missing folder) says so. STL, BREP and glTF reported
  success.
- Move Face with a distance that takes the face past the far side, a pocket or a step is an error. It crashed openswx.
  A cylinder moved past its own axis is refused instead of giving a wrong body.
- `cam_generate` refuses a stock height, stepdown or tolerance that would take hours (metres typed for millimetres, say).
- A command that fails changes nothing: Redo still works, no Undo step that undoes nothing is left, the next feature is
  not numbered past the failed one, and a saved document is not marked as changed.
- Every failure is shown. A file that could not be written, a fault in openswx or a server that does not answer left the
  page silent.
- A double-click on OK in a panel or dialog does the thing once, not twice, and OK with a value that is not a number
  asks for one instead of using the value from before.
- Switching to another document closes the panel or sketch open on the one before. They stayed open and changed the
  wrong part.
- Mates, measuring and the exported viewer work on parts inside a subassembly of an imported assembly.
- Section View and Section Properties work on assemblies and parts of several bodies.
- Points, numbers and lists of the wrong shape are refused with what was expected, before anything runs.

## 0.7.0 (2026-12-22)

Cloud libraries shared across an organisation and copying a cloud project, partial open of SOLIDWORKS parts whose
history cannot be fully rebuilt, and a move to build123d 0.15. **Breaking:** openswx needs Python 3.12 or newer and
build123d 0.15 (reinstall in a fresh environment); libraries and project copies need openswx-collab server 0.3.

### Added

- Cloud libraries: a cloud project can be a library, which every member of its organisation can open and view.
  Each organisation has a Libraries place in Home's file browser; the new-project dialog can make a library, Make a
  library asks first (everyone in the organisation will see it), and Insert can pick parts from libraries. A
  library that other projects' assemblies use cannot become a plain project; openswx offers Make a copy instead.
- Make a copy of a cloud project: its folders and parts as they are now, in a new project you own. Components whose
  part is in a project you cannot open lose that part, and the copy says how many.
- Commands for agents and scripts: `collab_libraries`, `collab_set_library`, `collab_used_in` and
  `collab_copy_project`; `collab_create_project` takes `library`. An older server answers that it does not know them.

### Fixed

- openswx installs and starts again on a fresh install (`No module named 'OCP'`): build123d 0.15 replaced the OCP
  kernel bindings, and openswx now uses its replacement (see Changed).
- Cloud documents named like Windows devices (`con`, `NUL`, `COM1`, `LPT9` and so on) are now copied out and kept
  on this computer under safe names starting with an underscore.
- Home stays open when you reopen it while a file is opening, and New Assembly shows as disabled (not missing) in
  a cloud folder while you are offline.
- Closing a cloud part and opening it again quickly no longer drops the new connection or closes the part twice.
- Update marks on a cloud assembly's components stay correct when two components share a name.
- Edit Part in context: if the assembly was closed while you were editing, the part is pinned again when the
  assembly opens; a part you stop syncing is no longer followed by the assembly's components; it keeps working
  after the assembly's or the part's file is renamed and never returns to a different document that took the tab's
  name; and on a component pinned to something that is not a part it no longer leaves its tab open.
- Move to the Cloud: a damaged transfer record is ignored, a retry after two lost answers adopts the newest
  document, and a part's local file is kept when another program saved an assembly that uses it during the move.
  When not every assembly could be checked, the question names why (a folder that could not be read, or too many
  assemblies), and choosing Move anyway now moves the files instead of keeping them all; a file kept says which
  assembly saved during the move could not be read.

### Changed

- The collab extra now installs `openswx-collab-core` 0.3 (`>=0.3,<0.4`), released with openswx-collab server
  0.3.0. Libraries and copying a project need a 0.3 server; a 0.2 server still serves everything else.
- **Breaking: openswx now needs build123d 0.15 (OCCT bindings `nanocct`) and Python 3.12 or newer.** build123d 0.15
  dropped OCP (`cadquery-ocp`), so openswx now calls the OpenCASCADE kernel through `nanocct` (a shape from
  one cannot be passed to the other): reinstall openswx in a fresh environment. Plugins whose readers return a raw OCP
  `TopoDS_Shape` must return a build123d `Shape` or a `nanocct` `TopoDS_Shape` instead.
- The disk cache (SOLIDWORKS parts read and their rebuilt feature history) now keys on SHA-256, so it fills again
  once after you update; old entries are removed by the usual 1 GB limit.
- Home's "Partly on this computer" label no longer checks thousands of files for each assembly row, so drive
  listings are faster, and collaboration pauses less while cloud parts sync.
- **Say when a SOLIDWORKS part's feature history was not rebuilt, and why** (refs #24). In the app, the
  FeatureManager tree shows a notice with the reason above the part and marks the imported body, for as long as
  the part is open and after it is saved (the warning at open used to disappear after a few seconds). On the
  command line, `openswx convert`, `render`, `massprops`, `drawing` and `script` print the warning on stderr, and
  `openswx check` adds a `history` summary to its report; `openswx check --require-history` fails when the
  history was not rebuilt as editable features.
- Opening a SOLIDWORKS part with its history no longer throws the whole rebuilt history away when one feature
  cannot be rebuilt (partial open). The features before it stay editable and the stored body comes in as one
  imported feature, **Stored body (rest)**, for that feature and everything after it, so the part still opens
  exactly as saved. `open_part` says where the history stops and why in `feature_history.partial` (for example
  "Fillet (moSomethingNew_c) not supported"), and why other features were imported or left out in
  `feature_history.notes`; the part keeps both in `history_report`, also through a save. A feature that is not
  decoded and that no face of the stored body comes from is left out with a note, as long as the finished body
  still matches the stored one; when it does not, the part opens up to that feature instead (refs #24).
- Rebuilding a SOLIDWORKS part's feature history spends less time measuring candidate bodies (bounding boxes,
  volumes and stored face centres are computed once instead of repeatedly; about 12 % faster on a part with
  many sampled candidates). The rebuilt histories are unchanged.

## 0.6.0 (2026-12-15)

Cloud assemblies edited live with your project, Home as one file browser for local files and cloud parts, offline
editing of cloud parts, and agents that build multi-part designs as assemblies. Live collaboration now speaks
protocol 2 and needs openswx-collab server 0.2; openswx needs build123d 0.14.

### Added

- **Cloud assemblies.** An assembly can live in the Cloud and be edited live by everyone in its project, as a
  cloud part is. Each component is pinned to a state of a cloud part or subassembly of the same organisation, so
  someone editing a part never moves anything in an assembly until it is updated.
  - **Open and edit.** A cloud assembly opens from the Cloud in Home's file browser (or `collab_open`), and Open
    Subassembly in the tree opens a component's subassembly. The parts it uses are fetched once and kept on this
    computer (Tools > User Settings, `state_cache_mb`, "Space for parts of cloud assemblies", 1 GB by default),
    with "Loading parts N of M" while that runs. Components, mates and assembly features are edited by several
    people at once; a component someone drags is locked for the others while they drag it, and positions arrive
    as they were solved, so nothing is sent back. Undo takes back only your own changes; a change the server
    refuses is undone a moment later and becomes a Sync issue (Apply again makes it again on the assembly as it
    is now). Two people inserting the same part at once get distinct names (`Bracket-2`, `Bracket-3`), and a
    mate of the renamed one follows it.
  - **Offline.** An assembly opened on this computer before opens and edits offline, its parts from what is kept
    here; changes wait on disk and go when the server is back. A part that is not on this computer is shown as a
    placeholder ("Not on this computer") and fetched when the connection is back ("Partly on this computer");
    one you cannot open is "Not available", and a deleted one is shown as it was, marked.
  - **Updates.** When a part or subassembly an assembly uses moves on, its components are marked in the tree and
    a banner says how many parts have newer changes (at once when someone names a version; otherwise checked
    every few minutes and after each reconnect). **Review** shows, for each, the states it can go to (the latest
    and the latest named version), who changed it, its history, and which mates would fail; **Update** re-pins
    the chosen components for everyone as one change (undo takes it back, offline too), never moving a component
    back, and leaves failing mates in place. A viewer sees the banner without Review. Agents: `collab_updates`,
    `collab_update`.
  - **Insert from the Cloud.** Insert Component in a cloud assembly lists the parts and assemblies of its
    organisation (offline: those kept here), without those that would contain the assembly itself, and pins the
    new component to the latest state (agents: `collab_insertable`, `insert_component(document_id=..., seq=...,
    version=...)`, `replace_component(..., document_id=...)`, `collab_fetch_state` to use one inside a batch).
    Agents make a new cloud assembly with `collab_new_assembly`, and read another document's history with
    `collab_history(document_id=..., after=..., before=...)`. A local part cannot go into a cloud assembly (move
    it to the Cloud first), nor a cloud part into a local one.
  - **Move a local assembly in.** Dragging a local `.oswasm` onto a cloud folder (or Move to Cloud… on it) moves
    it into the Cloud with every part and subassembly it uses, each once, however many components use it. The
    cloud folders keep the local layout, and each component is pinned to the document its file became. A part
    whose file is gone, or one imported from STEP and kept only in the assembly, is made from the copy the
    assembly keeps. **Move to the Cloud** first lists what will go, where, and which documents are new; unsaved
    changes are saved first; the local files go to the recycle bin only once the server has the whole assembly,
    and an open assembly then reopens as the cloud one. Moving a folder moves its assemblies with it, each part
    once. A move that stops partway can be run again without making anything twice, and a failed one shows in
    Sync issues with what is in the Cloud and what was not sent. Agents: `files_move` (it always asks first:
    `confirm_assemblies`) and `files_copy` (every local file stays).
  - **Reuse of earlier moves and copies.** A part or assembly that an earlier move or copy already put in the
    Cloud is not made again: its components are pinned to that document's latest state (the list says so, as it
    may differ from the assembly's copy). A file changed since it was copied is asked about first, in **Changed
    since copied**: use the cloud part, or upload the file as a new part (agents: `changed_files`). An open
    assembly sent as it is on screen (Move to Cloud on it, or a copy of it with unsaved changes) is always made
    new, so what is on screen is never taken for an earlier copy of its file.
  - **Share an open assembly.** Collaborate › Move to Cloud (`collab_enable`) on an open local assembly copies it
    into a project as it is on screen, unsaved changes included, with the parts it uses. The open assembly
    becomes the cloud assembly; no local file is moved or changed.
  - **Copy a cloud assembly out.** Dragging a cloud assembly onto a Local folder (`files_copy`) saves it into a
    new folder named after it: the assembly as an `.oswasm` and one file for each part and subassembly state it
    pins, so the copy opens as a working local assembly. Offline it is made from what is kept on this computer;
    a part that is not here is listed as skipped and shows as a placeholder.
  - **Edit in context.** Edit Part in context on a cloud part opens the part in the assembly, and returning to
    the assembly re-pins the components you edited to the state your last edit made (once the server has
    answered every edit; one it refused is dropped and is the part's Sync issue). Closing the part's tab, or
    starting another Edit Part in context, returns the same way, and renaming either document keeps the session.
    A pin never moves back, so a component someone re-pinned meanwhile is left as it is, and one whose part was
    deleted or taken from you is not re-pinned (a notice says so). Agents: `edit_in_context`,
    `return_to_assembly`, `collab_apply_repins`.
  - **In the drive.** New Assembly in a cloud folder makes a cloud assembly there; assemblies are a kind in the
    Cloud listing, open from it and from Recent, and a viewer's assembly says "You can view this assembly. Ask a
    project owner for edit access." Deleting a part or assembly that assemblies use is refused, and the message
    lists the assemblies that use it (and says so when some are in projects you cannot open).
  - **When a part cannot be had.** A part the server keeps failing to send (tried 5 times, or an answer that can
    never be used) no longer holds the assembly's later changes: it shows "Not on this computer" and is fetched
    again when the connection comes back. Two components with the same name (a peer can write them, and so can a
    hand-edited local file) open with their own positions; mates naming that name show failing and are never
    solved, and commands that name it are refused rather than guessing. A `fixed` that is not true or false counts
    as not fixed and is kept as it came.
- View > Document Tabs shows or hides the tab strip over the 3D view; hidden, the view takes the space back. The
  choice is kept in User Settings (`show_document_tabs`), and the Window menu and Ctrl+Tab still switch documents.
- Windows desktop app: hovering the app's taskbar button shows one preview per open document, as SOLIDWORKS and
  Office do, and clicking one switches to that document (the thumbnail's close button closes it). User Settings
  `taskbar_previews` turns this off.

### Changed

- **Breaking: openswx now needs build123d 0.14 or later** (it was 0.13). Drawing views use build123d's new
  `drawing_view`, which replaces the deprecated `project_to_viewport`. Collinear outline edges that touch now
  come back as one line, so a view shows no break where, for example, an inclined face meets a flat one. A source
  install needs build123d updated with it; the packaged app needs no action.
- `collab_history` is refused inside a batch, for parts too (it asks the collaboration server, which a command
  inside a batch cannot wait for): call it on its own.

- **The synced drive: Home is a file browser.** Local files and cloud parts sit side by side in one browser:
  the documents folder (and folders added in Tools > User Settings, `local_roots`) as Local roots, and the
  Cloud as organisation › project › folders › parts, online and offline (the listing last seen). Folders can be
  made, renamed, moved and deleted in either root (Local deletes go to the recycle bin; deleting a cloud folder
  deletes everything in it for everyone in the project, after a confirmation that says how many parts go), with
  F2, Del, a context menu and drag and drop; Recent is a section of it. Agents get the same operations as the
  `files_*` commands (`files_roots`, `files_list`, `files_open`, `files_mkdir`, `files_rename`, `files_move`,
  `files_copy`, `files_delete`, `files_reveal`).
  - **Move in, copy out.** A local part or folder dragged onto the Cloud moves there: each part becomes a cloud
    part (an open one stays open as the cloud part) and its local file goes to the recycle bin only once the
    server has it. If local assemblies use a part, openswx lists them and offers to copy it instead. A cloud
    part or folder dragged onto a Local folder is copied to this computer and the cloud part stays. A move that
    stopped partway can be run again without making anything twice. A part that an assembly starts using while
    it is being moved (one saved meanwhile, or one open in openswx) keeps its local file, and the move says
    which assembly. With an agent workspace set, an agent's folder move leaves out a link inside the folder
    that leads to a file outside the workspace, and a `files_*` command without a workspace check is refused
    to agents rather than let through.
  - **Sync states.** Every cloud part shows its state in the browser and the open one in the status bar: Up to
    date, N waiting, Offline, N waiting, Not on this computer, View only, Sync issue or Out of date.
  - **Sync issues** lists everything that needs you: a change the server refused, changes held on this
    computer, a kept copy, a move into the Cloud that did not finish. Open shows your version, **Apply again**
    makes your refused edit again on top of the part as it is now (one undoable change, judged by the server
    like any other), and Dismiss removes the entry (`collab_issues`, `collab_issue_open`, `collab_issue_apply`,
    `collab_issue_dismiss`). Every refused change becomes an issue, online or offline.
  - **View-only mode.** A part you can only look at opens with a banner saying why ("You can view this part.
    Ask a project owner for edit access." for a viewer; "Made with a newer openswx: update to edit."; "Changes
    held from another account: Sync issues"; the server's own reason; or a local file that is read only on this
    computer), and the edit tools are hidden or switched off instead of edits being undone afterwards. Viewing,
    measuring, section views, exports and Save a Copy still work; agents get the same reason when an edit is
    refused (`get_model`'s `view_only`). An `.oswprt` / `.oswasm` saved by a newer openswx, which used to be
    refused, now opens this way and is never saved over. So does an assembly holding a part saved by a newer
    openswx (it failed to open before), and Save a Copy of a newer file writes it as it was when opened, even if
    the file changed on disk since. A macro's edits of a view-only document are refused like any other.
  - **Save local parts automatically** (Tools > User Settings, `autosave_local`, off by default): a local part
    that has a file is written a moment after each change and when it closes. Off, saving is as before. On, the
    question when closing such a part says that it is written either way (when the setting cannot be read at
    that moment, it says both cases rather than that the changes are lost); every part a command changed is
    written, not only the active one; a temp file left by a write that was cut short (openswx killed) goes once
    it is an hour old; quitting from the tray no longer waits for a command that never ends.
  - Local names that would not work on every system are refused when making or renaming a folder or file:
    the characters Windows refuses, its device names (CON, NUL, COM1...), a name ending in "." and a name
    starting with "." (the browser hides those). A rename or move no longer writes over a file that takes
    the chosen name at the same moment; renaming or moving a link leaves a document open through it where it is;
    a renamed file keeps its place in Recent.
  - A cloud part open here whose folder is deleted stays listed (as gone, to be opened) in the place above,
    online and offline; a part the server says is gone stays marked so offline too. A viewer's part with
    changes of yours waiting shows Sync issue whether it is open or not. A cloud rename always reaches the
    open part's tab, and Recent follows a part only on its own server.
  - The browser's context menu has **Move to…** (into another folder of the same root, or of the same cloud
    project), as dragging does. After a dialog closes, the list keeps the keyboard (F2, Del, arrows) without a
    click first; deleting a cloud folder says that it is counting what is in it (Del again says it is still
    counting, and does not ask twice); Move to… is shown disabled for a cloud part or folder reached outside its
    project (from Recent or Sync issues), and says when its list of folders was cut short;
    Enter in User Settings' folder path adds the folder instead of closing the dialog.
  - Moves and copies between Local and the Cloud: a cancelled move or copy stops between files and still says
    what it did (`cancelled: true`, the rest listed as skipped), even when the cancel comes after the last file,
    and leaves local folders it did not get to, or that were empty to begin with, where they are;
    an open part moved in keeps its local file when that file was rewritten or opened again meanwhile; a part
    copied out never writes over a file that takes its name at the same moment. The move records
    (transfers.json) are locked against a second openswx process (on Windows a lock file still being deleted is
    waited for, and one that cannot be removed after the write no longer fails it), a damaged one is set aside as
    `transfers.json.corrupt-<time>` instead of being written over, and a retry of a move into a folder still
    finds the Cloud folder an earlier attempt made after many other moves. An open part moved in goes with its
    unsaved edits, and closing it with "Don't save" while it is being sent leaves them in the cloud part.
  - Sync issues: a refused change or kept copy older than 90 days goes by itself when the next issue is
    recorded (beyond 500 per server the oldest go, as before); none is recorded while signed out. Apply again
    no longer blames someone else when it is your imported body that is missing, and does nothing when the
    issue was applied or dismissed while its part was opening; Dismiss of held changes gives up nothing when,
    once the part is open, they are no longer held. A deleted part whose copy on this computer cannot be
    removed (a file in it held open) is kept as one copy with one Sync issue, not one more on every refresh.
  - **Cloud parts move to a newer part format by themselves.** When an editor opens a cloud part saved in an
    older part format (with no changes of theirs waiting on it), openswx updates it for everyone and the
    banner over the part says so (until closed with its x); anyone still on an older openswx sees it view only, and changes they had waiting on it are kept as
    a copy in the old format, with a Sync issue. A viewer never updates a part.
  - A part held because the server refused one of its imported bodies stays held after openswx restarts, until
    its changes are given up. Imported bodies a cloud part no longer uses are removed from the copy kept on
    this computer.
  - Behaviour that changes: a local file you cannot write opens view only, including a file whose POSIX mode is
    read only (0444) for you; with autosave on, closing a local part writes it, even when you choose "Don't
    save", and every unsaved local part that has a file is written a moment after the next change to any part,
    including one left unsaved before autosave was turned on; Sync issues belong to the account signed in, so another account on the same computer neither sees
    nor applies yours. Home's separate Local and Cloud tabs are gone. This needs openswx-collab server 0.2 (with
    folder delete and format upgrade).
- Live collaboration speaks protocol 2 and **needs openswx-collab server 0.2** (the Rust server); a 0.1.x server
  is named as too old, and openswx 0.5 or earlier cannot use a 0.2 server. An edit to a cloud part never waits for
  the server, and a change the server refuses is undone a moment later with a toast saying who changed it first.
- **Offline editing.** A cloud part opened on this computer before opens with the server out of reach (or after
  openswx was closed or crashed while offline), keeps every edit on disk, says how many wait ("Offline: 3 changes
  waiting"), and sends them when the connection is back, however often it drops meanwhile. Undo and redo work
  offline too. Home's Cloud tab shows the lists last seen; new cloud parts are made only while connected.
- **Kept copies.** When the server refuses changes you made offline or more than half a minute before (someone
  changed the same thing first), the part as you had it is saved as
  `Documents/openswx/Sync copies/<part> (your edits, <date> <time>).oswprt`, and the toast opens it. Changes held
  while a part is read-only for you can be given up the same way. A feature you made offline whose name someone
  took meanwhile is renamed to the next free name without a toast, and two people drawing in one sketch at once
  get distinct labels (`P4`, `Line3`, `D2`).
- History can take back one change from anyone (`collab_revert`). Imported bodies travel as blobs, uploaded once.

- Part files are format 2 (older parts are migrated when opened; earlier openswx versions cannot open parts saved
  by this one). A sketch keeps what you drew apart from what the solver made of it: points and radii stay as
  placed or drawn, and the solved geometry is stored beside them, so changing a dimension changes only that
  dimension, and dragging a point writes only the points and sizes connected to it (what moves with it), never the
  rest of the sketch. Deleting a relation or dimension leaves the geometry where it was shown. Every sketch point
  now carries its short label (`P4`).
- Sketch commands and MCP tools return sketch items by their short labels (`Line3`, `P4`, `R2`) and accept a label
  or an id. Axes and directions given as `Sketch1/Line3` are stored by the line's id, so they stay on the same
  line. A revolved surface about a line of another sketch no longer leaves out the profile's line of the same name.
  The window sends sketch items to commands by label too, so a macro recorded from it replays in another part.
- New ids are longer (`<user id>.<client id>.<n>`), and face and edge names built from sketch entities carry them:
  `get_topology` names such as `Boss-Extrude1:Sketch1.<id>` are longer than before (agents: use them as given;
  they stay the same when a sketch item is relabelled).
- Dialogs can be dragged by their title bar, so the Section View dialog (and any other) can be moved off the part.
  A dialog stays inside the window, reopens where you left it for the rest of the session, and goes back to the
  middle when you double-click its title (#50).
- Saving an assembly saves each of its parts to its own `.oswprt` file beside the `.oswasm` (or to the file the part
  already has), and the assembly refers to those files. Opening the assembly reads each part from its file, so
  changes saved to a part show in every assembly that uses it. The assembly still keeps a copy of each part, used when
  a part's file is missing (the open result lists them), and older assembly files open as before. Pack and Go points
  the packed assembly at the packed parts.
- Agents build multi-part designs as assemblies: the basic assembly tools (`new_assembly`, `insert_component`,
  `add_mate`, `move_component`, `activate_document`) are among the tools an agent sees first, and its instructions say
  to make one part per piece (each a document tab) and put them together in an assembly, instead of one part with
  several bodies.

- `openswx mcp` finds the open openswx window wherever its port is (before, only on 8765), so the agent works in it
  and the parts it makes appear as document tabs. With no window, or several, the agent is told to ask you which
  you want instead of working out of sight. When a window opens after the agent started, it is told and asks
  whether to move there with its new `connect_window` tool.

### Fixed

- Opening a cloud part or assembly again right after closing its tab opens it again. Before, it could do
  nothing, and the next command acted on another open document.
- Escape closes a dialog even when the focus is not in it yet (pressed at once, as after F2 in Home's file
  browser) or went to the page after a click on the dialog's text.
- With an agent workspace set, each command in an agent's `batch` is now kept inside the workspace as if it
  had been called on its own (before, a command in a batch could read or write files outside it).
- Opened SOLIDWORKS parts: a sketch now sits under the feature made from it in the FeatureManager and is hidden,
  as in SOLIDWORKS, also when that feature had to be read off the stored body instead of rebuilt (before, those
  sketches were separate items and all of them showed). Sketches nothing uses stay shown; the file's own
  hidden/shown state for each sketch is not decoded yet (#51).
- Each sketch row in the FeatureManager shows whether the sketch is shown or hidden (the hidden marker planes use)
  and has an eye at its end that toggles it. The context menu and toolbar say Show or Hide to match. A sketch under
  a feature can now be shown (before, Hide / Show had no effect on it); hiding it again returns it to the default
  (#51).
- Windows installer: openswx no longer touches SOLIDWORKS files unless you ask it to. 0.5.0 added openswx to the
  *Open with* entries of `.sldprt` and `.sldasm` without asking, after which assemblies could end up opening in
  openswx instead of SOLIDWORKS, and uninstalling did not undo it. SOLIDWORKS files are now a separate setup option,
  unticked by default, and even then openswx is only offered in *Open with*, never made the default. Installing this
  version over 0.5.0, or uninstalling, removes what 0.5.0 wrote and gives a SOLIDWORKS type whose default had become
  openswx back to SOLIDWORKS. `openswx-cli register-file-types` leaves SOLIDWORKS files alone unless given
  `--solidworks`, and `unregister-file-types` removes everything it can have added
  ([#49](https://github.com/DukeOfCheese/openswx/issues/49)).
- Windows: closing the app with its own close button could end in a crash ("Unhandled Exception:
  Python.Runtime.InternalPythonnetException ... InvalidAsynchronousStateException") instead of a clean exit.
- Closing the window while the splash screen was still showing printed an error.
- Opening files no longer fails silently (#54). A SOLIDWORKS file from which nothing could be opened used to
  report success while no document appeared; it is now an error that says why. A file that opens only in part
  shows a warning: a part whose feature history was not rebuilt (only its stored body opened), or an assembly
  with components left out (which ones, and how many). The warning is also in the command log.
- The progress toast now shows for every slow open, not only while a part's history is being rebuilt. Reading a
  part's stored body or an assembly's components (now named, "component N of M") kept the toast from asking
  how far the open had got, so it never appeared.
- Hide / Show of planes is a real toggle again: hiding the Front, Top and Right planes (or a plane feature) hides
  all of them, and they stay hidden through clicks on other planes, rebuilds, switching documents, and save and reopen.
  Before, a plane clicked in the FeatureManager tree stayed on screen however often it was hidden. Clicking a hidden
  plane still shows it while it is selected, as in SOLIDWORKS, without changing its stored state. Hidden planes,
  sketches and reference geometry are marked in the tree with a dimmed, struck-through icon. (issue 53)

## 0.5.0 (2026-11-29)

Document tabs over the 3D view, a progress bar while a SOLIDWORKS part's history is rebuilt, file formats from
plugins, a tray icon to quit the background MCP server, and more SOLIDWORKS parts opening with an editable
feature tree, sooner.

### Added

- **Document tabs** over the 3D view, where the document's name used to sit: one tab per open part or assembly,
  with its icon, its name and a dot for unsaved changes. Click a tab to switch to it, drag tabs to put them in
  another order, and close one with its × or a middle-click. **+** opens Home (New Part, New Assembly, Open,
  recent files). When there are more tabs than fit, they get narrower and then scroll. The keyboard works too:
  the arrow keys move along the tabs, Enter switches and Delete closes. The Window menu still lists the open
  documents.
- `openswx mcp`, which MCP clients such as Claude Desktop start in the background (often when the computer
  starts), now shows the openswx icon in the system tray while it runs, with the tooltip "openswx MCP server
  running" and a menu to open the live UI or **Quit openswx**. Before, it could only be ended from the Task
  Manager. Quitting keeps documents with unsaved changes for recovery at the next start. Windows and Linux
  desktops; it needs pystray and Pillow (in the desktop builds, or `pip install openswx[tray]`), and without
  them, without a desktop, or with `OPENSWX_TRAY=off` the server runs as before.
- Opening a SOLIDWORKS part whose feature history takes a while to rebuild (up to about two minutes) now shows
  its progress: a toast names the feature being rebuilt ("Boss-Extrude1, feature 3 of 12") with a progress
  bar, and the rest of the window stays usable meanwhile. **Cancel** stops the rebuild and opens the body stored
  in the file as an imported part instead. Opens that finish within a second show no toast. Agents see the same
  progress when they start `open_part` with `start_job`; `open_part` called directly returns what it did before.
- Plugins can add file formats, not only commands (asked for in #24). `register_format(".ncx", "Neutral CAD eXchange",
  reader=..., writer=...)` in a plugin makes the extension open through File > Open, the desktop app's dialogs,
  a double-click and `openswx FILE`, import with `import_file`, and export through File > Export, Save As,
  `export_file` and `openswx convert`. The API and a minimal example plugin are in `docs/plugins.md`.
- `list_file_formats`: every format openswx opens, imports and exports, including those plugins added.

### Changed

- Save As accepts an export format's extension (a name ending in `.step` exports a STEP file), in the browser
  and in the desktop app's dialog.
- `export_file` takes `format` as a plain string (a plugin's format id is accepted); an unknown format is an
  error that lists the valid ones.
- Closing a document that has unsaved changes now asks whether to save it first (Save, Don't Save, Cancel),
  whether you close it from its tab, File › Close, Window › Close or Ctrl+W. Before, the changes were discarded
  without asking.
- `list_documents` also returns each document's `kind` (part or assembly) and whether a drawing is open on it.

### Fixed

- Sheet-metal SOLIDWORKS parts no longer open as a single imported body just because their tree ends with a
  Flat-Pattern feature saved by SOLIDWORKS 2018 or later. The flat pattern doesn't change the folded body, so the
  rebuild now skips it, as it already did for older flat patterns. (issue 24)
- The flat pattern's per-bend entries ("Flatten-<bend>") are skipped as well. Before, they stopped the rebuild
  of sheet-metal parts with edge, hem, miter or jog flanges just after the flat pattern itself.
- More SOLIDWORKS parts open with an editable feature tree instead of an imported body (issue 24):
  - weldment members that are thin-walled tubes are kept (each member is checked against the body SOLIDWORKS
    stored for it);
  - base flanges saved by SOLIDWORKS 2018 or later read their sheet thickness;
  - sweeps and lofts try the planes a section sketch may lie on, and sweeps with a guide curve are rebuilt;
  - Combine, Knit and revolved surfaces are rebuilt;
  - a lone sketch line used as a sweep path or a profile edge is no longer read as a centerline.
- Rebuilding a SOLIDWORKS history does less repeated work: the stored body's mesh and face checks are kept
  across retry passes, each candidate's faces are checked once, and the check stops as soon as it has failed.
- Fewer SOLIDWORKS parts run out of time while their history is rebuilt:
  - a mirror tries each distinct plane once, and only planes that keep the mirrored copy inside the stored
    body's bounds (when any do), so mirrors are more often rebuilt as editable features;
  - once the time for trials is up, everything still missing comes in as one imported feature instead of one
    import per feature;
  - candidates that cannot beat the best one so far are no longer scored;
  - scoring a candidate on curved (freeform) parts is faster: its triangle mesh is written out by the geometry
    kernel in one call instead of read point by point, and the stored body's mesh is prepared once per part.

## 0.4.2 (2026-11-27)

A cleaner window and fixes from the first outside bug reports: the title bar is the window's own, the logo opens
Home, who is online in a cloud part moves to a People pane, the view keeps an agent's model in frame, and the
Windows installer's Start menu entry starts the app directly.

### Changed

- Clicking the openswx logo in the title bar opens Home (as File > Home and Ctrl+Shift+H do).
- Desktop app, Windows and macOS: the bar with the logo and the menus is the window's title bar; there is no
  second bar above it. On Windows it carries the minimise, maximise and close buttons and drags the window (double
  click to maximise); on macOS the window's own buttons sit at its left end.
- In a cloud part, who is online is now a **People** pane in the Task Pane on the right, beside Agent activity,
  instead of a bar over the top-left of the view. Its tab shows only in a cloud part, with how many are in it.
  The pane lists everyone in their pointer colour, with their role, the tool they are using, the features they
  have open (locked for others) and whether they are idle. Click someone, or press Enter on them, to follow their
  view.

### Fixed

- Agent activity no longer lists your own actions as an agent's: opening or importing a file in the browser and
  the file openswx was started with are UI actions (no agent toast, and the agent workspace no longer refuses
  them), and a collaborator's changes are marked "Collaborator" instead of "UI".
- While an agent builds, the view keeps the model in frame: when a change leaves part of it outside the view or
  makes it small in it, the camera glides to fit it. Once you rotate, pan or zoom yourself the camera stays where
  you put it, until the next Zoom to Fit.
- Windows installer: the Start menu entry, desktop icon and file types now start the app directly instead of
  through the small launcher in the install folder, so a missing or quarantined launcher no longer leaves only
  "Uninstall openswx" in the Start menu. The launchers also carry a version resource now. (issue 23)
- The README and STATUS no longer claim SOLIDWORKS files "2015 and later" open: the feature-history rebuild has
  been tested only on files saved by SOLIDWORKS 2025, and files from other releases (2026 included) are untested.
  `sldinfo` no longer says the feature history is not decoded. (issue 24)
- The browser's own middle-click actions (autoscroll, paste) can no longer take a middle-button press in the 3D
  view; the press always goes to orbit and the rotation centre. (issue 25)
- Save on a document that has never been saved to a file opens Save As, as in other programs, wherever Save is
  started: the key, File › Save, the toolbar or the macOS menu bar. Cancelling leaves the document unsaved and
  shows no error, and later Saves go to the chosen file without asking.
  - Ctrl+S now works while you are typing in a text box. Before, in the desktop app it did nothing there.
  - A Save that fails in the desktop app (a folder that cannot be written, say) now shows the error. Before,
    nothing happened.
  - `save_part` with no `path` on a never-saved document returns an error that names the `path` argument.

### Security

- The live-collaboration presence endpoint (`/api/collab/presence`) checks its arguments before sending and
  answers a failure with a fixed message; the details go to the log instead of back to the page
  (code-scanning alert 12).

## 0.4.1 (2026-11-24)

Faster throughout: pictures for agents about 15x quicker, the 3D view refreshes once per change from a cached
mesh, big cuts and sketches with many profiles several times faster, and frequency studies about twice as fast.
Home's Cloud tab and live collaboration are lighter on the app.

### Changed

- Home's Cloud tab shows what it last loaded straight away when you come back to it, then checks the server
  behind it and redraws only what changed. Who is in each part refreshes every 10 seconds while the tab is open.
  When the server cannot be reached, the last lists stay up with an "Offline" note.
- Live collaboration is lighter:
  - Commands that only talk to the server (projects, the team, history) no longer hold openswx up while they wait.
  - Requests to the server reuse one connection.
  - Opening a project's parts takes one request instead of a listing of every organisation.
  - Your pointer reaches the others even while a rebuild is running.
- Feature previews (yours, and others' drafts in a cloud part) reuse the part's rebuild cache: they start from the
  feature being changed, not from scratch. On a 26-feature part a preview takes about a quarter of the time.
- Faster throughout, with the same results (each checked against the old way):
  - Pictures for agents (`get_view_image`) about 15x faster: 1.5 s to 0.1 s for an 80-feature part.
  - The 3D mesh is made for the whole part at once (2-3x faster) and kept until the part changes. The window
    fetches it once per change instead of twice, and it travels gzip-compressed.
  - Volume and area were recomputed on every model summary (their cache never hit).
  - Frequency and buckling studies factorise the stiffness matrix once (16 s to 9 s at 47,500 unknowns).
  - Sketch regions are found in numpy: a sketch with 60 circles in 0.6 s instead of 2.8 s.
  - Edge selections look up the faces beside each edge in a map instead of scanning every face.
  - A cut with many profiles is one boolean: 60 holes in 0.9 s instead of 4.0 s.

### Fixed

- A cloud part was checked for unsaved changes after every command, although it is never unsaved.
- The large imported bodies kept for a cloud part had no limit; at most 256 MB is kept now (anything older is
  fetched again when needed).

## 0.4.0 (2026-11-24)

Live collaboration: edit a part with your team at the same time through an openswx-collab server, with cloud parts
and team management on Home's Cloud tab, and others' cursors live in the view.

### Added

- Live collaboration (optional, `pip install openswx[collab]`, with an
  [openswx-collab](https://github.com/DukeOfCheese/openswx-collab) server): several people edit one part at once.
  Each change goes to the server as it is made, and the others see it straight away. A sketch or feature you have
  open is locked for the others. Undo takes back only your own changes. History, named versions and restore are
  there too.
- Home's Cloud tab: sign in (email and password, Google or GitHub), then browse your organisations, projects and
  their parts, with who is in each part right now. New Cloud Part makes a part straight on the server, so anyone
  in the project can open it at any time, whether or not you are online. The team list (members, roles,
  invitations, who can open each project) is there too. You can also join with an invitation code. The "who is
  here" avatars need openswx-collab 0.1.1 or newer; against 0.1.0 they stay empty.
- New Part asks Local or Cloud once a collaboration server is set up, and remembers the last choice
  (`new_part_location`).
- Others' pointers are arrows in their colour with a name bubble that glide to where the person points, also over
  empty background.
- Commands `collab_new_part`, `collab_create_org`, `collab_members`, `collab_invite`, `collab_cancel_invite`,
  `collab_set_role`, `collab_remove_member`, `collab_accept_invite`, `collab_project_members`,
  `collab_set_project_role`, `collab_remove_project_member`, alongside the other `collab_*` commands.

### Changed

- A cloud part is never "unsaved": the server keeps it. Save on one says so, and Save As writes a local copy
  (the part stays the cloud part). A cloud part opens only while the server can be reached.
- The Collaborate menu has only what belongs to the open document: Move to Cloud, Stop Sharing, History,
  Name Version and Follow. Signing in, opening and the team are on Home's Cloud tab.

### Security

- Passwords, invitation codes and tokens given to a command are never written to the log.

## 0.3.1 (2026-11-24)

The macOS app uses the system menu bar and no longer hangs on quit; the Home page shows first at start-up; agent
setup shows your token and the Windows installer can put openswx on PATH; tidier agent notifications.

### Added

- macOS desktop app: File, Edit, View, Insert, Tools, Window and Help are in the system menu bar at the top of the
  screen instead of the window (Edit has the standard Cut, Copy, Paste and Select All). Elsewhere, or if the menu
  bar cannot be used, the window keeps its own menus.
- Help > Agent (MCP) Setup shows your token (Show token / Copy command) and the full command that prints it.
- The Windows installer can add openswx to PATH (ticked by default), so `openswx-cli token` works in a terminal;
  uninstalling removes it again.

### Changed

- Help > Agent (MCP) Setup: every command and config snippet has a Copy button (the Claude Code command is copied
  with your token filled in, though it is shown masked), and the Claude Desktop path is Settings > Desktop App >
  Extensions > Manage > Edit Config.

### Fixed

- The CommandManager keeps one height on every tab: the tabs and the workspace no longer move up and down when you
  switch tabs (a tab with four buttons in a stack, a three-line label, or a horizontal scrollbar made it taller).
- The Home page is the first thing the window shows at start-up, not the empty graphics area with the planes and
  triad. New Part, New Assembly, Open or a recent file keep Home up until the document is loaded, so it goes
  straight to the document with no flash of the empty part (cancelling Open stays on Home).
- macOS: quitting with unsaved changes hung the app (the "Close without saving?" question waited on the thread
  that had to show it).
- Agent notifications showed raw markup on failures; they now read cleanly with readable command names, and none
  appear while the Agent activity pane is open (a dot on its tab marks new activity instead).
- Dialogs no longer need sideways scrolling: long commands, JSON and paths wrap.
- Some chat apps (which show the tools but not the server's instructions) still called the program SOLIDWORKS:
  the first tools an agent uses now say openswx is not SOLIDWORKS.

## 0.3.0 (2026-11-24)

A new look with a dark theme, a Home page with recent files, customisable keyboard shortcuts, mouse presets and
view colours, and sheet metal Unfold / Fold, Rip and Vent with bend notes in the flat-pattern DXF.

### Added

- A Home page when openswx starts without a file: New Part, New Assembly, Open, the recent files (a missing file
  is greyed out and can be removed from the list) and the tutorials. File > Home or Ctrl+Shift+H brings it back;
  Escape, any choice on it, or an agent at work hides it. User Settings > show_home turns it off
  (`OPENSWX_SHOW_HOME=0` for one launch).
- Commands `recent_files` and `clear_recent_files`: the last 15 documents opened or saved (`<home>/recent.json`).
- Opening or creating a document closes the empty Part1 made at start-up if it was never touched, so no stray
  Part1 is left behind.
- Tools > Customize Keyboard: change or clear the keys of 32 actions (views, zoom, undo, save, selection filters and
  more); clashes are flagged before saving, and the menus and the Task Pane show the keys in use.
- User Settings: graphics area background, body, edge, highlight and selection colours; a mouse preset
  (SOLIDWORKS-style, Onshape-style, Fusion-style or Blender-style buttons for rotate, pan and zoom); reversing the wheel.
- Sheet Metal > Rip: open a slot along the corner edges of a hollow part so it can be unfolded.
- Sheet Metal > Unfold and Fold: lay chosen bends flat, cut across them, and fold them back; the cuts are
  wrapped onto the bends. A cut made before a Sketched Bend across its line is wrapped the same way.
- Sheet Metal > Vent: an opening cut through the sheet from a sketched outline, with ribs left across it.
- The flat-pattern DXF has each bend's centreline (layer BEND), a note such as "UP 90° R2" (layer NOTES) and
  the bounding box with its size (layer BBOX).
- Keyboard navigation: Alt+T moves to the FeatureManager tree (arrows, Enter, F2, Shift+F10); F10 opens the menu
  bar (arrows, Enter, Escape).
- A dark theme for the interface, following the operating system's light / dark setting. The graphics area
  stays light in both.

### Changed

- A cleaner look for the same layout: tool buttons without outline boxes or gradients (hover lifts, the active
  tool is pressed in), ribbon groups and panes as rounded panels, pill-shaped ribbon tabs.

### Fixed

- Ctrl+Shift+Z (Previous View) ran Undo.
- Leaving the browser page with unsaved changes did not ask first.
- Agents called the program SOLIDWORKS: the MCP instructions now say it is openswx (and not SOLIDWORKS), and tool
  descriptions no longer compare themselves with SOLIDWORKS tools.

### Security

- Files sent to or from the browser go into a private temporary folder under a cleaned name (no path parts).
- Command arguments are checked before a command runs; problems are reported in words, and an error inside a
  command no longer sends the interpreter's message to the client.
- Workflows run with read-only repository access unless a job needs more.

## 0.2.0 (2026-11-23)

Simulation on curvature-based tetrahedra for every study, Claude Desktop working in the open window, about 100
library materials, and 584 of the 841 SOLIDWORKS sample parts rebuilding exactly (525 in 0.1.0).

### Added
- Static, frequency, buckling and thermal (steady and transient) studies (bonded assemblies too) mesh with curvature-based
  quadratic tetrahedra (Netgen, optional: `pip install openswx[mesh]`): peak stresses at holes and fillets
  within a few percent of closed-form results; frequencies with a consistent mass matrix. Each study takes
  `mesh=` tetrahedral, voxel or auto (tetrahedral when installed). Frictionless contact, springs and bolts
  between separate bodies, and the nonlinear, drop, harmonic and step-response studies, work on tetrahedra
  too.
- About 70 more library materials: carbon, alloy, tool and stainless steels, aluminium, copper, nickel,
  magnesium and zinc alloys, engineering plastics, rubbers, composites, woods and ceramics.
- The Windows and macOS desktop builds include the tetrahedral mesher; the release workflow checks it with a
  study in each built app (`packaging/smoke_study.py`).
- Release descriptions come from this changelog (`tools/release_notes.py`).
- `tools/survey.py run --parts LIST` surveys only the listed parts.
- Claude Desktop (and other chat apps that start local MCP servers) can drive openswx: `openswx mcp` relays to an
  openswx that is already open, so the agent works in that window and its edits show live. Help > Agent (MCP)
  Setup shows the exact entry for this installation; claude.ai on the web cannot reach a local app.

### Changed
- The menus (File, Edit, View, ...) are always shown in the title bar; the logo no longer toggles them.

### Fixed
- Intel macOS desktop build: its server could not start (cryptography, built from source there, clashed with
  the app's OpenSSL); cryptography now stays at a version with Intel wheels.
- SOLIDWORKS and Parasolid files: faces on a cylinder, torus or other periodic surface that a split line cuts
  along the seam were read with zero area, so the stored body's volume was wrong (part3: 512,932 mm³ instead of
  SOLIDWORKS' 448,221 mm³) and correct rebuilds were rejected.
- SOLIDWORKS feature history: when the finished body does not match the stored one, the history is rebuilt
  once more with the base feature tried and every later feature taken from the stored body, so the part opens
  exact with an editable base instead of only as an imported body (50 more sample parts).
- SOLIDWORKS feature history: the base feature is always tried, however long earlier steps took. Under load it
  could be imported once the trial time ran out, and an imported base feature fails the whole part.

## 0.1.0 (2026-11-23)

The first public version: parts, assemblies and drawings with a familiar layout; analysis, CAM and rendering;
SOLIDWORKS, Parasolid, STEP, IGES, STL, 3MF and DXF interchange; an MCP server for agents. See the
[README](https://github.com/DukeOfCheese/openswx#readme).

Highlights of the last pass before the release:

- Path-traced rendering in Render Tools (Quality: 64, 256 or 1024 samples), with progress and Cancel.
- macOS app (`openswx.app`) and `.pkg` installer for Apple silicon and Intel; Windows installer and portable zip;
  a release workflow that builds them all from a version tag.
- Python package for PyPI, built and checked on every tag (publishing it is not switched on yet).
- SOLIDWORKS parts: the other configurations are imported too.
- Help > Check for Updates looks at this project's GitHub releases by default.
- `tools/survey.py`: `--jobs N` rebuilds several SOLIDWORKS parts at once, and parts are keyed by their path in
  the corpus (sample folders reuse file names).
- Public repository files: issue forms, pull request template, contributing guide, security policy, code of
  conduct, notes for coding agents, and the demo video with its recorder (`tools/demo/`).
