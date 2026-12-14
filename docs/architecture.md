# Architecture

EIDORA Desktop is a PySide desktop application organized around product areas.
Media, metadata, embeddings, Discovery, and Figures workflows are implemented.
See the public [source guide](../src/README.md) for concise contributor rules.

The goal of this structure is to keep the project readable as it grows. UI wiring, application behavior, persistence, and computation should stay separate so each part can be tested and changed without pulling the whole application into the change.

## Current State

Implemented now:

- Application startup through `app`.
- Main window navigation between area pages.
- Feature-sliced area packages for media, metadata, embeddings, discovery, and figures.
- Designer-owned `.ui` files loaded at runtime.
- Area-level and panel-level controllers for UI composition.
- Shared Qt helpers for loading UI files, wiring panels, icons, deferred calls, worker signals, and cross-area activity feedback.
- Project manifest/layout validation, recent-project management, and ZIP import/export.
- Matplotlib figure composition, snapshot/slicer animation, GIF export, and saved tab settings.
- Metadata persistence and workflows: descriptions keyed by permanent item IDs, edits, exact-key imports, and search.
- Embeddings persistence/runtime workflows: media scanning/linking, run preparation, checkpointed pipeline execution, and artifact summaries.
- Discovery persistence, method execution, filtering, lasso, pins, snapshots, and camera workflows.
- A revisioned Discovery scene pipeline with spatial indexing and asynchronous preparation for large collections.
- A stable Python canvas adapter backed by Qt Quick and a native renderer, with bounded compatibility fallbacks.
- Revision-cancelled thumbnail planning, batched source resolution, and persistent native atlas rendering.
- ONNX embedding packages follow the [config schema](../automation/onnx_contract/ONNX_CONFIG_SCHEMA.md) and [preparation contract](../automation/onnx_contract/ONNX_PREPARATION_OPTIONS.md).
- Tests for startup imports, UI loading, area controller construction, icon resources, domain boundaries, and implemented project/metadata/embeddings/Discovery behavior.

Use the active workflow modules described in each area README. Unused service
scaffolds and legacy project import adapters have been removed.

## Package Layout

Top-level package:

```text
src/
  app.py                  Application entry point
  MainWindow/             Main shell and navigation
  MediaArea/              Media source linking and preview preparation
  MetadataArea/           Metadata import, table, and metadata workflows
  EmbeddingsArea/         Embedding runs, models, and clustering
  DiscoveryArea/         Discovery generation, canvas, filters, snapshots
  FiguresArea/            Figure setup, rendering, animation, export
  project/                Project domain, storage, item identity
  application_storage/    Storage preferences, verified relocation, resource cleanup
  shared/                 Cross-area helpers with no product ownership
```

Each feature area should remain internally consistent:

```text
FeatureArea/
  controllers/            Qt/PySide UI binders
  ui/                     Qt Designer files
  domain.py               Dataclasses and value objects
  service.py              Application behavior
  repository.py           Persistence owner, when needed
```

Areas may also have focused subpackages when the concept is large enough, such as `EmbeddingsArea/runtime`, `EmbeddingsArea/clustering`, `DiscoveryArea/canvas`, and `DiscoveryArea/discovery_methods`.

## Discovery Runtime

`DiscoveryCanvasWidget` is the stable controller-facing boundary. Controllers
provide aligned coordinate, metadata-ID, style, and visibility arrays without
depending on the active renderer implementation.

The Discovery runtime is split into focused responsibilities:

- `canvas/scene.py` builds immutable, revisioned scenes and shared indexes.
- `canvas/style_preparation.py` prepares only active visual mappings.
- `metadata_access.py` supplies cached, column-oriented metadata without full-row scans.
- `canvas/thumbnail_planner.py` produces deterministic viewport plans from the scene index.
- `controllers/thumbnail_plan_coordinator.py` owns latest-only worker cancellation and stale-result rejection.
- `canvas/widget.py` adapts scene, camera, interaction, and thumbnail contracts to the renderer.
- `canvas/native/` owns GPU buffers, shaders, atlas textures, and draw execution.

Coordinates, styles, visibility, thumbnails, and camera state have separate
revisions. Camera-only interaction updates transforms; it must not rebuild
scene data, redo metadata lookup, or recreate thumbnail membership while a
gesture is active. Painted and older native paths are compatibility fallbacks,
not independent homes for new Discovery behavior.

## Dependency Direction

Keep dependencies moving inward from UI to behavior to data:

```text
controllers -> services -> repositories/adapters
controllers -> domain
services -> domain
repositories/adapters -> domain
```

Avoid dependencies in the opposite direction:

- Domain modules must not import Qt, controllers, services, repositories, or persistence helpers.
- Services must not import Qt widgets or controllers.
- Repositories/adapters must not import Qt widgets or controllers.
- Shared modules must not import feature areas unless there is a deliberate, documented reason.
- Computation modules must not depend on UI objects.

Use callbacks, small protocols, or plain data objects when a lower layer needs to report status or progress upward.

## UI Placement

Durable screens, dialogs, cards, and panels belong in Qt Designer `.ui` files under each area package's `ui/` directory.

Qt wiring belongs in `controllers/`:

- Use `controllers/main_controller.py` for an area-level controller that composes the area page.
- Use `controllers/*_panel_controller.py` for one-panel UI binders.
- Keep signal-slot wiring, widget lookup, page switching, and UI state updates in controllers.
- Do not put domain computation or persistence in controllers.

Shared Qt helpers belong under `src/shared/qt`. Add helpers there only when they are reusable across multiple areas and have no feature-specific behavior.

## Domain, Services, And Persistence

Domain modules should contain stable language for the product: dataclasses, enums, IDs, and value objects. They should be easy to import in unit tests and should not require a QApplication.

Services hold application behavior. A service may coordinate domain objects, repositories, method implementations, and long-running work contracts. Services should expose plain Python inputs and outputs where possible.

Repositories and adapters own persistence. Each persisted concept should have one authoritative persistence owner. Avoid writing the same state from several modules.

Project-wide storage concerns belong under `project/` or `shared/persistence`; feature-owned data belongs in the feature area's repository or adapter layer.

Project identity, manifest, recent-entry, and path value objects live in
`project/domain.py`; filesystem validation and manifest I/O live in
`project/storage.py`. The storage module re-exports the moved types for compatibility.

Project storage compatibility is identified by a project-root `project.json` manifest. The current v2 manifest contains `schema_version` and `name`; project opening should validate this manifest and the required storage layout before returning a `Project`.

## Metadata storage transition

Active item membership lives in `item_membership`; source records no longer
become analysis items merely by existing. The root metadata table remains the
Items storage anchor, with membership updated in its publication transaction.
Source tabs show only their own fields and hide internal indexes. Item and source
index allocation are independent. `project/record_identity.py` owns the source counter in a disjoint int64 range, retaining compatibility with
integer media references. Internal record references are qualified as
`record:<table>:<index>`. Item numbers start at 1; source operations never advance
the item sequence. Existing saved identities and reserved numbers remain stable.

`MetadataArea/resolution.py` traverses approved, table-qualified record links and
returns `ResolvedCell`/`ResolvedValue` objects with origin references. UNION
coalesces duplicate paths and terminates cycles. Paged reads resolve only their
requested items, using bounded SQLite parameter batches. Items and Discovery use
the same resolver. Display, filtering, and scalar mappings consume this contract
explicitly: all values for display, any/no matching value for positive/negative
filters, and only unambiguous values for scalar mappings.

Direct Items/source associations resolve in either stored direction; legacy
source-parent traversal stays directed and cannot cross through another Item.
The resolver batches columns per source, with indexed direct joins for ordinary
collections. Discovery's scalar reads omit per-item provenance objects, keeping
those for bounded display reads. Derived field-equivalence decisions are saved
with the metadata revision during publication (with a one-time legacy backfill),
so reading the field catalog does not resolve collection-wide values. Large
metadata previews use a single background reader and a bounded page cache.

Nested source records flatten into dotted fields and structured list cells, never
extra Items. Imports reject nested arrays containing objects; nested properties
and value lists remain supported, as do existing saved list columns. The metadata
cell codec stores arrays as UTF-8 JSON blobs alongside existing scalar text, so literal
text cannot be mistaken for a list. The resolver exposes individual list entries
for filtering and a single distinct value for scalar mappings. Table and export
formatting preserve arrays; Discovery's renderer continues to receive aligned
scalar arrays and visibility masks.

`EmbeddingsArea/item_binding.py` binds source observations and media assets to
items inside vector publication. Model preparation can use unlinked media and
source-text records without creating items; successful execution publishes items
and run bindings together. Failed publication rolls back membership and links.
Source-file provenance remains independent of editable tab names.

## Computation And Long-Running Work

Thumbnail creation uses `MediaArea/thumbnail_service.py` to resolve linked
image or video media to canonical metadata IDs. `thumbnail_generator.py` resizes
images with a bounded worker pool and launches at most two isolated video workers
to decode first, middle, last, or deterministic-random stills through PyAV.
Decoder dependencies load only in those workers. Workers receive plain inputs,
never UI rows. `DiscoveryArea/thumbnails/repository.py` remains the storage owner
shared with Discovery: it stages generated files, publishes the variant,
provenance, and index in one transaction, and cleans unpublished files after
workers stop. Bad sources are counted separately from missing files; output or
persistence errors abort the job. Counts and a bounded error sample survive
project reopening.

Cancellation is cooperative until publication begins. Once publication commits,
the result is complete. A forced process exit may leave unlisted staging/orphan
files, but must not expose a partially generated variant. New image/still-frame variants contain
individual WebP thumbnails only; Discovery builds its own runtime atlases. Older
atlas and tile storage remains readable for project compatibility.

Embedding, clustering, discovery, rendering, and import/export computation should live outside Qt UI modules. Prefer focused modules with explicit inputs and outputs.

Qt workers may be used to run long operations, but the worker should call computation/services rather than implement the computation itself. This keeps the same behavior testable without a GUI.

## Shared Code

Use `shared/` for infrastructure that is genuinely cross-area:

- `shared/qt`: Qt safety, UI loading, widget helpers, icons, workers, and activity feedback.
- `shared/persistence`: generic persistence helpers.
- `shared/diagnostics`: logging and error helpers.
- `shared/icons`: icon resources and manifest.

Diagnostics retain five local sessions with rotating logs, unexpected Python-error
hooks, and best-effort native crash/Python stack capture. The automatic store has
a 10 MiB file-content budget. An interprocess admission lock reserves 1 MiB per
session before any capture begins, accounting for larger legacy sessions and
removing the oldest inactive sessions first. An active session uses at most two
256 KiB event logs, a 256 KiB trace, 4 KiB context, and small control files. UTF-8
byte accounting and LF-only output keep rotation exact on every platform. New
disk capture is declined if protected or undeletable reports occupy the budget;
logging never rescans the store on each event.

An application-owned Qt
heartbeat rearms Python's built-in fault-handler timeout; an unresponsive GUI
produces one stack snapshot after 30 seconds, at most three stalls per session.
Native fault-handler output goes to a nonblocking pipe, not a growing file. A
small `diagnostic-trace` worker drains the pipe, writes at most 256 KiB including
a truncation notice, discards excess bytes, and exits at EOF. Its lock protects
the report while it finishes after the parent's crash. It imports no Qt or
compute libraries and supports Windows windowed executables without Python
standard streams. A stalled/unavailable collector may lose trace bytes but must
never block EIDORA or fall back to unbounded files. This does not terminate jobs
or identify the cause of a stall. Existing debugger
fault handlers are preserved. Worker failures feed the same log through their
owning controllers; isolated native worker crashes retain the parent-reported
error, not a guaranteed child stack dump.

MainWindow's Designer-owned **Diagnostics...** dialog reads bounded tails from
recent sessions, masks paths where possible, and lets users edit, save, or copy a
plain-text report for manual email to **mail@eidora.org**. There is no upload,
telemetry, or automatic email. No project files, media, environment variables, or
local-variable dumps are collected; arbitrary error text still requires review.
Reports live in local application data independently of project/source storage.
Disk-full reporting is best effort and never a prerequisite for startup. Saved
reports replace their destination only after writing succeeds.
Manually exported reports and operating-system crash reports are outside the
automatic store's budget and are never deleted by its cleanup.

Do not put feature behavior in `shared/` just because two places might eventually use it. Start inside the owning area, then extract only when duplication is real.

## Adding New Code

Use this placement checklist:

- Is it signal-slot wiring, widget lookup, or visual state? Put it in a controller.
- Is it a Designer-maintained screen, dialog, panel, or card? Put it in `ui/`.
- Is it a product concept with no behavior? Put it in `domain.py`.
- Is it user-visible application behavior? Put it in `service.py` or a focused service submodule.
- Does it read or write durable state? Put it in a repository or adapter.
- Is it reusable Qt safety code? Put it in `shared/qt`.
- Is it numerical, embedding, discovery, clustering, or rendering computation? Put it outside controllers and pass plain data in and out.

Keep changes small. Prefer clear module names and direct functions/classes over early abstractions. Add an abstraction only when it removes real duplication or defines a stable boundary.

## Tests

Add regression tests at the layer where the behavior lives:

- Domain and service tests should be plain unit tests with no Qt application.
- Repository tests should verify current-format persistence and reopening.
- Controller tests should verify UI wiring, widget presence, and signal behavior.
- GUI smoke tests should stay small and focus on whether core screens load and compose correctly.
- Boundary tests should continue to prevent domain and service modules from importing Qt.

Capture recurring architectural issues in this document so contributors can follow the current guidance.

## UI surfaces and system themes

`shared.qt.theme` owns the light/dark tokens and follows the system color scheme
unless the user selects Light or Dark in Settings. `application_settings` owns
ordinary application preferences; storage paths remain owned by `application_storage`.
Install it before constructing windows; the shared UI loader prepares new forms.
The theme owns named surface, text, selection, secondary/error text, and control
border tokens. A single application stylesheet paints named surface backgrounds, row hover/selection,
button hover/pressed/checked states, headers, subtle grids, and semantic label
roles. Designer styles retain precedence; Filters and Transform control lists
keep transparent rows. Do not copy global rules into each form or cache copies
of those rules on individual views. Use `textRole="secondary"` for explanatory
labels and `textRole="error"` for error labels.

Palette refresh is coalesced until native stylesheet repolishing finishes.
Unchanged styles are not reapplied. Semantic icons retain their tint in every
enabled state; Qt still dims disabled icons. Contrast tests cover theme-owned
text on surfaces (4.5:1) and active-control outlines (3:1).

Designer surfaces declare a dynamic string property (`stdset="0"`):
`surfaceRole` is `window`, `area`, `panel`, `group`, `card`, `overlay`, or `view`. The main shell
uses `window`, area pages use `area`, visible panels/dialogs use `panel`,
and control groups use `group`. Media Source, Preview Asset, Model and Vector Data rows use `card`:
white in light mode and the existing group gray in dark mode, with a thin rounded
grid-line outline. Their frameless lists and row gaps use `panel`, so cards sit
directly on the panel background; embedded data tables retain native view
backgrounds and frames. The shared naming box uses `overlay`: a lighter surface
in dark mode and near-white in light mode. Discovery layer settings use `group`
for the outer box and `panel` for the inner groups, with thin rounded outlines.
Both popup types place opaque Designer frames inside transparent margins with
a shared theme-aware shadow.
The derived `view` role uses the native
`QPalette.Base` color so a surface can match list, tree, and table backgrounds.
On Linux, the controller supplies a complete fallback palette only when the
desktop palette disagrees with the requested appearance. It retains the native
palette for restoration and accepts later native palette updates. macOS and
Windows keep their native application palettes unchanged.
Layout wrappers remain unmarked so they inherit the surrounding surface.
Object names do not select colors.
Surface palettes also expose the current background to custom painters. Native
palette changes alone must not own surface painting: stylesheet-backed panels
and detached settings windows need the shared rules to repaint live.

## Simplified Media and metadata workflows

The Media workspace contains Media Sources and Preview Assets in one horizontal
splitter. Create and manage Preview Assets from linked images, video stills,
audio/video clips, animated GIFs, and text excerpts. Text generation uses cancellable
bounded source reads and saves literal excerpts plus per-Item provenance in the
existing preview database. Its plain-text inspector reads one saved Item at a time
in a background worker. Discovery tooltips load saved excerpts through the existing
latest-only preview worker. Designer-owned font and size controls persist as
tooltip settings; bounded plain-text layout and theme colors remain separate
from asset creation. Clip generation uses isolated workers and
the existing preview repository, with an explicit output kind and per-Item clip
metadata. Media can inspect generated clips; Discovery tooltips can autoplay
clips and GIFs through a separate, lazily created playback controller and a
bounded preview worker. Pins also offer explicit playback of generated assets,
owned by `pin_playback_controller.py`. One active player feeds a small transient
surface over its pin; frame updates never rewrite annotations or the point scene.
Poster loading and GIF/video frame preparation use bounded background workers.
Canvas thumbnail atlases and exported pins remain static.
Media source matching reads resolved Item fields and
previews explicit path/identifier rules, with separate Match Items and
source-scoped Relink actions. Registration is usable
without matching. Scanning and matching never create rows. Source relocation
publishes the new path with its indexed assets while preserving IDs.

Metadata importing owns four fixed operations: initial import, append unmatched
items, update matching rows (nonblank values), and authoritative table replacement.
Replacement retains canonical IDs and rejects referenced removals, including
saved snapshots and field settings. Staging tokens, source and metadata
fingerprints, transaction-time dependency checks, and scheduler reservation guard
publication. No project migration or canonical ID rewrite is involved. Legacy
embedding preparation helpers remain behind their existing compatibility API.

## Independent analysis items

`project/item_repository.py` owns `project_items` in the metadata database.
Migration retains existing IDs; a metadata insert trigger and a shared allocation
high-water mark prevent collisions with asset-only items. Metadata replacement
never resets this registry. Removed, unused metadata IDs remain reserved without
appearing in the active collection. Active IDs combine current metadata rows and
asset identities explicitly prepared for analysis. Existing `metadata_id` API and
array names remain compatibility names for permanent item IDs.

Local-model configuration offers registered file-based Media Sources only. Run Model
prepares available assets and validates item assignments in the background, then
starts automatically for the inputs shown in the dialog. For multiple file
sources, the dialog matches complete groups by existing Item links, then by
case-sensitive filename stem. The run verifies the displayed groups before
preparing a per-modality input snapshot. Only successful vector publication creates Items and commits the
run/media bindings. Saved legacy input snapshots remain supported. Saved input
provenance is independent of later media relocation.

Settings preset management uses `application_settings/presets_service.py` and its
repository for read-only project inspection and checked removal of reusable
preset JSON files. `MainWindow/controllers/presets_panel_controller.py` owns the
sidebar type navigation and grouped trees, and uses `BackgroundTasks` for filesystem
work and gradient-preview sampling. The Settings and preset deletion layouts are
Designer-owned; `settings_dialog_controller.py` coordinates the stacked pages and
locks navigation during storage changes or preset deletion/reloading.
Browsing does not open/migrate projects or change recent history. Snapshot
and projection ownership remains in Discovery; live legacy and animation
references are checked before deleting reusable presets.
