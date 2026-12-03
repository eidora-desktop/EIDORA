"""Exact-key relationship queries and atomic publication in metadata.db."""
from contextlib import closing
import sqlite3
import uuid

from MetadataArea.domain import TableLinkPreview, TableLinkRequest
from MetadataArea.repository import MetadataRepository
from MetadataArea.table_repository import MetadataTableRepository


class MetadataRelationshipRepository:
    def __init__(self, database):
        self.store = MetadataTableRepository(database)

    def list_columns(self, table_id):
        columns = self.store.repository(table_id).list_columns()
        if table_id == 'metadata':
            from MediaArea.item_reference_repository import reference_columns
            columns += reference_columns(self.store.database)
        from MetadataArea.field_presentation import unique_column_labels
        return unique_column_labels(columns)

    @staticmethod
    def _keys(repository, column, connection):
        if column.startswith('media:'):
            if repository.table_id != 'metadata':
                raise ValueError('Media references belong to Items.')
            from MediaArea.item_reference_repository import key_query
            return key_query(connection, column)
        repository._validate_column_name(column)
        if any(field.name == column and field.value_type == 'list' for field in repository.list_columns()):
            raise ValueError('Linking requires a single identifier per record, not a list.')
        key = repository._quote_identifier(column)
        return f'SELECT id,{key} AS match_key FROM {repository.sql_table}'

    @staticmethod
    def _matching_query(source_keys, target_keys, *, multiple_keys=False):
        prefix = f"""WITH source_keys AS ({source_keys}), target_keys AS ({target_keys}),
            pairs AS (
                SELECT DISTINCT s.id AS source_id,t.id AS target_id FROM source_keys s
                JOIN target_keys t ON s.match_key=t.match_key
                WHERE s.match_key IS NOT NULL AND TRIM(s.match_key)!=''
            ) """
        if not multiple_keys:
            # Group targets before joining scalar source keys. A preview must not
            # materialize the Cartesian product of repeated keys on both sides.
            return prefix + """, targets AS (
                SELECT match_key,MIN(id) AS target_id,COUNT(*) AS matches FROM target_keys
                WHERE match_key IS NOT NULL AND TRIM(match_key)!='' GROUP BY match_key
            ), matched AS (
                SELECT s.id AS source_id,s.match_key,t.target_id,COALESCE(t.matches,0) AS matches
                FROM source_keys s LEFT JOIN targets t ON s.match_key=t.match_key
            ) """
        # Several keys on one Item can reach the same target. Count each target once.
        return prefix + """, targets AS (
                SELECT source_id,MIN(target_id) AS target_id,COUNT(*) AS matches
                FROM pairs GROUP BY source_id
            ), source_values AS (
                SELECT id,GROUP_CONCAT(match_key, '; ') AS match_key FROM source_keys GROUP BY id
            ), matched AS (
                SELECT s.id AS source_id,s.match_key,t.target_id,COALESCE(t.matches,0) AS matches
                FROM source_values s LEFT JOIN targets t ON t.source_id=s.id
            ) """

    def _query(self, request, connection):
        if request.source_table == request.target_table:
            raise ValueError('Choose two different tables.')
        if not request.name.strip():
            raise ValueError('Enter a relationship name.')
        source = self.store.repository(request.source_table)
        target = self.store.repository(request.target_table)
        query = self._matching_query(self._keys(source, request.source_column, connection),
                                     self._keys(target, request.target_column, connection),
                                     multiple_keys=request.source_column.startswith('media:'))
        fields = tuple(column if column.startswith('media:') else self.store.field_ids(table).get(column, 'id')
                       for table, column in ((request.source_table, request.source_column),
                                             (request.target_table, request.target_column)))
        return source, query, fields

    @staticmethod
    def _relationship(connection, request, query, fields):
        if not connection.execute("SELECT 1 FROM sqlite_master WHERE name='metadata_relationships'").fetchone():
            return None
        has_keys = connection.execute("SELECT 1 FROM sqlite_master WHERE name='metadata_relationship_keys'").fetchone()
        if has_keys:
            bound = connection.execute('''SELECT relationship_id FROM metadata_relationship_keys
                WHERE source_table=? AND source_field=? AND target_table=? AND target_field=?''',
                (request.source_table, fields[0], request.target_table, fields[1])).fetchone()
            if bound:
                return bound[0]
        row = connection.execute(
            'SELECT id,target_table FROM metadata_relationships WHERE source_table=? AND name=?',
            (request.source_table, request.name),
        ).fetchone()
        if row and row[1] != request.target_table:
            raise ValueError('This relationship name already refers to a different table.')
        if row:
            if has_keys:
                bound = connection.execute('SELECT source_field,target_field FROM metadata_relationship_keys WHERE relationship_id=?', (row[0],)).fetchone()
                if bound and tuple(bound) != fields:
                    raise ValueError('This relationship uses different matching columns. Choose a different name.')
            return row[0]
        # Older projects stored only names and record pairs. Adopt an equivalent
        # relationship without changing its ID or breaking saved field references.
        unbound = ('AND NOT EXISTS (SELECT 1 FROM metadata_relationship_keys k WHERE k.relationship_id=r.id)'
                   if has_keys else '')
        row = connection.execute(query + f'''SELECT r.id FROM metadata_relationships r
            WHERE r.source_table=? AND r.target_table=? {unbound}
            AND EXISTS (SELECT 1 FROM metadata_record_links l WHERE l.relationship_id=r.id)
            AND NOT EXISTS (
                SELECT 1 FROM metadata_record_links l LEFT JOIN matched m ON m.source_id=l.source_id
                WHERE l.relationship_id=r.id AND (m.matches IS NULL OR m.matches!=1 OR m.target_id!=l.target_id)
            ) ORDER BY r.rowid LIMIT 1''', (request.source_table, request.target_table)).fetchone()
        return row[0] if row else None

    def preview(self, request: TableLinkRequest, row_filter="all") -> TableLinkPreview:
        with closing(sqlite3.connect(self.store.database)) as connection:
            _source, query, fields = self._query(request, connection)
            connection.execute('BEGIN')
            identity = self._relationship(connection, request, query, fields)
            existing = ('EXISTS (SELECT 1 FROM metadata_record_links link '
                        'WHERE link.relationship_id=? AND link.source_id=matched.source_id)'
                        if identity else '0')
            parameters = (identity,) if identity else ()
            counts = connection.execute(query + f""", classified AS (
                SELECT *, {existing} AS existing FROM matched
            ) SELECT COALESCE(SUM(matches=1),0), COALESCE(SUM(matches=0),0),
                     COALESCE(SUM(matches>1),0), COALESCE(SUM(existing),0),
                     COALESCE(SUM((matches=1 OR (matches>1 AND {int(request.accept_multiple)})) AND NOT existing),0) FROM classified""", parameters).fetchone()
            condition = {"all": "1", "unmatched": "m.matches=0", "multiple": "m.matches>1"}[row_filter]
            samples = list(connection.execute(query + f"""SELECT m.source_id,m.match_key,m.target_id,m.matches,
                (SELECT GROUP_CONCAT(match_key, '; ') FROM target_keys WHERE id=m.target_id)
                FROM matched m
                WHERE {condition} ORDER BY m.source_id LIMIT 25"""))
            rows = tuple((int(source), '' if value is None else str(value),
                          int(target_id) if matches == 1 else None,
                          'Matched' if matches == 1 else 'Missing' if matches == 0 else 'Ambiguous')
                         for source, value, target_id, matches, target_value in samples)
            return TableLinkPreview(request, MetadataRepository.revision_in_connection(connection),
                                    *counts, rows,
                                    tuple('' if row[4] is None else str(row[4]) for row in samples),
                                    tuple(row[3] for row in samples), self._media_revision(connection, request))

    def apply(self, preview: TableLinkPreview) -> int:
        request = preview.request
        with closing(sqlite3.connect(self.store.database)) as connection, connection:
            source, query, fields = self._query(request, connection)
            connection.execute('BEGIN IMMEDIATE')
            if MetadataRepository.revision_in_connection(connection) != preview.revision:
                raise ValueError('Metadata changed. Preview the matches again before linking.')
            if self._media_revision(connection, request) != preview.media_revision:
                raise ValueError('Media changed. Preview the matches again before linking.')
            self.store._ensure_catalog(connection)
            identity = self._relationship(connection, request, query, fields)
            if not identity and not preview.linkable_count:
                return 0
            identity = identity or uuid.uuid4().hex
            connection.execute('INSERT OR IGNORE INTO metadata_relationships VALUES (?,?,?,?)',
                               (identity, request.name, request.source_table, request.target_table))
            connection.execute('INSERT OR IGNORE INTO metadata_relationship_keys VALUES (?,?,?,?,?)',
                               (identity, request.source_table, fields[0], request.target_table, fields[1]))
            before = connection.total_changes
            if request.accept_multiple:
                connection.execute(query + '''INSERT OR IGNORE INTO metadata_record_links
                    SELECT ?,p.source_id,p.target_id FROM pairs p
                    WHERE NOT EXISTS (SELECT 1 FROM metadata_record_links old
                                      WHERE old.relationship_id=? AND old.source_id=p.source_id)''',
                                   (identity, identity))
            else:
                connection.execute(query + '''INSERT OR IGNORE INTO metadata_record_links
                    SELECT ?,source_id,target_id FROM matched WHERE matches=1
                    AND NOT EXISTS (SELECT 1 FROM metadata_record_links old
                                    WHERE old.relationship_id=? AND old.source_id=matched.source_id)''', (identity, identity))
            count = connection.total_changes - before
            if count:
                source.bump_revision(connection)
            return count

    @staticmethod
    def _media_revision(connection, request):
        from MediaArea.item_reference_repository import split_field
        sources = {split_field(column)[0] for column in (request.source_column, request.target_column)
                   if column.startswith('media:')}
        revisions = []
        for source in sorted(sources):
            row = connection.execute('SELECT source_revision FROM item_media.media_sources WHERE id=?',
                                     (source,)).fetchone()
            revisions.append((source, row[0] if row else None))
        return tuple(revisions)

    def best_match(self, table_id, cancelled):
        """Score exact matches in both directions without sampling or publishing links."""
        from MetadataArea.table_repository import list_tables
        tables = list_tables(self.store.database)
        repositories = {table.id: self.store.repository(table.id) for table in tables}
        catalog = {table.id: self.list_columns(table.id) for table in tables}
        columns = {table: [column.name for column in fields
                          if column.name != 'id' and column.value_type != 'list'] for table, fields in catalog.items()}
        best, best_score = None, None
        with closing(sqlite3.connect(self.store.database)) as connection:
            connection.set_progress_handler(lambda: int(cancelled.is_set()), 1000)
            for source in tables:
                for target in tables:
                    if (source.id == target.id or table_id not in (source.id, target.id)
                            or 'metadata' not in (source.id, target.id)):
                        continue
                    for source_column in columns[source.id]:
                        for target_column in columns[target.id]:
                            if cancelled.is_set():
                                return None
                            # Media matching is suggested from metadata records to Items.
                            # Reversing it could hide duplicate filenames across Items.
                            if source_column.startswith('media:'):
                                continue
                            source_repo = repositories[source.id]
                            target_repo = repositories[target.id]
                            query = self._matching_query(self._keys(source_repo, source_column, connection),
                                                         self._keys(target_repo, target_column, connection))
                            matched, ambiguous, total = connection.execute(query + '''
                                SELECT COALESCE(SUM(matches=1),0), COALESCE(SUM(matches>1),0), COUNT(*)
                                FROM matched''').fetchone()
                            if not matched:
                                continue
                            score = (matched, matched / max(1, total), -ambiguous,
                                     source_column.casefold() == target_column.casefold(), source.id == table_id)
                            if best_score is None or score > best_score:
                                label = 'Items' if target.id == 'metadata' else target.name
                                labels = {column.name: column.label for column in catalog[target.id]}
                                best = TableLinkRequest(source.id, source_column, target.id, target_column,
                                                        f'{label} ({source_column} → {labels[target_column]})')
                                best_score = score
        return best
