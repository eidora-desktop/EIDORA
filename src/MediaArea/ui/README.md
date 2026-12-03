# Media workspace forms

`media_area.ui` owns one horizontal splitter:
Media Sources on the left, Preview Assets on the right. `new_thumbnails_dialog.ui`
uses a source heading, secondary summary, aligned Asset Type and Output name
columns with labels above their controls, and a fixed action footer.
Source-row creation fixes the input; the generic entry point retains a selector.
Parameters and Advanced tables are stacked under horizontal section headings in
one shared scroll area. Empty sections are hidden. Defaults stays outside
scrolling on the left of the footer; Cancel and Create Previews are adjacent on
the right. The initial window is 600 pixels wide, with 16-pixel outer padding and
12-pixel section gaps. Tables fit their visible rows; the 180-pixel parameter
viewport scrolls and grows when the window is enlarged. Its Ignored vertical size
policy prevents full table height from stretching the outer form. Initial fitting
includes the viewport's minimum height. Table rows are
populated for the selected processing option; conditional rows remain hidden
until relevant. Still frames show frame selection, clips show excerpt settings,
and video has an unchecked Mute option. GIF loop remains basic; compression,
frame rate, maximum edge, and audio encoding settings live in Advanced.
`clip_inspector.ui` owns generated-clip inspection and playback controls.
Text excerpts show character limit and position as basic parameters, with word
boundary handling and the conditional random seed in Advanced.
`text_inspector.ui` owns read-only text inspection and bounded Item navigation.
The source row owns Create Previews…; the Preview Assets header has no creation
button. `media_link_dialog.ui` exposes only the source key,
one metadata column, and a bounded preview. Artifacts forms have been removed.

Object names are controller contracts. Keep layouts Designer-owned and preserve
semantic icons in both light and dark themes.

`media_source_row.ui` and `preview_asset_row.ui` use the same two-line header as
Models and Vector Data. The first line owns the name, status and ordinary actions; the
second swaps the elided summary/path for a full-width progress bar with controls
on its right. Paused rows retain progress with Resume/Cancel controls. Shared font/button
metrics keep the header height constant through queued, running and finished
states. Media Sources is non-expandable. Preview Assets adds its wrapped details
table below the header without moving the title or controls. Expanded cards occupy
four times their collapsed row height; longer details scroll within that space.

Both panel views disable selection and row hover highlighting. Actions receive
the row identity directly. Preview disclosure buttons retain keyboard focus and
Space activation; expansion survives publication and refresh.

Each row uses `surfaceRole="card"`: white in light mode and group gray in dark
mode, with a thin rounded outline. Its wrapper and containing list use `panel`,
including the six-pixel bottom gap. Lists have no outer frame, so cards sit
directly on the panel background. Embedded details tables keep their native
view background and frame.
Buttons retain their natural size hints, including progress controls. Shared
minimum header heights grow to fit the largest control across the four panel
types; the one-row/four-row sizing follows these measurements rather than a fixed pixel cap.

## Editing row layouts

Media Source and Preview Asset rows support nested layouts with or without
decorative QWidget wrappers. Preserve functional control names and the
[shared layout section names](../../shared/qt/README.md#editing-panel-row-forms)
when editing in Designer.
