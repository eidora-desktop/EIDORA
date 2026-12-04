# Shared infrastructure

Cross-area helpers belong here; feature behavior stays in its owning area.

- [qt](qt/README.md): form loading, themes, and widget lifecycle helpers.
- [persistence](persistence/README.md): generic file and SQLite helpers.
- [icons](icons/README.md) and [cursors](cursors/README.md): semantic assets.
- `paths.py` and `env.py`: application storage and environment settings.
- `diagnostics/` and `branding/`: logging and application artwork.

Keep heavy imports lazy and avoid feature dependencies in general-purpose helpers.

`methods_report.py` owns the cross-area report format, reference deduplication,
caption text, and atomic Markdown/BibTeX pair export. The reusable Designer dialog
is loaded by `qt/methods_citations_dialog.py`; area services supply plain reports.

Reports open with an **Analysis overview** and references labeled by their role.
Separate **Methods text** and **Figure caption** sections follow. Complete settings and
reproducibility fields remain in the collapsed **Detailed methods & technical
record** section. Methods, caption summaries, references, and technical details
are selectable text. **Copy Methods** retains attribution links on the rich-text
clipboard; **Copy Caption** and **Copy BibTeX** supply their respective plain text.
Review notes stay visible in the report without entering either prose copy.
Export offers brief
or full Markdown with paired BibTeX, or BibTeX alone. Each reference has an
**Open citation** link for viewing, copying BibTeX, or exporting that reference
alone, without adding EIDORA or other analysis citations. Complete analysis
reports retain their full bibliography. Optional overview and caption-context fields preserve
compatibility with existing frozen schema-1 reports. Caption summaries omit the
parameter inventory and full bibliography. The dialog can also select saved
results through a supplied source list and report-loading callback, without
owning project storage.

`CITATION.cff` is the EIDORA citation authority. About and Methods & Citations
open immediately using the local citation (or the bundled file if no local update
exists). After the first dialog opens, one background request per application
session checks the [official repository's CFF](https://raw.githubusercontent.com/eidora-desktop/EIDORA/main/CITATION.cff).
A changed, readable paper citation replaces the local cached CFF atomically and
refreshes any open citation/About view. No timestamp, polling or blocking UI is
needed. Closing a dialog disconnects its refresh handler; the session's request
can finish in the background. Requests are limited to five seconds and 64 KiB.
Failures retain the existing citation and are retried next session.

The Paper link, Copy BibTeX and report exports use that local copy, including for
older reports. Saved analysis provenance and other references stay unchanged.
The current `0000.00000` arXiv identifier is explicitly a non-existent placeholder.
When the preprint is announced, replace `url` and `doi` in `preferred-citation`,
set `type: article`, `year` and `journal: arXiv`, remove the placeholder notes,
and update the top-level message. Publish the corrected CFF on `main`; apps with this feature
will pick it up on their next session's first About/Methods opening, without a
package rebuild.

Long settings lists show their count and first 12 entries. Individual technical
values longer than 600 characters are abbreviated in report output, including
legacy frozen reports; complete source settings remain in saved records.
