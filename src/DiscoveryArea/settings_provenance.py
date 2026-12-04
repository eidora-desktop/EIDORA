"""Report saved Discovery settings without evaluating filters or coordinates."""
from __future__ import annotations

from shared.methods_report import CitationRecord, MethodsReport, eidora_citation_payload, _value, setting_rows
from eidora_version import __version__


def settings_report(label: str, *, filters: dict | None = None, slicer: dict | None = None,
                    transform: dict | None = None) -> MethodsReport:
    sentences, captions, rows, overview = [], [], [], []
    if transform is not None:
        snap = transform.get("snap_percent", 0)
        spacing = transform.get("minimum_spacing", 0)
        if snap:
            sentences.append(f"EIDORA Grid transform was applied at {snap}% with {transform.get('grid_aspect_preset', 'free')} aspect.")
            captions.append("Point positions were adjusted toward a grid.")
            overview.append(("Layout adjustment", f"Grid at {snap}%"))
        if spacing:
            sentences.append(f"EIDORA No Overlap was applied with minimum spacing {spacing} in normalized projection units.")
            captions.append("Point positions were adjusted to prevent overlap.")
            overview.append(("Layout adjustment", "No Overlap"))
        rows.extend((f"Transform / {key.replace('_', ' ')}", _value(value)) for key, value in transform.items())
    for name, state in (("Filters", filters), ("Slicer", slicer)):
        if state is None:
            continue
        enabled = state.get("enabled", bool(state))
        if enabled:
            if name == "Filters":
                description = "Display filtering was applied after projection."
                overview.append(("Selection after projection", str(state.get("name") or "Display filter")))
            else:
                column = str(state.get('column') or 'recorded field')
                if column.startswith(("group:", "group-set:")):
                    column = "recorded groups"
                values = state.get("values") or []
                selected = ", ".join(str(value) for value in values) if len(values) <= 6 else f"{len(values)} selected values"
                description = f"The displayed subset was selected by {column}" + (f" ({selected})" if selected else "") + " after projection."
                overview.append(("Selection after projection", column + (f": {selected}" if selected else "")))
            sentences.append(description)
            captions.append(description)
        rows.extend(setting_rows(name, state) if state else [])
        if not state:
            rows.append((name, "No settings recorded"))
    return MethodsReport(f"{label} — Methods and Citations", " ".join(sentences), tuple(rows),
                         (CitationRecord.from_payload(eidora_citation_payload()),),
                         (("Report generated with EIDORA", __version__),), scope=f"Display settings: {label}",
                         caption_summary=" ".join(captions), overview_rows=tuple(overview))


def view_caption(context: dict, *, appearance: dict, filters: dict, slicer: dict, transform: dict) -> str:
    """Describe small saved display settings without evaluating data or filters."""
    sentences = [str(context.get("projection") or "")]
    groups = context.get("groups") or {}
    for channel, label in (("point_colors", "Colors"), ("border", "Border colors")):
        style = appearance.get(channel) or {}
        if channel == "border" and not (style.get("width") or style.get("width_mode") == "mapped"):
            continue
        column = str(style.get("column") or "")
        mode = style.get("appearance_mode")
        if mode == "uniform" or column in {"", "Global"}:
            continue
        if mode == "conditional" or style.get("custom"):
            sentences.append(f"{label} indicate categories defined by display rules.")
        elif column.startswith("group-set:"):
            group = groups.get(column.removeprefix("group-set:")) or {}
            sentences.append(f"{label} indicate {group.get('description') or 'recorded groups'}.")
            if group.get("caption"):
                sentences.append(group["caption"])
        elif column.startswith("group:"):
            sentences.append(f"{label} indicate membership in a saved group.")
        else:
            sentences.append(f"{label} indicate {column}.")
    point = appearance.get("point") or {}
    if point.get("size_mode") == "mapped" and point.get("size_column"):
        sentences.append(f"Point size indicates {point['size_column']}.")
    settings = settings_report("View", filters=filters, slicer=slicer, transform=transform)
    sentences.append(settings.caption_text())
    return " ".join(dict.fromkeys(sentence for sentence in sentences if sentence))
