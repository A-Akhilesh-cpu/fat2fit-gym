"""Consistent SQLite backup; verified restoration only into a NEW directory."""
from contextlib import closing
import argparse
import hashlib
import json
import sqlite3
import tempfile
import zipfile
from pathlib import Path


def digest(data):
    return hashlib.sha256(data).hexdigest()


def backup(source, destination):
    source, destination = Path(source).resolve(), Path(destination).resolve()
    if not (source / 'gym.sqlite3').is_file():
        raise ValueError('No gym database in the source folder.')
    if destination.exists():
        raise ValueError('Backup destination already exists. Choose a new filename.')
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        snapshot = Path(tmp) / 'gym.sqlite3'
        with closing(sqlite3.connect((source / 'gym.sqlite3').as_uri() + '?mode=ro', uri=True)) as origin, closing(sqlite3.connect(snapshot)) as target:
            origin.backup(target)
        files = {'gym.sqlite3': snapshot.read_bytes()}
        if (source / '.secret-key').exists():
            files['.secret-key'] = (source / '.secret-key').read_bytes()
        for path in (source / 'photos').glob('*'):
            if path.is_file() and not path.is_symlink():
                files['photos/' + path.name] = path.read_bytes()
        manifest = {name: digest(data) for name, data in files.items()}
        with zipfile.ZipFile(destination, 'x', zipfile.ZIP_DEFLATED) as archive:
            for name, data in files.items():
                archive.writestr(name, data)
            archive.writestr('manifest.json', json.dumps(manifest, indent=2))
    return destination


def restore(archive_path, destination):
    destination = Path(destination).resolve()
    if destination.exists():
        raise ValueError('Restore destination must be a new folder. Existing records will not be overwritten.')
    with zipfile.ZipFile(archive_path) as archive:
        manifest = json.loads(archive.read('manifest.json'))
        if 'gym.sqlite3' not in manifest:
            raise ValueError('Database missing from backup.')
        files = {}
        for name, expected in manifest.items():
            parts = name.split('/')
            valid = name in ('gym.sqlite3', '.secret-key') or (len(parts) == 2 and parts[0] == 'photos' and parts[1].endswith('.jpg'))
            if not valid or '\\' in name or ':' in name or '..' in parts:
                raise ValueError('Unsafe backup filename.')
            data = archive.read(name)
            if digest(data) != expected:
                raise ValueError('Backup verification failed: ' + name)
            files[name] = data
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / 'check.sqlite3'
            db.write_bytes(files['gym.sqlite3'])
            with closing(sqlite3.connect(db)) as connection:
                if connection.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                    raise ValueError('Database integrity check failed.')
                if connection.execute('PRAGMA foreign_key_check').fetchone():
                    raise ValueError('Database relationships failed verification.')
                photo_query = 'SELECT photo FROM gym_member UNION SELECT photo FROM gym_lead'
                if connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='gym_measurement'").fetchone():
                    photo_query += ' UNION SELECT photo FROM gym_measurement'
                if connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='gym_trainingphoto'").fetchone():
                    photo_query += ' UNION SELECT photo FROM gym_trainingphoto'
                if connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='gym_staffportrait'").fetchone():
                    photo_query += ' UNION SELECT photo FROM gym_staffportrait'
                for (photo,) in connection.execute(photo_query):
                    if photo and 'photos/' + photo not in files:
                        raise ValueError('A referenced member, lead, progress or training photo is missing.')
        destination.mkdir(parents=True)
        for name, data in files.items():
            path = destination / name
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(data)
    return destination


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['backup', 'restore'])
    parser.add_argument('source', type=Path)
    parser.add_argument('destination', type=Path)
    args = parser.parse_args()
    try:
        result = (backup if args.action == 'backup' else restore)(args.source, args.destination)
    except (ValueError, OSError, sqlite3.Error, zipfile.BadZipFile, KeyError) as exc:
        parser.exit(1, f'Unable to {args.action}: {exc}\n')
    print(f'{args.action.title()} complete: {result}')
