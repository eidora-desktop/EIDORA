"""Read-only Item fields backed by the existing media catalog and associations."""
from collections import Counter
from contextlib import closing
from pathlib import Path
import sqlite3

from MetadataArea.domain import MetadataColumn


FIELDS = {'filename': ('display_name', 'Filename'), 'relative_path': ('relative_path', 'Relative path')}


def media_database(database):
    return Path(database).parent.parent / 'media' / 'media_index.db'


def attach_media(connection):
    databases = {name: path for _, name, path in connection.execute('PRAGMA database_list')}
    if 'item_media' in databases:
        return True
    path = media_database(databases['main'])
    if not path.is_file():
        return False
    connection.execute('ATTACH DATABASE ? AS item_media', (str(path),))
    return True


def media_signature(database):
    """Include WAL writes in cache invalidation without scanning the catalog."""
    path = media_database(database)
    result = []
    for candidate in (path, Path(str(path) + '-wal')):
        try:
            stat = candidate.stat()
            result.append((stat.st_ino, stat.st_mtime_ns, stat.st_size))
        except FileNotFoundError:
            result.append(None)
    return tuple(result)


def split_field(field):
    prefix, source, kind = field.split(':', 2)
    if prefix != 'media' or not source or kind not in FIELDS:
        raise ValueError('Unknown media reference field.')
    return source, kind


def reference_columns(database):
    with closing(sqlite3.connect(database)) as connection:
        if not attach_media(connection):
            return []
        sources = list(connection.execute('''SELECT s.id,s.label,s.path FROM item_media.media_sources s
            WHERE s.source_kind!='metadata_column' AND EXISTS (
                SELECT 1 FROM item_media.media_links l JOIN item_membership i ON i.id=l.metadata_row_id
                WHERE l.source_id=s.id AND l.status='linked') ORDER BY s.rowid'''))
        counts = Counter(name.casefold() for _, name, _ in sources)
        sources = [(source, f'{name}: {path}' if counts[name.casefold()] > 1 else name)
                   for source, name, path in sources]
        return [MetadataColumn(f'media:{source}:{kind}', display_name=f'{label} ({name})',
                               selection_section='Media')
                for source, name in sources for kind, (_, label) in FIELDS.items()]


def key_query(connection, field):
    """Return distinct Item/key pairs, retaining Items with no associated value."""
    source, kind = split_field(field)
    if not attach_media(connection):
        raise ValueError('This media source no longer exists.')
    if not connection.execute('SELECT 1 FROM item_media.media_sources WHERE id=?', (source,)).fetchone():
        raise ValueError('This media source no longer exists.')
    # SQLite quotes the source value; only the fixed field mapping enters SQL.
    literal = connection.execute('SELECT quote(?)', (source,)).fetchone()[0]
    column = FIELDS[kind][0]
    return f'''SELECT DISTINCT i.id, a.{column} AS match_key FROM item_membership i
        LEFT JOIN item_media.media_links l ON l.metadata_row_id=i.id
            AND l.source_id={literal} AND l.status='linked'
        LEFT JOIN item_media.media_assets a ON a.id=l.media_asset_id AND a.source_id=l.source_id'''


def iter_reference_rows(connection, fields, ids=None):
    if not attach_media(connection):
        return
    grouped = {}
    for field in fields:
        source, kind = split_field(field)
        grouped.setdefault(source, {})[field] = FIELDS[kind][0]
    identities = None if ids is None else list(dict.fromkeys(int(item) for item in ids))
    batches = [None] if identities is None else (
        identities[start:start + 400] for start in range(0, len(identities), 400))
    for batch in batches:
        for source, columns in grouped.items():
            seed = 'SELECT id FROM item_membership' if batch is None else 'VALUES ' + ','.join('(?)' for _ in batch)
            selected = ','.join(f'a.{column}' for column in columns.values())
            query = f'''WITH seeds(id) AS ({seed})
                SELECT DISTINCT i.id,a.id,{selected} FROM seeds i
                CROSS JOIN item_media.media_links l ON l.metadata_row_id=i.id
                JOIN item_media.media_assets a ON a.id=l.media_asset_id AND a.source_id=l.source_id
                WHERE l.source_id=? AND l.status='linked' ORDER BY i.id,a.id'''
            for item, asset, *values in connection.execute(query, [*(batch or ()), source]):
                yield item, item, 'metadata', tuple(
                    (field, field + ':' + asset, value)
                    for field, value in zip(columns, values, strict=True))


def order_expression(field):
    source, kind = split_field(field)
    source = "'" + source.replace("'", "''") + "'"
    return f"""(SELECT MIN(a.{FIELDS[kind][0]}) FROM item_media.media_links l
        JOIN item_media.media_assets a ON a.id=l.media_asset_id AND a.source_id=l.source_id
        WHERE l.metadata_row_id=metadata.id AND l.source_id={source} AND l.status='linked')"""
