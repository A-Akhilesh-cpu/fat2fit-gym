import sqlite3
import tempfile
import zipfile
from pathlib import Path
from django.conf import settings
from django.utils import timezone
from backup import backup, restore
from .services import audit


def create_verified_backup(run):
    root = Path(settings.BACKUP_DIR)
    run.filename = f'gym-{timezone.localtime():%Y%m%d-%H%M%S}-{run.request_key.hex}.zip'
    run.save(update_fields=['filename'])
    try:
        archive = backup(settings.DATA_DIR, root / run.filename)
        # Exercise recovery into a temporary NEW folder; never touch the live database.
        with tempfile.TemporaryDirectory() as folder:
            restore(archive, Path(folder) / 'restored')
        run.status = 'success'
    except (OSError, ValueError, sqlite3.Error, zipfile.BadZipFile, KeyError) as exc:
        run.status = 'failed'
        run.error = str(exc)[:500]
    run.finished_at = timezone.now()
    run.save(update_fields=['status','error','finished_at'])
    audit(run.created_by, 'backup.' + run.status, run, {'filename':run.filename})
