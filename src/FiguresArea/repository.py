from __future__ import annotations

import copy
import json
import math
from dataclasses import asdict, fields
from pathlib import Path
from typing import Any

from FiguresArea.domain import (
    FigureComposition,
    FigureElement,
    FigurePlotSettings,
    PlotCell,
)
from FiguresArea.template_settings import saved_plot_defaults
from FiguresArea.measurements import validated_sizes, FONT_SIZES
from FiguresArea.data_repository import FigureDataRepository
from project.portable_paths import ProjectPaths
from shared.persistence import json_store


class FigureTabsRepository:
    """Project-local persistence boundary for saved FiguresArea compositions."""

    _FILENAME = "figures_area_state.json"
    _VERSION = 7
    _KINDS = {"journal", "presentation", "snapshot_animation", "animation"}

    def __init__(self, state_root: Path) -> None:
        self._path = state_root / self._FILENAME
        self._paths = ProjectPaths(state_root.parent)
        self.data = FigureDataRepository(state_root / "figure_data")

    def save(self, tabs: list[dict[str, Any]], current_index: int | None) -> None:
        records = []
        for tab in tabs:
            record = dict(tab)
            if isinstance(record.get("composition"), FigureComposition):
                record["composition"] = self.composition_payload(record["composition"], data=self.data)
            records.append(self._composition_paths(record, encode=True))
        json_store.write_json(
            self._path,
            {"version": self._VERSION, "tabs": records, "current_index": current_index},
        )

    def load(self) -> tuple[list[dict[str, Any]], int | None]:
        try:
            payload = json.loads(self._path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return [], None
        if not isinstance(payload, dict) or payload.get("version") not in {1, 2, 3, 4, 5, 6, self._VERSION}:
            raise ValueError("Unsupported or invalid saved figure collection.")
        raw_tabs = payload.get("tabs")
        if not isinstance(raw_tabs, list):
            raise ValueError("Invalid saved figure tabs.")
        tabs = [tab for tab in (self._validated_tab(item) for item in raw_tabs) if tab is not None]
        if len(tabs) != len(raw_tabs):
            raise ValueError("Invalid saved figure tab; the collection was not loaded.")
        current_index = payload.get("current_index")
        valid_index = current_index if isinstance(current_index, int) and not isinstance(current_index, bool) else None
        return [self._composition_paths(tab, encode=False) for tab in tabs], valid_index

    def load_compact(self):
        """Migrate large legacy inline datasets before returning documents to Qt."""
        records, index = self.load()
        for record in records:
            settings = self.settings_from_payload(record.get("settings"), figure_kind=record["kind"])
            if settings.layout_version < 2 and record["kind"] != "animation":
                composition = self.composition_from_payload(record.get("composition"), settings=settings)
                if composition is not None:
                    from FiguresArea.page_layout import migrate_page_dimensions
                    composition = migrate_page_dimensions(composition)
                    record["settings"] = self.settings_payload(composition.settings)
                    record["composition"] = self.composition_payload(composition)
        large = False
        for record in records:
            composition = record.get("composition")
            cells = composition.get("plot_cells") if isinstance(composition, dict) else None
            if isinstance(cells, list):
                large |= any(isinstance(cell, dict) and isinstance(cell.get("coordinates"), list)
                             and len(cell["coordinates"]) > 2000 for cell in cells)
        if large:
            from FiguresArea.composition_service import snapshot_composition
            for record in records:
                composition = self.composition_from_payload(
                    record.get("composition"),
                    settings=self.settings_from_payload(record.get("settings"), figure_kind=record["kind"]),
                )
                if composition is not None:
                    record["composition"] = snapshot_composition(composition)
            self.save(records, index)
            return self.load()
        return records, index

    def prepare_tab(self, record):
        """Prepare one selected document without rewriting the saved collection."""
        record = copy.deepcopy(record)
        if record["kind"] == "animation":
            return record
        settings = self.settings_from_payload(record.get("settings"), figure_kind=record["kind"])
        composition = self.composition_from_payload(record.get("composition"), settings=settings)
        if composition is not None:
            from FiguresArea.page_layout import migrate_page_dimensions

            composition = migrate_page_dimensions(composition)
            record["settings"] = self.settings_payload(composition.settings)
            record["composition"] = self.composition_payload(composition, data=self.data)
        return record

    def remove_unused_data(self) -> None:
        """Remove unreferenced owned data only after all readers/writers stop."""
        if not self._path.exists():
            return
        raw = json_store.read_json(self._path)
        if not isinstance(raw, dict) or raw.get("version") != self._VERSION or not isinstance(raw.get("tabs"), list):
            return
        records, _ = self.load()
        if len(records) != len(raw["tabs"]):
            return
        if any(record.get("composition") is not None and not isinstance(record["composition"], dict) for record in records):
            return
        referenced = set()
        snapshot_copies = set()
        for record in records:
            animation = record.get("settings", {}).get("animation", {})
            sources = [animation.get("base_snapshot_path")]
            sources.extend(frame.get("snapshot_path") for frame in animation.get("frames", []) if isinstance(frame, dict))
            snapshot_copies.update(str(Path(self._paths.decode(source)).resolve()) for source in sources if source)
            for frame in animation.get("frames", []):
                reference = frame.get("plot_overrides", {}).get("state", {}).get("preset_metadata", {}).get("data_ref")
                if reference:
                    referenced.add(str(Path(self._paths.decode(reference)).resolve()))
            cells = (record.get("composition") or {}).get("plot_cells", [])
            if not isinstance(cells, list) or any(not isinstance(cell, dict) for cell in cells):
                return
            for cell in cells:
                reference = cell.get("data_ref")
                if reference is not None:
                    if not isinstance(reference, str) or not reference:
                        return
                    referenced.add(str(Path(reference).resolve()))
                reference = cell.get("render_state", {}).get("preset_metadata", {}).get("data_ref")
                if reference:
                    referenced.add(str(Path(reference).resolve()))
                base = cell.get("render_state", {}).get("snapshot_base", {})
                if base.get("data_ref"):
                    referenced.add(str(Path(base["data_ref"]).resolve()))
        for archive in (self.data.root.parent / "figure_snapshots").glob("*.json"):
            if str(archive.resolve()) not in snapshot_copies:
                archive.unlink()
                archive.with_suffix(".png").unlink(missing_ok=True)
                continue
            payload = json_store.read_json(archive)
            reference = (payload.get("figure_snapshot_copy") or {}).get("data_ref") if isinstance(payload, dict) else None
            if reference:
                referenced.add(str(Path(self._paths.decode(reference)).resolve()))
        for path in self.data.root.glob("*.npz"):
            owned = len(path.stem) == 64 and all(c in "0123456789abcdef" for c in path.stem)
            if (owned and str(path.resolve()) not in referenced) or path.name.startswith(".figure-data-"):
                path.unlink(missing_ok=True)

    def _composition_paths(self, tab: dict[str, Any], *, encode: bool) -> dict[str, Any]:
        """Normalize legacy animation settings and project-local references."""
        tab = copy.deepcopy(tab)
        settings = tab.get("settings")
        if isinstance(settings, dict) and "snapshot_animation" in settings:
            legacy_animation = settings.pop("snapshot_animation")
            settings.setdefault("animation", legacy_animation)
        convert = self._paths.encode if encode else self._paths.decode
        composition = tab.get('composition')
        cells = composition.get('plot_cells', []) if isinstance(composition, dict) else []
        for cell in cells if isinstance(cells, list) else []:
            if not isinstance(cell, dict):
                continue
            if isinstance(cell.get('snapshot_path'), str) and cell['snapshot_path']:
                cell['snapshot_path'] = convert(cell['snapshot_path'])
            if isinstance(cell.get('data_ref'), str) and cell['data_ref']:
                cell['data_ref'] = convert(cell['data_ref'])
            self.render_state_paths(cell.get("render_state"), convert)
        animation = tab.get("settings", {}).get("animation", {})
        for frame in animation.get("frames", []):
            self.render_state_paths(frame.get("plot_overrides", {}).get("state"), convert)
        return tab

    @classmethod
    def render_state_paths(cls, state, convert):
        if not isinstance(state, dict):
            return
        for annotation in state.get("pinboard", {}).get("annotations", []):
            if isinstance(annotation, dict) and annotation.get("thumbnail_path"):
                annotation["thumbnail_path"] = convert(annotation["thumbnail_path"])
        paths = state.get("preset_paths")
        if isinstance(paths, dict):
            for key, value in paths.items():
                if isinstance(value, str) and value:
                    paths[key] = convert(value)
        metadata = state.get("preset_metadata")
        if isinstance(metadata, dict) and metadata.get("data_ref"):
            metadata["data_ref"] = convert(metadata["data_ref"])
        base = state.get("snapshot_base")
        if isinstance(base, dict):
            if base.get("data_ref"):
                base["data_ref"] = convert(base["data_ref"])
            cls.render_state_paths(base.get("state"), convert)

    def save_snapshot_copy(self, source: Path, base: dict, directory: Path, *, portable=True) -> Path:
        """Store a figure-owned animation source, separate from Discovery snapshots."""
        import shutil
        from uuid import uuid4
        base = copy.deepcopy(base)
        if portable:
            self.render_state_paths({"snapshot_base": base}, self._paths.encode)
        directory.mkdir(parents=True, exist_ok=True)
        target = directory / f"{uuid4().hex}.json"
        json_store.write_json(target, {"name": base.get("name"), "figure_snapshot_copy": base})
        if source.with_suffix(".png").exists():
            shutil.copyfile(source.with_suffix(".png"), target.with_suffix(".png"))
        return target

    @classmethod
    def settings_payload(cls, settings: FigurePlotSettings) -> dict[str, Any]:
        return asdict(settings)

    @staticmethod
    def composition_payload(composition: FigureComposition, *, data: FigureDataRepository | None = None) -> dict[str, Any]:
        shared = {}
        def point_data(cell):
            reference = data.store(cell, shared=shared) if data is not None else cell.data_ref
            if reference:
                return {"data_ref": reference, "point_count": max(len(cell.coordinates), cell.point_count)}
            return {
                "coordinates": [list(map(float, point)) for point in cell.coordinates],
                "metadata_ids": [int(value) for value in cell.metadata_ids],
                "metadata": {str(key): copy.deepcopy(dict(value)) for key, value in cell.metadata.items()},
            }
        return {
            "plot_cells": [
                {
                    "row": cell.row,
                    "column": cell.column,
                    "snapshot_path": cell.snapshot_path,
                    "snapshot_label": cell.snapshot_label,
                    **point_data(cell),
                    "render_state": copy.deepcopy(cell.render_state),
                    "element_ids": list(cell.element_ids),
                    "size_overrides": dict(cell.size_overrides),
                    "reserved_only": cell.reserved_only,
                }
                for cell in sorted(
                    composition.plot_cells.values(),
                    key=lambda item: (item.row, item.column),
                )
            ],
            "figure_elements": [
                asdict(element)
                for element in sorted(
                    composition.figure_elements.values(),
                    key=lambda item: item.order,
                )
            ],
            "selected_element_id": composition.selected_element_id,
            "next_element_number": composition.next_element_number,
        }

    @classmethod
    def composition_from_payload(
        cls,
        payload: object,
        *,
        settings: FigurePlotSettings,
    ) -> FigureComposition | None:
        if not isinstance(payload, dict):
            return None
        raw_cells = payload.get("plot_cells")
        raw_elements = payload.get("figure_elements")
        if not isinstance(raw_cells, list) or not isinstance(raw_elements, list):
            return None

        composition = FigureComposition(settings=settings)
        for raw_cell in raw_cells:
            cell = cls._plot_cell_from_payload(raw_cell)
            if cell is not None:
                composition.plot_cells[(cell.row, cell.column)] = cell
        if not composition.plot_cells:
            return None

        for raw_element in raw_elements:
            element = cls._figure_element_from_payload(raw_element)
            if element is not None:
                composition.figure_elements[element.element_id] = element
        known_elements = set(composition.figure_elements)
        for cell in composition.plot_cells.values():
            cell.element_ids = [
                element_id for element_id in cell.element_ids if element_id in known_elements
            ]

        selected = payload.get("selected_element_id")
        composition.selected_element_id = (
            selected if isinstance(selected, str) and selected in known_elements else None
        )
        next_number = payload.get("next_element_number")
        if isinstance(next_number, int) and not isinstance(next_number, bool):
            composition.next_element_number = max(next_number, 1)
        return composition

    @classmethod
    def settings_from_payload(cls, payload: object, *, figure_kind: str) -> FigurePlotSettings:
        defaults = saved_plot_defaults(figure_kind)
        if not isinstance(payload, dict):
            return defaults
        payload = dict(payload)
        if "pin_content" not in payload and isinstance(payload.get("pin_thumbnail_visible"), bool):
            payload["pin_content"] = "both" if payload["pin_thumbnail_visible"] else "text"
        # Comparison previously always aligned plots; keep saved layouts intact.
        payload.setdefault('align_plots', payload.get('layout_mode') == 'comparison')
        for name in ('show', 'scope', 'side', 'alignment', 'margin_mm'):
            payload.setdefault('legend_scale_' + name, payload.get('legend_' + name, getattr(defaults, 'legend_' + name)))
        payload.setdefault("layout_version", 1)
        for name in ("cell_padding_mm", "cell_content_padding_mm", "page_padding_mm"):
            value = payload.get(name)
            if isinstance(value, (list, tuple)) and len(value) == 4 and all(
                isinstance(part, (int, float)) and not isinstance(part, bool) and math.isfinite(part) and part >= 0
                for part in value
            ):
                payload[name] = tuple(float(part) for part in value)
            else:
                payload.pop(name, None)
        if "export_dpi" not in payload and "preview_dpi" in payload:
            payload["export_dpi"] = payload["preview_dpi"]
        allowed = {field.name for field in fields(FigurePlotSettings)}
        default_values = asdict(defaults)
        values = {
            name: value
            for name, value in payload.items()
            if name in allowed and cls._matches_setting_type(value, float(default_values[name]) if name in FONT_SIZES else default_values[name])
        }
        for name, choices in {
            "layout_mode": {"custom", "comparison", "compact"},
            "aspect_ratio": {"snapshot", "fit"},
            "pin_content": {"thumbnail", "text", "both"},
            "grid_mode": {"off", "lines", "map"},
            "main_title_location": {"top", "left", "right", "bottom"},
            "main_title_alignment": {"left", "center", "right"},
            "subtitle_location": {"top", "left", "right", "bottom"},
            "subtitle_alignment": {"left", "center", "right"},
            "legend_side": {"", "auto", "left", "right", "top", "bottom"},
            "legend_order": {"categories_first", "scales_first"},
            "legend_alignment": {"start", "center", "end"},
            "legend_scope": {"auto", "global", "per_plot"},
            "legend_scale_scope": {"auto", "global", "per_plot"},
            "legend_scale_side": {"auto", "left", "right", "top", "bottom"},
            "legend_scale_alignment": {"start", "center", "end"},
            "legend_location": {
                "upper right",
                "upper left",
                "lower right",
                "lower left",
                "center right",
                "center left",
                "upper center",
                "lower center",
            },
            "subplot_caption_alignment": {"left", "center", "right", "justify"},
        }.items():
            if name in values and values[name] not in choices:
                values.pop(name)
        try:
            return FigurePlotSettings(**{**asdict(defaults), **values})
        except (TypeError, ValueError):
            return defaults

    @staticmethod
    def _matches_setting_type(value: object, default: object) -> bool:
        if isinstance(default, bool):
            return isinstance(value, bool)
        if isinstance(default, int):
            return isinstance(value, int) and not isinstance(value, bool)
        if isinstance(default, float):
            return isinstance(value, (int, float)) and not isinstance(value, bool)
        return isinstance(value, type(default))

    @classmethod
    def _validated_tab(cls, value: object) -> dict[str, Any] | None:
        if not isinstance(value, dict):
            return None
        kind = value.get("kind")
        title = value.get("title")
        if kind not in cls._KINDS or not isinstance(title, str) or not title.strip():
            return None
        normalized_kind = "animation" if kind == "snapshot_animation" else kind
        return {
            "kind": normalized_kind,
            "title": title.strip(),
            "settings": value.get("settings"),
            "composition": value.get("composition"),
        }

    @staticmethod
    def _plot_cell_from_payload(payload: object) -> PlotCell | None:
        if not isinstance(payload, dict):
            return None
        row = payload.get("row")
        column = payload.get("column")
        if not isinstance(row, int) or isinstance(row, bool):
            return None
        if not isinstance(column, int) or isinstance(column, bool):
            return None
        coordinates: list[tuple[float, float]] = []
        for point in payload.get("coordinates", []):
            if not isinstance(point, (list, tuple)) or len(point) < 2:
                continue
            try:
                coordinates.append((float(point[0]), float(point[1])))
            except (TypeError, ValueError):
                continue
        metadata_ids = [
            int(value)
            for value in payload.get("metadata_ids", [])
            if isinstance(value, int) and not isinstance(value, bool)
        ]
        metadata: dict[int, dict[str, str]] = {}
        raw_metadata = payload.get("metadata")
        if isinstance(raw_metadata, dict):
            for raw_id, raw_values in raw_metadata.items():
                if not isinstance(raw_values, dict):
                    continue
                try:
                    metadata_id = int(raw_id)
                except (TypeError, ValueError):
                    continue
                metadata[metadata_id] = {
                    str(key): "" if value is None else str(value)
                    for key, value in raw_values.items()
                }
        render_state = payload.get("render_state")
        element_ids = payload.get("element_ids")
        point_count = payload.get("point_count", len(coordinates))
        if not isinstance(point_count, int) or isinstance(point_count, bool):
            point_count = len(coordinates)
        return PlotCell(
            row=row,
            column=column,
            snapshot_path=(
                str(payload["snapshot_path"])
                if payload.get("snapshot_path") is not None
                else None
            ),
            snapshot_label=(
                str(payload["snapshot_label"])
                if payload.get("snapshot_label") is not None
                else None
            ),
            size_overrides=validated_sizes(payload.get("size_overrides")),
            reserved_only=payload.get("reserved_only") is True,
            coordinates=coordinates,
            metadata_ids=metadata_ids,
            metadata=metadata,
            data_ref=str(payload["data_ref"]) if payload.get("data_ref") else None,
            point_count=max(point_count, 0),
            render_state=copy.deepcopy(render_state) if isinstance(render_state, dict) else {},
            element_ids=[
                str(value) for value in element_ids
                if isinstance(value, str)
            ] if isinstance(element_ids, list) else [],
        )

    @staticmethod
    def _figure_element_from_payload(payload: object) -> FigureElement | None:
        if not isinstance(payload, dict):
            return None
        element_id = payload.get("element_id")
        kind = payload.get("kind")
        direction = payload.get("direction")
        if not isinstance(element_id, str) or not element_id:
            return None
        if kind not in {"main_title", "plot_title", "legend", "caption"}:
            return None
        if direction not in {"top", "left", "right", "bottom"}:
            return None
        source_cell = payload.get("source_cell")
        source = None
        if isinstance(source_cell, (list, tuple)) and len(source_cell) == 2:
            if all(isinstance(value, int) and not isinstance(value, bool) for value in source_cell):
                source = (int(source_cell[0]), int(source_cell[1]))
        try:
            return FigureElement(
                legend_type=str(payload.get("legend_type", "all")),
                source_cells=tuple(tuple(key) for key in payload.get('source_cells', [])
                    if isinstance(key, (list, tuple)) and len(key) == 2 and all(type(part) is int for part in key)),
                element_id=element_id,
                kind=kind,
                direction=direction,
                text=str(payload.get("text") or ""),
                source_cell=source,
                visible=bool(payload.get("visible", True)),
                font_family=str(payload.get("font_family") or "DejaVu Sans"),
                font_size=float(payload.get("font_size", 10.0)),
                alignment=str(payload.get("alignment") or "center"),
                line_spacing=float(payload.get("line_spacing", 1.25)),
                order=int(payload.get("order", 0)),
                auto_text=bool(payload.get("auto_text", True)),
                caption_generated=bool(payload.get("caption_generated", False)),
                rich_text=(
                    str(payload["rich_text"])
                    if payload.get("rich_text") is not None
                    else None
                ),
            )
        except (TypeError, ValueError):
            return None
