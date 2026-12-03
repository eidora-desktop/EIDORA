# Metadata

The Metadata UI separates the fixed **Items** tab from named source tabs. Items
uses bold text and a small star beside the italic source tabs. The selected tab
has a text-colored underline and a subtle background.
Tab icons sit immediately to the right of their labels with compact padding.
Tab labels remain complete; overflowing tabs scroll instead of eliding their text. Source tabs show a simple connected chain when they participate
in direct saved links to Items (incoming or outgoing), or a red question
mark when unlinked.
The status is also included in tab tooltips; a link does not imply every record matches. The toolbar exposes **Add files**, **Link…**,
**Unlink**, and **Replace source…**. Manual row and column creation are not exposed.

## Ownership

- Controllers bind Designer forms and call services. Import and link previews run
  in workers and require explicit approval before publication.
- importing/service.py stages imports, checks dependencies, and publishes through
  repository.py. Source replacement preserves matched record IDs and field IDs.
- table_repository.py owns the source-table catalog and direct record links.
  relationship_repository.py owns matching previews and approved key relationships.
- resolution.py queries approved paths and returns values with source-record references.
  related_fields.py caches the shared field catalog and adapts scalar consumers.
  field_presentation.py consolidates equivalent fields and assigns unique labels.
- service.py browses, searches, edits, and exports the visible table. Exports use
  visible labels and fields, including linked values, without hidden duplicates.
- group_repository.py and group_service.py own custom groups.

## Reading connected metadata

Direct links between Items and a source resolve in either stored direction.
Legacy source-to-parent links retain their direction. Traversal never passes
through another Item, so shared source records cannot expose a sibling Item's
other metadata. Duplicate paths coalesce and conflicting scalar values stay
unmapped; full row previews retain their values and provenance.

Items fetches 200-row pages with all connected columns, querying each source
once per page. Both link directions have covering indexes; bounded queries are
driven by the requested IDs rather than a scan of the relationship. Tables larger
than a page load through one background worker, with at most four cached pages
and two pending requests. Project/tab/sort changes and publication invalidate
old results. Publication keeps the previous visible rows until a refresh is safe.

Field catalogs read definitions and persisted equivalence decisions only.
Metadata publication refreshes those derived decisions in its transaction;
older projects backfill them once on opening. Recent-project validation is
read-only and does not initialize repositories. Discovery caches at most eight
requested columns within a 64 MiB column-data budget, reuses parsed numeric
arrays, and resolves tooltip provenance only for the requested items. Metadata
revisions invalidate the caches and prevent late reads from restoring stale data.

## Current storage boundary

item_membership is the authoritative set of active items. Source rows have their
own internal index allocator and never enter this set. The root metadata table
remains the Items storage anchor; its publication/deletion triggers maintain membership.
Source tabs show only their own fields and never expose the internal index column.
Item numbers start at 1 and only item creation advances their counter. Source
indexes use a separate int64 range and qualified record references. Source imports,
replacement, and deletion cannot consume item numbers. Existing IDs and previously
reserved numbers remain stable; deleting an item never renumbers other items.

Vector imports against source records create or reuse items and approved record
links within the run publication transaction. Model preparation creates no items
for unlinked inputs; successful execution publishes their items and run bindings
together. Separate vector sets reuse unambiguous source or asset matches.

Projects use schema version 2. Creating an additional table in a version 1 project
backs up its metadata and manifest before upgrading. This is not the planned
schema-3 separation of items, source records, provenance, and links.

Internal IDs are immutable and never reused. An imported id column is currently
renamed to id_imported. External files are not modified by table edits.

## Media references on Items

Items expose read-only **Filename (source)** and **Relative path (source)** fields
for their directly associated file-based media. These fields read the media catalog
and saved Item associations; they do not copy file references into editable metadata
or require rerunning embeddings in existing projects. Multiple assets retain all
values, while scalar visual mappings require one distinct value. Source tabs retain
their own columns. The fields are also available in Discovery, search and exports.

Link can match a source column to either media field on Items. Each field identifies
its media source, so identical filenames in different sources need not be combined.
Relative paths distinguish filenames repeated in subfolders. Automatic suggestions
match metadata records to Items; multiple target Items require explicit approval.
Matching stays exact and case-sensitive, counts distinct Items rather than asset
links, and rechecks the media source revision before publishing approved links.
Media fields cannot be edited, renamed or deleted from Metadata; their labels follow
the media source. Sorting uses the first alphabetical value when an Item has several.

## Imports and replacement

Add files imports into source tabs and opens the linking preview afterward only
when Items exist. It
never fills an empty Items table. Source paths and content hashes are stored
separately from editable tab names, in the same transaction as publication. An
unchanged reimport focuses its existing tab; a changed file opens Replace source.
Different paths remain distinct, even with identical names and contents. Tab
tooltips show original paths. Older sources without recorded provenance are not
guessed from their labels.

Replace source is available only on source tabs. Matching controls are visible,
and the preview reports matched, added, and removed records. Matched records keep
their IDs and links. Removal of approved linked records, matching-key fields, or
other saved dependencies is blocked. Dependencies and preview freshness are checked
again inside publication; cancellation cannot partially publish a replacement.

The older merge_add_rows service remains in use by embedding media preparation.
Low-level column additions also remain in use by groups and Discovery computations.
These are active dependencies, not retired toolbar actions.

## Links and overview fields

Nested metadata uses the same source and Item columns. Objects become dotted
field paths; simple value lists retain their order and null entries. Imports
reject nested arrays of objects with a field-specific explanation instead of
flattening repeated records into parallel lists. Existing saved list columns
remain readable. Nested collections never create extra records or Items.
The existing approved source links expose these columns in Items and Discovery.
List cells display JSON arrays and retain order, duplicates, nulls, and element
types. JSON exports retain arrays; CSV/TSV cells use JSON list notation.

SQLite stores lists as UTF-8 JSON blobs and scalars as ordinary text. The storage
class distinguishes a real list from literal text such as `[1, 2]`; existing text
is never silently decoded. `value_storage.py` owns this codec, and `values.py`
provides display and scalar-entry access. Source replacement and cell edits keep
this distinction. Editing a list requires a JSON array; `[]` clears the list.

Discovery filters test any entry, or no entry for exclusions. Conditions on
separate columns are Item-level conditions, not same-child joins. Coloring uses
one distinct non-null value; multiple distinct values remain unmapped. Numeric
list entries supply the filter domain. List columns cannot be relationship keys.

Link is hidden without Items or an additional source tab, including in context
menus. Every new table or manual record link connects a source to Items; sources
cannot be linked directly to each other. The dialog ranks exact matches
in both directions between Items and sources, including differently named columns. The best candidate is a
suggestion only, shown above a central preview. The Designer form keeps manual
table/column selectors and multiple-match approval under collapsed Link options.
No suggestion reveals those options without previewing arbitrary defaults; Find
best match reruns detection and resets multiple-match approval. Manual choices
update the preview and always win over a stale automatic result. Counts
cover all records; the preview shows at most 25 source/target value pairs.
Unmatched and multiple-match filters query the complete collection, retaining
global coverage and publication counts regardless of the selected preview filter. Existing approved pairs are not
rewritten by a key edit, and repeating approval does not duplicate relationships.

Matching is case-sensitive. Internal IDs are excluded from detection. Unique matches can be published directly. Multiple target matches require the
explicit Link all matching records option. Manual linking uses a paged record
picker, allowing several records without exposing their internal indexes.

Unlink is available on a source with saved relationships. It atomically removes
that source’s relationship keys and record links in both directions, including
legacy relationships, while retaining all Items and source records. Other sources’
relationships remain unchanged. Linked fields and status refresh immediately.

Legacy parent resolution still follows approved paths such as item → face → photo. Duplicate
paths coalesce and cycles terminate. Cells retain every originating record. The table shows compact values, and
double-click opens a record chooser when there are multiple origins. Tooltips
show source details. Resolved values are disposable query results, never copied
into source tables. Filters match any value; negative filters match only when no
value matches. Scalar visual mappings require one distinct value, otherwise they
use the unmapped style.

Items and Discovery share plain labels. Header link icons identify inherited
fields and show source tab names on hover. Only the canonical item ID appears in
Discovery. Saved relationship-field references remain readable aliases.

Equivalent approved keys and numbered copies such as identifier_02 are consolidated
when their aligned values and coverage agree. This is a presentation rule; source
fields remain stored. Other label collisions receive numbered suffixes. Header
renaming in Items changes a unique display label, not the source schema. Source-tab
header edits remain deliberate schema edits. Changes invalidate the cached catalog.

Deletion previews dependencies and can cancel or remove them. Its recovery service
temporarily copies databases and stages owned files for rollback. Copies are removed
after success or rollback; project opening recovers interrupted operations and removes
unfinished preparation copies. A project-local lock protects active operations, and
failed recovery retains its copies for retry. Metadata table creation uses a database
transaction and an atomic manifest update without retaining a migration backup;
recognized copies from older versions are removed after a successful project open.
External originals remain untouched. Saved projections and annotations protect their referenced records;
Discovery's automatic Random cache does not block replacement.

See [importing](importing/README.md) for staging and publication details and
[architecture](../../docs/architecture.md) for the remaining data-model boundaries.

## Groups panel

The **Clusters** tab lists published clustering results and their subgroups.
The **Manual** tab lists only projection-owned lasso groups, with the current
projection label as the parent and its saved lasso groups as children. Manual
parent labels follow projection renames in Discovery; individual lasso subgroup
names remain editable in the Groups panel.

The **Nearest Neighbors** tab shows saved NN snapshots as a flat list of labels
and item counts. Saving a group in the Selection dialog immediately refreshes
this list, and existing snapshots appear when a project is opened. Each row can
be renamed or removed; memberships remain a snapshot of the saved search.
Other custom groups remain stored and exportable without appearing in these tabs.


## Groups export

The Groups panel's **…** menu opens two separate dialogs: **Export Groups…**
for files and **Add to Metadata…** for new metadata columns. Both use the wide
layout: group selection and inline options at the top, with an always-visible,
full-width preview below. Expanding rows, switching tabs, and changing options
keep the dialog size and preview position stable. Users can resize the dialog;
the tables scroll within their own regions. Preview uses the Import dialog’s
shown/total count and display-only continuation marker, showing the first six
rows. Exports and metadata additions always include the full selection.

Selection uses **Clusters**, **Manual**, and **Nearest Neighbors** tabs, matching
the Groups panel. Manual parents use current projection labels; NN rows are flat.
Older custom groups remain available in an **Other Groups** tab only when needed.
Parent checkboxes support partial selection, and alternating rows use the standard
panel row height. Each table starts with an **All** tri-state checkbox that
selects or deselects only that tab’s groups; checked groups in other tabs remain
selected and included in the preview/export. Group parents start collapsed.
Opening either dialog preselects the current group or parent's children; without
a selected row it selects all groups. Shared item-view styling keeps checkboxes
visible and their click targets aligned on macOS as well as other platforms.

Export Groups starts with **Organize by: Items / Groups**. Format changes
encoding only; CSV, TSV, JSON, and XML support both organizations.

**Items** keeps one row/record per metadata item and offers **Memberships**:

- **Lists:** one column per source, containing integer cluster numbers or text
  group labels. Nonmembers get `[]`. This is the default for Manual, NN, and
  mixed selections, and it means the same thing in files and Metadata.
- **True/false columns:** one column per group. Clusters use
  `<result>_cluster_<number>`, Manual groups use `<projection>_<group>`, and
  Nearest Neighbors use `NN_<saved label>`. Whitespace becomes underscores.
- **Cluster numbers:** one integer column per clustering result. Available only
  for Clusters-only selections and selected by default when opening with that
  selection. Unassigned items are blank (null in JSON/XML); Noise is -1.

**Groups** keeps one record per group with its source, label/cluster number,
and member identifiers. It has no secondary Memberships choice. Switching back
to Items retains the previous representation. The repeated-row membership layout
has been removed.

CSV/TSV encode list cells as JSON arrays with normal delimiter quoting. JSON
retains arrays, booleans, and integers. XML uses typed membership values and
escapes labels as data rather than element names. Groups are nested under sources
in JSON/XML. Changing format does not switch organization or representation.
Cluster numbers retain their published identity after selection or rename.
Overlaps are preserved, and item-based output includes items with no memberships.

Add to Metadata needs only the Memberships choice; organization is always Items.
It uses internal IDs, stores real list cells, and gives new columns unique names
without replacing existing data. Selecting non-clustering groups while Cluster
numbers is active switches to Lists without changing the group selection.

The always-visible, non-selectable table preview shows the first six items/groups;
Groups previews show at most six member identifiers per group. JSON/XML previews
show the corresponding serialized sample. Exported files contain all selected data.
ZIP, custom prefixes, and overlap-resolution options are not offered.

### Editing the dialogs in Qt Designer

- [metadata_groups_export_dialog.ui](ui/metadata_groups_export_dialog.ui) owns the file dialog.
- [metadata_groups_add_to_metadata_dialog.ui](ui/metadata_groups_add_to_metadata_dialog.ui) owns the Metadata dialog.
- [metadata_groups_panel.ui](ui/metadata_groups_panel.ui) owns the **…** button and its two actions.

Each dialog is a standalone Designer form containing its own tabs, tables, option
rows, preview stack, and footer. Edit either form independently. The controller
does not rebuild these layouts or reset the dialog geometry. The root layout's
stretch factors control the selection/preview height split, and
`layout_export_top` controls the selection/options width split. Keep controller-bound
object names and combo option order intact when changing layout or labels.
Conditional enablement and the optional Other Groups tab are initialized by the
controller so the complete form remains editable in Designer.
