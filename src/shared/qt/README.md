# Shared Qt helpers

`logging.configure_multimedia_logging` suppresses routine multimedia debug/info
output during desktop startup while retaining playback warnings and errors.

`tooltip_style.py` sets interface tooltip delays to 1,000 ms, including when
moving between controls. It wraps the application style and view-local Fusion
styles without changing their drawing or sizing. Discovery item previews use
their existing custom hover handling and are unaffected.

`tooltips.install_tooltip_visibility` checks repeated label, progress and item-view
text at hover time. Fully visible values do not open tooltips; clipped values
retain their full text. Item geometry includes decorations, checkboxes, wrapping
and the visible viewport. Additional explanations and warnings remain available.
The check does not alter model data, accessible names or Discovery previews.

`ui_loader.py` loads Designer forms, semantic icons and surface roles.
`theme.py` follows light/dark palettes; `icons.py` refreshes tinted pixmaps on
palette changes. Row hover/selection and enabled button hover/pressed/checked
states use paired neutral background/text colors from one application stylesheet.
Named `surfaceRole` backgrounds use that same stylesheet, including detached
settings windows and embedded cards, so native palette repolishing cannot leave
their painted backgrounds in the previous mode. Palettes retain the same surface
colors for custom painting; forms need no cached background styles.
Document-mode tabs have transparent strips without a base line in both themes.
Their colors match the custom button tabs: group surfaces and grid borders for
inactive tabs, selection surfaces and stronger control borders on hover/selection.
The naming box and Discovery layer settings share `overlay_shadow.OverlayShadow`,
with opaque bordered frames inside transparent 22 px margins. The naming box
uses `surfaceRole="overlay"`; Discovery uses `group` for the outer box and `panel`
for the inner groups. The shadow follows live palette changes.
Theme tokens have explicit names; headers, selection, and combo boxes share one
primary text color. Active controls use a stronger border than decorative grids.
Designer labels can declare `textRole="primary"`, `textRole="secondary"`, or
`textRole="error"`. Primary text can also be applied to item views.
Semantic button icons keep their tint in all enabled states. `activity.py` owns
busy indicators; `deferred.py` defers actions.
`panel_controller.py`, `widgets.py`, and `item_views.py` provide small UI helpers.

- Defer dialogs/tree rebuilds triggered by combo/item signals until the event returns.
- Use one deletion strategy. Do not combine `WA_DeleteOnClose` with `deleteLater()`.
- Load transient modal dialogs unparented, set modality plus the main window's
  native transient owner, and disconnect captured handlers after `exec()` so
  hidden dialogs do not survive or float above other applications.
- Worker completion owns deletion; controller cleanup only releases references.
- Apply icon color at the form root and preserve semantic `iconName` properties.
- Keep item-view spacing and intentional row-background overrides in Designer.
  Shared selection rules live at application level and do not replace these styles. Nonselectable control lists can suppress native row
  hover/selection backgrounds in Designer without disabling their child controls.

Keep feature computation and persistence out of these helpers.

## Pop-up menus

Pop-up menus use the same overlay background as the naming box in both themes,
with neutral selection, secondary disabled text, and subtle grid-colored separators.
Combo-box drop-down lists use this overlay background too; their closed controls
retain the existing styling.

Keep menu construction explicit in the owning controller. Use the same relative
order when an action appears in both a panel menu and an object context menu:

- Primary actions first, then Rename/configuration, Export, and Methods & Citations
  or other information. Short sets of secondary actions can share one group.
- Panel menus put create/import/load actions before actions on the current selection.
- Keep removal, deletion, unlinking, discard, and overwrite actions in the final
  group, separated from preceding actions. A single-action menu needs no separator.
- Job menus put available execution controls first. Cancel controls an ongoing job;
  dismissal/discard/removal belongs last. Preserve state-dependent availability.
- Preset menus use `Apply Preset` (submenu), then `Save as Preset…`. Saved choices
  stay together; `Manage Presets…` follows a separator inside the submenu.
- Choice menus keep related options together, use checkmarks for state, and retain
  meaningful numeric, spatial, or domain ordering.

Separate changes of purpose or target, not every command. Omit leading, trailing,
consecutive, and empty-group separators, including when actions are hidden.
Use title capitalization and the Unicode ellipsis `…` for actions opening a dialog
or confirmation. Submenu headings have no ellipsis. Immediate actions have none.
Describe destructive scope explicitly: project deletion is `Delete From Disk…`.
Preserve callbacks, confirmation behavior, native menu roles, and Qt text-edit menus.

## Lightweight accessibility

- Keep ordinary Qt keyboard behavior and a logical Tab order in Designer forms.
  `keyboard_focus.py` enables a solid neutral button outline for keyboard
  navigation, including on checked buttons, in both themes. Other controls use
  a lightweight Qt focus frame without changing geometry. Automatic startup
  focus leaves the outline hidden until keyboard navigation starts.
  Mouse presses hide the outline, and pointer movement leaves it visible.
- Workspace navigation opts into `tabAllButtons` on its exclusive button group
  so each enabled workspace has a Tab stop. Tab leaves the metadata and media
  sources tables; arrow keys continue to navigate their contents.
- Scope canvas key handlers to their visible, active workspace, and leave Space
  available to focused buttons, checkboxes, and other standard controls.
- Give icon-only controls concise `accessibleName` properties; associate text
  labels with inputs using Designer buddies. Tooltips supplement these names.
- Provide a click or keyboard route to essential hover and drag actions. Return
  focus to the initiating control when dismissing a keyboard-opened popover.
- Respect system fonts and check layouts with larger text. Avoid conveying
  important state through color alone; retain text, checkmarks, or other indicators.
- Check changed workflows with the keyboard. Use platform screen readers for
  manual validation before claiming screen-reader support for a workflow.

These are incremental UI rules, not a separate accessibility mode. Custom
visualizations need their own interaction design; do not create one widget or
accessibility object per plotted point as part of routine UI maintenance.

`panel_rows.PanelRowHeader` sizes the Designer-owned two-line headers shared by
Media Sources, Preview Assets, Models and Vector Data. An application-owned
measurement group shares the largest natural control height across live rows,
including hidden actions, and elides secondary summaries. Rows, header lines and
buttons have no fixed height cap. Shared minimum heights and item size hints
reserve both lines across states, while native button sizing stays intact.
Font, style and layout changes update the measurements; shrinking controls or
removing rows releases the extra space. The group holds only weak row references.
Header layouts reserve full widget rectangles, including native button and
progress-bar edges, so macOS layout margins cannot clip nested action groups.
Each item view coalesces size-hint changes into a deferred layout, after card
contents settle, so subsequent rows move without overlaps or stale gaps.
Progress fills the second line up to its right-aligned controls. The list-colored
outer wrapper keeps a six-pixel gap separate from the colored card. Feature controllers retain action and expansion ownership.

### Editing panel row forms

The four row forms can use nested layouts directly or place those layouts inside
decorative widgets. `panel_rows.section_widget` reuses an existing host or gives
a nested layout a runtime widget for visibility and minimum header sizing. It
preserves the layout's margins, order, stretch and alignment; it never rewrites
the `.ui` file. Decorative widget names are not controller bindings.

Keep the functional controls' `objectName` and widget types (labels, progress
bars, buttons, tables and tabs). Also keep these layout section names:

- `layout_card_root`, `layout_row_header`, `layout_header`, `layout_summary`
- `layout_progress` for the bar and its controls
- `layout_row_details` in expandable Preview Assets and Vector Data cards
- `layout_actions` for Media Source title actions

These are the explicit Python/UI contract; renaming or deleting one requires
updating its controller too. Within these sections, change arrangement, spacing
and styling in Designer normally. Shared header sizing still reserves two lines
that can grow to fit the controls. Preserve `iconName` and `surfaceRole` properties.
Validate edits with `tests/gui/test_ui_loading.py` and
`tests/unit/test_shared_panel_rows.py`; the latter exercises both wrapper-based
and layout-only forms through idle, running and expanded states in both themes.

`item_views.configure_checkable_item_view` applies a view-local Fusion style so
checkable trees/lists paint indicators at the same positions used for clicking,
including on macOS. Presets and Canvas Layers share this helper.

`item_views.configure_parameter_checkbox` gives parameter-table checkbox widgets
the same owned Fusion style for indicator drawing, sizing, and hit-testing.
Cell widgets do not inherit the table style. Apply it to nullable checkbox
editors too; avoid partial `QCheckBox::indicator` stylesheets. Parameter forms
own NoSelection, NoFocus and NoEditTriggers with standard alternating rows;
the shared theme applies hover highlighting only to selectable views.
`fit_parameter_table_rows` uses the standard Qt row height, growing only to
fit cell editors without extra padding. Embedded editors retain keyboard focus.

## Naming and renaming

`name_dialog.py` owns the shared `ui/name_dialog.ui` popover. Use `prompt_name`
for naming and renaming; it returns a trimmed name and an acceptance flag.
Its `overlay` surface uses `#4B4A4C` in dark mode and preserves the light-mode
panel color (`#ECEDEE`).
The compact box has no title bar and centers on the click when opened. Keep its
top-left position when feedback or controls change; move only as needed to keep
growing contents within the borders. Clamp it to the
invoking window’s visible client area and the screen’s available area, including
when a warning changes its size. If the window is too small, use screen bounds
so the controls remain accessible. The opaque Designer frame keeps its square
border inside a translucent 22 px outer margin. A Qt drop shadow uses 18 px blur,
2 px downward offset, and black at alpha 130 in dark mode or 75 in light mode;
native shadows remain disabled to avoid a double outline. Positioning includes
the shadow margin, and clicks in that margin dismiss the popup. Escape and
outside clicks cancel. Pass a global `QPoint` as `anchor` for an explicit anchor
(such as a control position when activated from the keyboard).

The shared input paints an explicit themed background and border so its frame
does not depend on native macOS painting inside the frameless popup.

The field is always labeled `name:` and its row stays top-aligned. Reserve the
second row for warnings or feature options, leaving it empty when unused. Lasso
group options keep the point count on the left and Include filtered on the right.
Pass `existing_names` from the relevant
scope, excluding the item being renamed. A sequence captures the available
names at opening; a callable can return current names from in-memory state.
Duplicate checks ignore case and repeated/outer whitespace by default. Blank
or duplicate names disable Save/Rename; duplicates display inline red text.
Use `normalize` when storage has its own name rules, for example
`PresetRepository.label_key` for presets and snapshots. Validation runs again
on acceptance. Additional feature validation can return an error via `validate`;
services remain responsible for final persistence checks.

```python
name, accepted = name_dialog.prompt_name(
    "Rename Group", text=current.name, accept_text="Rename",
    existing_names=[group.name for group in siblings if group.group_id != current.group_id],
)
```

Use `NameDialogController` for save callbacks that must keep the box open on
errors, or for a reusable nonblocking prompt. Call `dispose` at nonblocking
shutdown; `exec` disconnects its handlers automatically. Feature-specific controls
can be supplied as a Designer-owned options widget, as in Save Group. Keep the
shared name field, error label and buttons in this one form. General text editing
and multi-field creation dialogs keep their existing forms. Setup forms use the
same pure-Python `shared.naming.name_error` function (directly or through their
service/repository validator) for blank and duplicate names, and show errors
inline. Include queued output names in the scope and exclude the current item
when renaming or replacing it. Nearest-neighbor group saving uses the shared
box and leaves save errors visible until corrected or cancelled.

`message_dialogs.show_error` keeps recovery guidance visible and technical errors in
expandable details. Short validation messages remain visible. `confirm_action`
names the action, defaults to Cancel, and preserves existing confirmation return
codes. Error and confirmation dialogs are unparented and application-modal.

`widgets.fit_parameter_dialog_to_contents` fits fixed setup and footer fields
around one scrolling parameter tree. Run dialogs have no outer scroll area;
resizing gives the remaining space to the parameter view. The tree has an
Expanding vertical policy, and the window minimum includes wrapped setup text
so the footer cannot clip the tree at narrow widths.

`parameter_layout` gives run dialogs one Designer-owned `tree_parameters` view
with Basic and Advanced groups. It uses the same Parameter/Value headers as
Figure Settings. When only one section has visible parameters, its rows appear
directly without a section heading or tree indentation. Changing parameter
availability restores grouping without replacing editors.
The interactive divider shares the available viewport width
between both columns and retains that proportion when the view is resized.
Horizontal scrolling is disabled. A non-transient scrollbar style keeps a visible track outside
the editors on every platform; numeric controls follow their column width.
The tree owns scrolling, and wheel events over cell editors scroll the view
without changing numeric values. Keyboard focus brings the current row into view.
