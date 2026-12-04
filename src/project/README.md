# Project storage and services

`service.py` creates, opens, renames, deletes, imports, and exports projects.
`domain.py` defines project and path value objects; `storage.py` validates the
manifest and storage layout.

Use `project.paths` rather than duplicating folder names. Each feature owns its
stores; metadata initialization belongs to `MetadataArea.repository`.
Preserve schema validation and clean up incomplete imports on failure.

`methods_service.py` assembles the project-level Methods & Citations source list
from completed embedding and clustering runs, projections, and snapshots.
It deliberately coordinates the feature-owned report builders and repositories;
it does not require Figures or create a second report store. Source selection
loads only the selected report. Snapshots retain their frozen descriptions.

Opening a folder edits it in place and probes the project root, metadata folder,
and metadata database for write access before initialization. ZIP import and
`copy_project_to_workspace` create separate projects in the configured workspace
with fresh permissions, unique destination names, and cleanup on failure. Folder
copies reject symbolic links and destinations inside the source. Close the source
project before copying. External media references are retained, not collected.

`item_repository.py` owns the permanent item registry in the metadata database.
Its migration preserves existing metadata IDs and reserves a shared monotonically
increasing range. Metadata insert triggers keep legacy writers compatible;
asset-only analyses allocate IDs without creating metadata rows or media links.
The trigger's presence gates the initial backfill, so reopening a current project
does not rescan the metadata table. Publication restores it after a table swap.

`portable_paths.py` keeps internal storage references relative and resolves them
against the active project root. Repository constructors accept optional root
context and infer it for canonical EIDORA database locations. Existing absolute
external-media paths remain supported. Source IDs and item identities never
change when a portable project moves.

`starter_download.py` discovers the highest published `starter-met-stable-vN`
release on GitHub for every Create MET Example action. It ignores application
releases, prototypes, drafts and prereleases, reads that release's manifest, and
checks its archive name, size and checksum against the release assets. A failed
lookup or incomplete newest release reports an error instead of falling back.
The archive downloads into a temporary workspace folder; its size/checksum are
verified and the ZIP is deleted after extraction or failure. The bundled manifest
provides a storage estimate only for this UI workflow. Disk-space checks and
installation receipts use the resolved release's actual manifest.
Explicit local audit inputs retain their pinned manifests (`latest=False`).
`starter_collection.py` owns checksum verification, safe extraction, validation,
atomic publication, and the once-per-workspace receipt. The chooser creates the
example only on request; explicit repeat creation allocates a separate project.
The empty Project Chooser offers the download without startup prompts or offer
markers. Additional copies download again.
OS-owned file locks
prevent concurrent installation and survive crashes without stale lock ownership.
A publication journal recovers a completed rename if registration/receipt writing
was interrupted. UI progress and cancellation belong to the MainWindow controller;
`starter_validation.py` is read-only and imports numerical libraries only when run.
