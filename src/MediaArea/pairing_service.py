"""Resolve file-based multimodal inputs without creating Items or media links."""
from collections import Counter, defaultdict
from dataclasses import dataclass
import hashlib
import json
from pathlib import PurePosixPath
import unicodedata

from EmbeddingsArea.domain import MediaSourceKind
from project.item_repository import ItemRepository


@dataclass(frozen=True)
class MediaPairingPreview:
    source_ids: tuple[str, ...]
    labels: tuple[str, ...]
    revisions: dict[str, int]
    groups: tuple[tuple[str, ...], ...]
    item_ids: tuple[int | None, ...]
    counts: tuple[int, ...]

    @property
    def signature(self):
        data = (self.source_ids, self.revisions, self.groups, self.item_ids)
        return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()

    @property
    def summary(self):
        count = len(self.groups)
        unit = "group" if count == 1 else "groups"
        skipped = [f"{label}: {total - count:,} skipped" for label, total in zip(self.labels, self.counts)]
        return " · ".join([f"{count:,} complete {unit} will run", *skipped])


def _unique_groups(indexes):
    shared = set(indexes[0]).intersection(*indexes[1:])
    for key in sorted(shared):
        candidates = [index[key] for index in indexes]
        if all(len(matches) == 1 for matches in candidates):
            yield tuple(matches[0] for matches in candidates)


def _stem_groups(columns):
    indexes = []
    for assets in columns:
        by_stem = defaultdict(list)
        for asset in assets:
            path = PurePosixPath(unicodedata.normalize("NFC", asset.relative_path))
            by_stem[path.stem].append((path.parent, asset.id))
        indexes.append(by_stem)
    for stem in sorted(set(indexes[0]).intersection(*indexes[1:])):
        candidates = [index[stem] for index in indexes]
        if all(len(matches) == 1 for matches in candidates):
            yield tuple(matches[0][1] for matches in candidates)
            continue
        by_folder = []
        for matches in candidates:
            folders = defaultdict(list)
            for parent, asset_id in matches:
                folders[parent].append(asset_id)
            by_folder.append(folders)
        yield from _unique_groups(by_folder)


def _compatible_groups(groups, identities, assets, item_assets):
    compatible = []
    for group in groups:
        linked = set().union(*(identities[asset_id] for asset_id in group))
        if len(linked) > 1:
            continue
        item_id = next(iter(linked), None)
        if item_id is not None and any(
            item_assets[assets[asset_id].source_id, item_id] - {asset_id} for asset_id in group
        ):
            continue
        compatible.append((group, item_id))
    uses = Counter(item_id for _, item_id in compatible if item_id is not None)
    return [(group, item_id) for group, item_id in compatible
            if item_id is None or uses[item_id] == 1]


class MediaPairingService:
    def __init__(self, project, repository, media_links):
        self._repository = repository
        self._media_links = media_links
        self._items = ItemRepository(project.paths.metadata_database)

    def preview(self, source_ids):
        source_ids = tuple(sorted(source_ids))
        sources = [self._repository.get_source(source_id) for source_id in source_ids]
        if len(sources) < 2 or any(source is None or source.source_kind == MediaSourceKind.METADATA_COLUMN
                                   for source in sources):
            raise ValueError("Choose registered file-based Media Sources.")
        if len({source.content_type for source in sources}) != len(sources):
            raise ValueError("Choose one Media Source for each modality.")
        revisions = {source.id: source.source_revision for source in sources}
        active = set(self._items.active_ids())
        assets = {}
        identities = defaultdict(set)
        for asset, link in self._media_links.assets_with_optional_links(source_ids):
            assets[asset.id] = asset
            if link and link.metadata_row_id in active:
                identities[asset.id].add(link.metadata_row_id)
        for asset_id, item_id in self._items.item_ids_for_assets(
            [asset_id for asset_id in assets if not identities[asset_id]]
        ).items():
            if item_id in active:
                identities[asset_id].add(item_id)
        by_source = {source_id: [] for source_id in source_ids}
        item_assets = defaultdict(set)
        for asset in assets.values():
            by_source[asset.source_id].append(asset)
            for item_id in identities[asset.id]:
                item_assets[asset.source_id, item_id].add(asset.id)
        columns = list(by_source.values())

        linked_groups = _unique_groups([
            {item_id: tuple(ids) for (source, item_id), ids in item_assets.items() if source == source_id}
            for source_id in source_ids
        ])
        matched = _compatible_groups(linked_groups, identities, assets, item_assets)
        paired = {asset_id for group, _ in matched for asset_id in group}
        remaining = [[asset for asset in column if asset.id not in paired] for column in columns]
        matched.extend(_compatible_groups(_stem_groups(remaining), identities, assets, item_assets))
        return MediaPairingPreview(
            source_ids, tuple(source.label for source in sources), revisions,
            tuple(group for group, _ in matched), tuple(item_id for _, item_id in matched),
            tuple(map(len, columns)),
        )
