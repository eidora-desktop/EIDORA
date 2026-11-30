from __future__ import annotations

import csv
import json
from collections import defaultdict
from dataclasses import dataclass, replace
from pathlib import Path
import re
from xml.etree import ElementTree

from MetadataArea.domain import (
    MetadataColumn,
    MetadataGroup,
    MetadataGroupExportDestination,
    MetadataGroupExportLayout,
    MetadataGroupExportPreview,
    MetadataGroupExportRequest,
    MetadataGroupExportResult,
    MetadataGroupSet,
    MetadataGroupSetMode,
    MetadataGroupSetView,
)
from MetadataArea.group_repository import MetadataGroupRepository
from MetadataArea.repository import MetadataRepository
from MetadataArea.values import display_value
from project.item_repository import ItemRepository


class MetadataGroupService:
    """Application behavior for metadata group sets and memberships."""

    def __init__(
        self,
        repository: MetadataGroupRepository,
        metadata_repository: MetadataRepository,
    ) -> None:
        self._repository = repository
        self._metadata_repository = metadata_repository

    def publish_exclusive_groups(self, connection, name, producer_key, assignments):
        return self._repository.publish_exclusive_groups(connection, name, producer_key, assignments)

    def list_group_sets(self) -> list[MetadataGroupSet]:
        return self._repository.list_group_sets()

    def list_groups(self, group_set_id: str | None = None) -> list[MetadataGroup]:
        return self._repository.list_groups(group_set_id)

    def list_metadata_columns(self) -> list[MetadataColumn]:
        return self._metadata_repository.list_columns()

    def group_set_member_count(self, group_set_id: str) -> int:
        return self._repository.group_set_member_count(group_set_id)

    def create_group_set(self, name: str, mode: str | MetadataGroupSetMode) -> MetadataGroupSet:
        try:
            resolved_mode = mode if isinstance(mode, MetadataGroupSetMode) else MetadataGroupSetMode(str(mode))
        except ValueError as exc:
            raise ValueError(f"Unsupported group set mode: {mode}") from exc
        return self._repository.create_group_set(name, resolved_mode)

    def create_group(self, group_set_id: str, name: str) -> MetadataGroup:
        return self._repository.create_group(group_set_id, name)

    def ensure_producer_group_set(
        self, name: str, mode: str | MetadataGroupSetMode, producer_key: str
    ) -> MetadataGroupSet:
        resolved_mode = mode if isinstance(mode, MetadataGroupSetMode) else MetadataGroupSetMode(str(mode))
        return self._repository.ensure_producer_group_set(name, resolved_mode, producer_key)

    def ensure_producer_group(
        self,
        group_set_id: str,
        name: str,
        producer_key: str,
        *,
        rename_existing: bool = False,
    ) -> MetadataGroup:
        return self._repository.ensure_producer_group(
            group_set_id, name, producer_key, rename_existing=rename_existing
        )

    def delete_producer_group(self, producer_key: str) -> None:
        self._repository.delete_producer_group(producer_key)

    def rename_group_set(self, group_set_id: str, name: str) -> None:
        self._repository.rename_group_set(group_set_id, name)

    def rename_group(self, group_id: str, name: str) -> None:
        self._repository.rename_group(group_id, name)

    def delete_group_set(self, group_set_id: str) -> None:
        repository = self._clustering_repository()
        result = repository.for_group_set(group_set_id)
        if result is not None:
            repository.delete_with_group_set(result["id"], group_set_id)
        else:
            self._repository.delete_group_set(group_set_id)

    def delete_group(self, group_id: str) -> None:
        group_set_id = self._repository.group_set_id_for_group(group_id)
        repository = self._clustering_repository()
        result = repository.for_group_set(group_set_id)
        if result is not None:
            repository.delete_subgroup(result["id"], group_id)
        else:
            self._repository.delete_group(group_id)

    def list_nearest_neighbor_groups(self) -> list[MetadataGroup]:
        """Read saved NN snapshots by ownership, independent of editable labels."""
        group_set_ids = {
            group_set.group_set_id for group_set in self.list_group_sets()
            if group_set.producer_key == "nearest-neighbor-set"
        }
        if not group_set_ids:
            return []
        return [group for group in self.list_groups() if group.group_set_id in group_set_ids]

    def list_panel_group_sets(self, project) -> list[MetadataGroupSetView]:
        """Show published clusters and projection-owned lasso groups only."""
        group_sets = self.list_group_sets()
        if not group_sets:
            return []
        clustering_ids = {
            result["group_set_id"] for result in self._clustering_repository().list()
            if result.get("group_set_id")
        }
        from DiscoveryArea.repository import DiscoveryRepository

        projection_labels = {
            option.scope: option.label
            for option in (DiscoveryRepository().list_discovery_options(project) if project is not None else [])
        }
        children_by_set = defaultdict(list)
        for group in self.list_groups():
            children_by_set[group.group_set_id].append(group)
        result = []
        for group_set in group_sets:
            is_clustering = group_set.group_set_id in clustering_ids
            is_lasso = group_set.producer_key.startswith("polygon-area-set:")
            if not is_clustering and not is_lasso:
                continue
            children = children_by_set[group_set.group_set_id]
            if not is_clustering:
                children = [group for group in children if group.producer_key.startswith("polygon-area:")]
                if not children:
                    continue
                scope = group_set.producer_key.removeprefix("polygon-area-set:")
                # Preserve saved groups when their projection is unavailable.
                label = projection_labels.get(scope, group_set.name.removeprefix("Areas: "))
                group_set = replace(group_set, name=label)
            count = self._repository.group_set_member_count(
                group_set.group_set_id,
                producer_prefix=None if is_clustering else "polygon-area:",
            )
            result.append(MetadataGroupSetView(group_set, tuple(children), count, is_clustering))
        return sorted(result, key=lambda entry: entry.group_set.name.casefold())

    def list_export_group_sections(self, project=None) -> dict[str, list[MetadataGroupSetView]]:
        """Use panel labels while retaining older custom groups for export."""
        sections = {name: [] for name in ("Clusters", "Manual Groups", "Nearest Neighbors", "Other Groups")}
        included = set()
        panel_labels = {}
        for entry in self.list_panel_group_sets(project):
            sections["Clusters" if entry.is_clustering else "Manual Groups"].append(entry)
            included.update(group.group_id for group in entry.groups)
            panel_labels[entry.group_set.group_set_id] = entry.group_set.name
        groups_by_set = defaultdict(list)
        for group in self.list_groups():
            if group.group_id not in included:
                groups_by_set[group.group_set_id].append(group)
        for group_set in self.list_group_sets():
            groups = groups_by_set[group_set.group_set_id]
            if not groups:
                continue
            section = "Nearest Neighbors" if group_set.producer_key == "nearest-neighbor-set" else "Other Groups"
            label = panel_labels.get(group_set.group_set_id, group_set.name.removeprefix("Areas: "))
            sections[section].append(MetadataGroupSetView(
                replace(group_set, name=label), tuple(groups),
                self.group_set_member_count(group_set.group_set_id), False,
            ))
        return {section: entries for section, entries in sections.items() if entries}

    def clustering_result(self, group_set_id: str):
        return self._clustering_repository().for_group_set(group_set_id)

    def _clustering_repository(self):
        from EmbeddingsArea.clustering.repository import ClusteringRepository

        return ClusteringRepository(self._repository.database_path)

    def save_memberships(
        self,
        group_id: str,
        metadata_ids: list[int] | tuple[int, ...],
        operation: str = "replace",
    ) -> int:
        valid_ids = set(ItemRepository(self._metadata_repository.database_path).active_ids())
        requested = {int(value) for value in metadata_ids}
        return self._repository.apply_memberships(group_id, requested & valid_ids, operation)

    def clear(self) -> None:
        self._repository.clear()

    def preview_export(self, request: MetadataGroupExportRequest, *, limit: int = 25,
                       project=None) -> MetadataGroupExportPreview:
        plan = self._prepare_export(request, project)
        limit = max(0, min(int(limit), 25))
        rows = plan.rows[:limit]
        if request.layout == MetadataGroupExportLayout.GROUPS_WITH_MEMBERS:
            rows = [{**row, "members": row["members"][:limit]} for row in rows]
        return MetadataGroupExportPreview(
            valid=not plan.errors,
            messages=tuple(plan.errors),
            selected_group_count=len(plan.groups),
            membership_count=sum(len(ids) for ids in plan.memberships_by_id.values()),
            distinct_member_count=len(plan.memberships_by_id),
            overlap_count=sum(len(ids) > 1 for ids in plan.memberships_by_id.values()),
            output_row_count=len(plan.rows),
            output_columns=plan.output_columns,
            conflicting_columns=plan.conflicting_columns,
            rows=tuple(tuple(row.get(column, "") for column in plan.output_columns)
                       for row in rows),
            text=self._structured_export_text(request, rows, plan.output_columns)
                if request.destination == MetadataGroupExportDestination.FILE
                and request.export_format.lower() in {"json", "xml"} else "",
        )

    def export_groups(self, request: MetadataGroupExportRequest, *, project=None) -> MetadataGroupExportResult:
        plan = self._prepare_export(request, project)
        if plan.errors:
            raise ValueError("\n".join(plan.errors))
        output = None
        if request.destination == MetadataGroupExportDestination.METADATA:
            updates = {
                metadata_id: {column: value if isinstance(value, list) else str(value)
                              for column, value in row.items()}
                for metadata_id, row in zip(plan.metadata_ids, plan.rows, strict=True)
            }
            self._metadata_repository.merge_add_columns(updates, list(plan.output_columns), "")
        else:
            output = Path(request.destination_path).expanduser().with_suffix(f".{request.export_format.lower()}")
            output.parent.mkdir(parents=True, exist_ok=True)
            if request.export_format.lower() in {"json", "xml"}:
                output.write_text(self._structured_export_text(request, plan.rows, plan.output_columns) + "\n", encoding="utf-8")
            else:
                with output.open("w", encoding="utf-8", newline="") as handle:
                    writer = csv.DictWriter(handle, fieldnames=plan.output_columns,
                                            delimiter="," if request.export_format.lower() == "csv" else "\t")
                    writer.writeheader()
                    writer.writerows({column: display_value(value) for column, value in row.items()} for row in plan.rows)
        return MetadataGroupExportResult(request.destination, len(plan.rows), plan.output_columns, output)

    def _export_groups_by_id(self, project) -> dict[str, "_ExportGroup"]:
        """Resolve the same source labels used by the Groups panel."""
        result = {}
        used_sources: set[str] = set()
        source_labels = {}
        for section, entries in self.list_export_group_sections(project).items():
            for entry in entries:
                group_set = entry.group_set
                if group_set.group_set_id not in source_labels:
                    source_labels[group_set.group_set_id] = self._unique_name(group_set.name, used_sources)
                source = source_labels[group_set.group_set_id]
                for group in entry.groups:
                    number = None
                    if entry.is_clustering:
                        # Producer identity retains the published number after a subgroup rename.
                        label = group.producer_key.rsplit(":", 1)[-1] if group.producer_key else group.name
                        match = re.fullmatch(r"Cluster\s+(\d+)", label, re.IGNORECASE)
                        number = int(match[1]) if match else -1 if label.casefold() == "noise" else None
                    prefix = "NN" if section == "Nearest Neighbors" else source
                    suffix = f"cluster_{number}" if entry.is_clustering and number is not None else group.name
                    column = re.sub(r"\s+", "_", f"{prefix}_{suffix}".strip())
                    result[group.group_id] = _ExportGroup(group, source, column, entry.is_clustering, number)
        return result

    def _prepare_export(self, request: MetadataGroupExportRequest, project) -> "_MetadataGroupExportPlan":
        errors: list[str] = []
        all_groups = self._export_groups_by_id(project)
        selected_ids = tuple(dict.fromkeys(request.group_ids))
        groups = tuple(all_groups[group_id] for group_id in selected_ids if group_id in all_groups)
        if not groups:
            errors.append("Select at least one group to export.")
        if any(group_id not in all_groups for group_id in selected_ids):
            errors.append("One or more selected groups no longer exist.")
        metadata = request.destination == MetadataGroupExportDestination.METADATA
        assignments = request.layout == MetadataGroupExportLayout.CLUSTER_ASSIGNMENTS
        list_columns = request.layout == MetadataGroupExportLayout.GROUP_LISTS
        grouped = request.layout == MetadataGroupExportLayout.GROUPS_WITH_MEMBERS
        if request.layout not in tuple(MetadataGroupExportLayout):
            errors.append("Choose a supported group layout.")
        if assignments and any(not group.is_clustering for group in groups):
            errors.append("Cluster assignments requires a Clusters-only selection.")
        if any(group.is_clustering and group.cluster_number is None for group in groups):
            errors.append("A selected cluster has no saved cluster number.")
        if metadata and grouped:
            errors.append("Choose a column layout to add groups to metadata.")
        if request.destination == MetadataGroupExportDestination.FILE:
            if not request.destination_path.strip():
                errors.append("Choose an export destination.")
            if request.export_format.lower() not in {"csv", "tsv", "json", "xml"}:
                errors.append("Choose CSV, TSV, JSON, or XML for export.")
        elif not metadata:
            errors.append("Choose an export destination.")

        metadata_rows = self._metadata_repository.fetch_rows(order_by="id")
        metadata_ids = tuple(row.id for row in metadata_rows)
        valid_ids = set(metadata_ids)
        existing_columns = [column.name for column in self._metadata_repository.list_columns()]
        if request.identifier_column not in existing_columns:
            errors.append(f"Unknown identifier column: {request.identifier_column}")
        memberships: dict[int, set[str]] = defaultdict(set)
        for metadata_id, group_id in self._repository.membership_rows_for_groups(selected_ids):
            if metadata_id in valid_ids and group_id in all_groups:
                memberships[metadata_id].add(group_id)

        used = {name.casefold() for name in existing_columns} if metadata else set()
        identifier = ""
        if not metadata:
            identifier = "metadata_id" if request.identifier_column == "id" else request.identifier_column
            used.add(identifier.casefold())
        names = {}
        conflicting = []
        existing_keys = {name.casefold() for name in existing_columns}
        for group in groups:
            key = group.group.group_set_id if assignments or list_columns else group.group.group_id
            if key in names:
                continue
            name = group.source if assignments or list_columns else group.column
            if metadata and name.casefold() in existing_keys:
                conflicting.append(name)
            names[key] = self._unique_name(name, used)
        columns = (() if metadata else (identifier,)) + tuple(names.values())
        if grouped:
            rows, columns = self._group_export_rows(request, groups, metadata_rows, memberships)
            return _MetadataGroupExportPlan(groups, dict(memberships), rows, columns,
                                           list(dict.fromkeys(errors)), (), metadata_ids)
        rows = []
        for record in metadata_rows:
            base = {} if metadata else {identifier: record.id if request.identifier_column == "id"
                                       else record.values.get(request.identifier_column, "")}
            member_ids = memberships.get(record.id, set())
            if list_columns:
                row = {**base, **{column: [] for column in names.values()}}
                for group in groups:
                    if group.group.group_id in member_ids:
                        row[names[group.group.group_set_id]].append(
                            group.cluster_number if group.is_clustering else group.group.name)
                rows.append(row)
            elif assignments:
                row = {**base, **dict.fromkeys(names.values(), "")}
                for group in groups:
                    if group.group.group_id in member_ids:
                        column = names[group.group.group_set_id]
                        if row[column] != "":
                            errors.append("An item belongs to multiple clusters in the same result.")
                        row[column] = group.cluster_number
                rows.append(row)
            else:
                rows.append({**base, **{names[group.group.group_id]:
                             "true" if group.group.group_id in member_ids else "false" for group in groups}})
        return _MetadataGroupExportPlan(groups, dict(memberships), rows, columns,
                                       list(dict.fromkeys(errors)), tuple(conflicting), metadata_ids)

    @staticmethod
    def _group_export_rows(request, groups, metadata_rows, memberships):
        members_by_group = {group.group.group_id: [] for group in groups}
        for row in metadata_rows:
            identifier = row.id if request.identifier_column == "id" else row.values.get(request.identifier_column, "")
            for group_id in memberships.get(row.id, ()):
                members_by_group[group_id].append(identifier)
        rows = [{"source": group.source,
                 "group": group.cluster_number if group.is_clustering else group.group.name,
                 "members": members_by_group[group.group.group_id]} for group in groups]
        return rows, ("source", "group", "members")

    @staticmethod
    def _structured_export_text(request, rows, columns) -> str:
        grouped = request.layout == MetadataGroupExportLayout.GROUPS_WITH_MEMBERS
        if grouped:
            sources = {}
            for row in rows:
                sources.setdefault(row["source"], []).append({"group": row["group"], "members": row["members"]})
            payload = {"sources": [{"label": label, "groups": groups} for label, groups in sources.items()]}
        else:
            items = []
            for row in rows:
                values = {column: row[column] for column in columns[1:]}
                if request.layout == MetadataGroupExportLayout.MEMBERSHIP_COLUMNS:
                    values = {column: value == "true" for column, value in values.items()}
                elif request.layout == MetadataGroupExportLayout.CLUSTER_ASSIGNMENTS:
                    values = {column: None if value == "" else value for column, value in values.items()}
                items.append({"identifier": row[columns[0]], "memberships": values})
            payload = {"items": items}
        if request.export_format.lower() == "json":
            return json.dumps({"identifier": request.identifier_column, **payload}, ensure_ascii=False, indent=2)
        root = ElementTree.Element("groups" if grouped else "items", identifier=request.identifier_column)
        if grouped:
            for source in payload["sources"]:
                source_node = ElementTree.SubElement(root, "source", label=source["label"])
                for group in source["groups"]:
                    key = "number" if isinstance(group["group"], int) else "label"
                    group_node = ElementTree.SubElement(source_node, "group", {key: str(group["group"])})
                    for member in group["members"]:
                        ElementTree.SubElement(group_node, "member", id=str(member))
        else:
            for item in payload["items"]:
                item_node = ElementTree.SubElement(root, "item", id=str(item["identifier"]))
                for name, value in item["memberships"].items():
                    node = ElementTree.SubElement(item_node, "membership", name=name)
                    MetadataGroupService._xml_value(node, value)
        ElementTree.indent(root, space="  ")
        return ElementTree.tostring(root, encoding="unicode", xml_declaration=True)

    @staticmethod
    def _xml_value(node, value) -> None:
        if isinstance(value, list):
            node.set("type", "list")
            for entry in value:
                MetadataGroupService._xml_value(ElementTree.SubElement(node, "value"), entry)
        elif value is None:
            node.set("type", "null")
        else:
            node.set("type", "boolean" if isinstance(value, bool) else "integer" if isinstance(value, int) else "text")
            node.text = display_value(value)

    @staticmethod
    def _unique_name(requested: str, used: set[str]) -> str:
        base = requested.strip() or "group"
        candidate = base
        suffix = 2
        while candidate.casefold() in used:
            candidate = f"{base} ({suffix})"
            suffix += 1
        used.add(candidate.casefold())
        return candidate


@dataclass(frozen=True)
class _ExportGroup:
    group: MetadataGroup
    source: str
    column: str
    is_clustering: bool
    cluster_number: int | None


@dataclass
class _MetadataGroupExportPlan:
    groups: tuple[_ExportGroup, ...]
    memberships_by_id: dict[int, set[str]]
    rows: list[dict[str, object]]
    output_columns: tuple[str, ...]
    errors: list[str]
    conflicting_columns: tuple[str, ...]
    metadata_ids: tuple[int, ...]
