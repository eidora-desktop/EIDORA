# Discovery forms

`discovery_area.ui` hosts the canvas and panels. `pins_settings.ui`,
`tooltip_settings.ui` and `previews_settings.ui` define the
separate layer-settings windows. Other forms own filters, projections and dialogs.

`new_projection_dialog.ui` owns projection setup and its compact memory assessment.
It follows Run Clustering's scrollable form, spacing, headerless parameter tables
and separate action footer. Open at a compact height that fits normal controls
for all methods. Only expanding Advanced grows the window; collapsing it restores
the compact height. Cap expansion to the available screen and scroll long lists.
Method edits, defaults and assessment feedback do not resize the window. Both
tables fit their rows inside the outer scroll area.
Match Run Clustering’s footer spacing: hidden assessment and name-error messages
reserve no space; visible messages use their content height. Name errors appear
in the footer above the actions. Long assessment messages scroll within a bounded
text box. Keep the action buttons anchored at the bottom as the form absorbs
changes in footer height.
`save_group_options.ui` supplies membership counts and Include filtered to the
shared `shared/qt/ui/name_dialog.ui` Save Group dialog. Its naming field and buttons
use the same form as presets, snapshots and rename actions. The controller hides
the checkbox only when no excluded members exist;
it remains visible and editable in Designer.

Preserve object names used by controllers and semantic `iconName` properties.
Settings above the native canvas use top-level transient windows; putting those
forms back into child overlays can break stacking. See [source rules](../../README.md).
