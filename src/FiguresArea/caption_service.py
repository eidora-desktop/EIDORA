"""Draft captions from frozen analysis facts and each figure's current display."""
from __future__ import annotations

from dataclasses import replace

from DiscoveryArea.settings_provenance import view_caption
from shared.methods_report import MethodsReport, combine_reports, _mapping


def panel_references(cells, *, letters=True):
    """One stable reading order for rendered panel labels and caption references."""
    references = {}
    for key, cell in sorted(cells.items()):
        if cell.reserved_only:
            continue
        number, label = len(references) + 1, ''
        while number:
            number, remainder = divmod(number - 1, 26)
            label = chr(65 + remainder) + label
        references[key] = label if letters else f'{cell.row + 1},{cell.column + 1}'
    return references


def figure_caption_report(sources, *, references=None) -> MethodsReport:
    sources = sorted(sources, key=lambda source: (source[0].row, source[0].column))
    if references is None:
        references = panel_references({(cell.row, cell.column): cell for cell, _ in sources})
    reports, captions = [], {}
    for cell, report in sources:
        if cell.reserved_only:
            continue
        state = cell.render_state
        warnings = list(report.warnings)
        if report.caption_context.get("projection"):
            transform = _mapping(state.get("transform"))
            projection = _mapping(state.get("snapshot_projection"))
            if projection and "transform" in projection:
                transform = _mapping(projection["transform"])
            else:
                transform = _mapping(transform.get("transform", transform))
            caption = view_caption(report.caption_context, appearance=_mapping(state.get("appearance")),
                                   filters=_mapping(state.get("filters")), slicer=_mapping(state.get("slicer")),
                                   transform=transform)
            for channel in ("point_colors", "border"):
                style = _mapping(_mapping(state.get("appearance")).get(channel))
                column = str(style.get("column") or "")
                if column.startswith("group-set:") and column.removeprefix("group-set:") not in report.caption_context.get("groups", {}):
                    warnings.append("A displayed group has no saved clustering methods; review its attribution.")
        else:
            caption = report.caption_text()
            warnings.append("This older report describes the source snapshot; review subsequent figure-specific edits.")
        reports.append(replace(report, warnings=tuple(warnings)))
        caption = ' '.join(caption.split())
        if caption:
            captions.setdefault(caption, []).append(references[(cell.row, cell.column)])
    combined = combine_reports("Figure", reports)
    text = " ".join(
        (f"({'; '.join(panels)}) " if len(references) > 1 else "") + caption
        for caption, panels in captions.items()
    )
    return replace(combined, caption_summary=text)
