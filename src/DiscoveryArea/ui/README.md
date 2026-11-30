# Discovery forms

`discovery_area.ui` hosts the canvas and panels. `pins_settings.ui`,
`tooltip_settings.ui` and `previews_settings.ui` define the
separate layer-settings windows. Other forms own filters, projections and dialogs.

`new_projection_dialog.ui` owns projection setup and its compact memory assessment.
It follows the transfer/run family: 16-pixel padding, 12-pixel section gaps, a system-size context
heading, source/filter and method/name grids with labels above controls, and
headerless label/editor tables under Parameters and Advanced headings in one
shared scroll area. Start at 600 pixels wide with a 180-pixel parameter viewport;
fit tables to their rows and let only the shared area scroll vertically. Hide
empty sections. Its Ignored vertical size policy lets the outer form shrink;
initial sizing includes its explicit minimum height. Extra window height goes
to the parameter viewport without stretching descriptions. Defaults resets both
tables while preserving source/name choices. It sits on the left of the fixed
footer, outside every scroll area, with Cancel and Create Projection adjacent on
the right below the outcome and quiet separator.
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
