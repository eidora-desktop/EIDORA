# Embedding forms

`embeddings_area.ui` hosts Models on the left and Vector Data on the right.
`vector_data_panel.ui` uses the same single-column, hidden-header tree structure
as Preview Assets. Full-width cards use the shared two-line header: name, status
and ordinary actions above a model/dimension summary. Active jobs replace that
summary with a full-width progress bar and right-aligned Pause/Cancel controls.
Idle rows show their summary; paused jobs retain progress with Resume/Cancel. Header
minimum height is independent of job state and grows with the largest natural
control height across the four panel types. Buttons retain their natural height; card heights follow the shared header measurement.
Models and Vector Data use `surfaceRole="card"`: white in light mode and group
gray in dark mode, with a thin rounded outline. Frameless outer lists and the
six-pixel gaps between cards use `panel`, matching Media's cards directly on the
panel background. Expanded cards occupy four times their collapsed row height, with scrollable tab
contents. Expansion adds tabs below the header; their existing group,
panel and data-view surfaces remain intact. Sorting preserves live card widgets.
`model_row.ui` gives Models the same non-expandable design as Media Sources,
including input types, size, install progress, Run and options controls.
All four outer panel lists disable row selection and hover highlighting. Row
buttons act on explicit identities, and disclosure buttons support keyboard use.
`embedding_run_row.ui` owns the expandable Vector Data card with Progress, Info,
and Clusters tabs. Reduction settings live in `reduction_dialog.ui`, opened by
**Reduce Dimensions…** in the card menu. Progress stays in the header when details are collapsed.
Progress owns a read-only
`QPlainTextEdit` activity log containing the model, status and processed-item summary;
controllers append changed summaries and stage events without replacing
the document for each progress update. Live batch counts, speeds, resource status
and PCA activity are coalesced into the textbox at most once per second between
stage messages, preserving selection and scroll position. Hidden reports defer
rendering until reopened. The new output card’s Progress report opens when
reduction starts. Reduction reuses the card's
existing progress bar and Cancel button, including when details
are collapsed. Pause is disabled for PCA because it cannot resume a partial fit.
Info displays the compact dataset facts and reduction summary, with Technical
details collapsed by default. Its first visit loads details on a plain-data
worker while the tab opens immediately; later visits reuse the loaded tree.
Panel refreshes invalidate the details, but hidden tabs defer reads until opened.
Info uses the card's captured run/dataset/model and reads only its selected source
names, never media-library counts or the full dataset catalog. Results belong to
one card revision/session; obsolete results are discarded and failures can retry
on the next visit. Unchanged values preserve the tree and expanded sections.
`model_execution_dialog.ui` configures one run for the model
selected in the Models panel; it does not provide a second model selector.
It offers registered file-based Media Sources and a single Run Model action.
The form owns the model heading, a two-column Media Source/output-name row,
labels above selection controls, a full-width source summary and execution device,
Preview Assets creation option, and footer in Designer. The Designer-owned parameter table uses alternating rows, hidden headers,
and label/editor columns. Batch performance sits beside Execution device outside
the tables. Model descriptors have no advanced classification, so their visible
options appear under Parameters and the empty Advanced section is hidden. Hide the parameter area and
disable Defaults when the model has no editable options. Controllers populate the
editors from model descriptors; the preparation summary wraps above the parameter area. Batch choices are Auto, High, Low, 4, 8, 16, 32 and 64. The first three tune
adaptively; numbers request fixed sizes. Auto is the default. Existing saved
sizes outside this list remain available when reopening that run.
The selector tooltip explains speed/headroom tradeoffs and model/resource limits.
Progress records measured speeds and the selection reason; completed runs retain
that explanation when reopened. Live status names the policy, actual batch,
provider, resource limits and limited monitoring; saved safety pauses show their
reason in the activity log and status tooltip.
Run Model closes after saving configuration; input preparation and its errors
appear in the embedding card. Optional Preview Assets creation runs separately in Media.
`new_clusters_dialog.ui` uses a source heading with vector count/dimensions,
Method and Output name in two columns, and Parameters/Advanced tables stacked
inside one shared scroll area. CPU usage stays above it; Defaults preserves its
application preference. These run dialogs start at 600 pixels wide, with 16-pixel
padding, 12-pixel section spacing and system-size headings. Each table fits its
rows; the shared viewport starts at 180 pixels and expands with the window.
Empty sections are hidden. Its Ignored vertical size policy prevents the outer
form from expanding to fit every parameter. Initial fitting accounts for its
explicit minimum height. Extra height goes to the viewport, not descriptions.
Defaults stays at the left of the fixed outcome/error/action footer, outside
all scrolling; Cancel and Run stay adjacent on the right. Defaults resets both
parameter tables while preserving source, name, batch performance and device.
Conditional visibility remains controller-owned for Designer editing.
`reduction_dialog.ui` follows the same run-dialog layout with a fixed source
heading, Method and Output name, and the shared parameter viewport. Dimensions
and method-specific distance controls belong to Parameters; Incremental PCA
belongs to Advanced, hidden for other methods. Defaults, Cancel and Create
Reduced Vector Data remain in the fixed footer alongside the estimate and outcome.
Submission closes the dialog; the destination card owns progress and cancellation.
`model_zoo_dialog.ui` browses the EIDORA Hugging Face collections. Import/export
dialogs have dedicated forms.

Controllers populate data and connect actions. Preserve bounded combo sizing so
long model/source names cannot force splitter widths. Keep semantic `iconName`
properties and SVG fallbacks when saving in Designer. See [source rules](../../README.md).
Row forms support both nested layouts and decorative widget wrappers; see the
[editable row binding contract](../../shared/qt/README.md#editing-panel-row-forms)
for the control and layout names that must remain stable.
