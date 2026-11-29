"""Guard projects using multiple metadata tables from older application versions."""
import json
import logging
from pathlib import Path
import shutil
from shared.persistence.json_store import write_json


def prepare_table_storage(database):
    database=Path(database)
    root=database.parent.parent
    manifest=root/'project.json'
    if not manifest.exists():
        return  # Standalone repository tests and recovery tools have no project manifest.
    payload=json.loads(manifest.read_text(encoding='utf-8'))
    # This is only a compatibility marker. The subsequent table changes use a
    # SQLite transaction, so copying the database provides no additional recovery.
    if int(payload.get('schema_version',1))<2:
        write_json(manifest,{**payload,'schema_version':2})
    cleanup_table_storage_backup(root)


def cleanup_table_storage_backup(root):
    """Retire the known old migration copy after successful project validation."""
    root=Path(root)
    recovery=root/'.recovery'
    backup=recovery/'before-metadata-tables'
    if any(path.is_symlink() or getattr(path,'is_junction',lambda: False)()
           for path in (recovery,backup)) or not backup.is_dir():
        return
    try:
        expected={'metadata.db','metadata.db-journal','metadata.db-wal','metadata.db-shm','project.json'}
        if any(path.name not in expected or path.is_symlink() or not path.is_file()
               for path in backup.iterdir()):
            return
        shutil.rmtree(backup)
    except OSError:
        # Cleanup must not turn a valid project into a failed open. Retry next time.
        logging.getLogger(__name__).warning('Could not remove obsolete metadata backup', exc_info=True)
