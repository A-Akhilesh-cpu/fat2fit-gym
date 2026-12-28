"""Version-matched application backup; not a PostgreSQL cluster/role dump."""
import copy
import hashlib
import io
import json
import re
import tempfile
import uuid
import zipfile
from pathlib import Path

from django.apps import apps
from django.conf import settings
from django.core import serializers
from django.core.management import call_command
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.db import connections, transaction
from django.db.models import FileField
from django.db.migrations.executor import MigrationExecutor

APP_LABELS = ('contenttypes', 'auth', 'gym')
MAX_BYTES = 512 * 1024 * 1024


class CleanupIncomplete(RuntimeError):
    pass


def schema_signature():
    digest = hashlib.sha256()
    for app in APP_LABELS:
        root = Path(apps.get_app_config(app).path)
        for path in sorted((root/'migrations').glob('*.py')):
            digest.update((app + '/' + path.name).encode())
            digest.update(path.read_bytes().replace(b'\r\n', b'\n'))
    return digest.hexdigest()


def photo_names(records):
    names = set()
    for record in records:
        model = apps.get_model(record['model'])
        if model._meta.app_label not in APP_LABELS:
            raise ValueError('Unexpected backup model.')
        for field in model._meta.fields:
            if isinstance(field, FileField):
                name = record['fields'].get(field.name)
                if name:
                    if not re.fullmatch(r'[A-Za-z0-9_-]+\.jpg', name):
                        raise ValueError('Unsupported photo name in backup.')
                    names.add(name)
    return names


def serialize_database(alias):
    output = io.StringIO()
    call_command('dumpdata', *APP_LABELS, database=alias, use_base_manager=True,
                 stdout=output, verbosity=0)
    return output.getvalue().encode('utf-8')


def canonical_records(rows):
    rows = copy.deepcopy(rows)
    for row in rows:
        model = apps.get_model(row['model'])
        for field in model._meta.many_to_many:
            if field.name in row['fields']:
                row['fields'][field.name] = sorted(row['fields'][field.name], key=str)
    return sorted(rows, key=lambda row: (row['model'], str(row['pk'])))


def read_archive(path):
    with zipfile.ZipFile(path) as archive:
        infos = archive.infolist()
        if (len({item.filename for item in infos}) != len(infos)
                or sum(item.file_size for item in infos) > MAX_BYTES):
            raise ValueError('Duplicate entries or backup exceeds 512 MB limit.')
        manifest = json.loads(archive.read('manifest.json'))
        if manifest.get('format') != 1 or manifest.get('schema') != schema_signature():
            raise ValueError('Backup requires the matching application/migration version.')
        files = manifest['files']
        if set(archive.namelist()) != set(files) | {'manifest.json'} or 'records.json' not in files:
            raise ValueError('Backup contents do not match manifest.')
        contents = {}
        for name, checksum in files.items():
            if name != 'records.json' and not re.fullmatch(r'photos/[A-Za-z0-9_-]+\.jpg', name):
                raise ValueError('Unsafe backup entry.')
            data = archive.read(name)
            if hashlib.sha256(data).hexdigest() != checksum:
                raise ValueError('Backup checksum mismatch.')
            contents[name] = data
        records = json.loads(contents.pop('records.json'))
        expected = {'photos/' + name for name in photo_names(records)}
        if set(contents) != expected:
            raise ValueError('Referenced photos do not match archived photos.')
        return records, {name.removeprefix('photos/'): data for name, data in contents.items()}


def database_snapshot(alias):
    db = connections[alias]
    if db.vendor != 'postgresql':
        raise ValueError('Cloud backup requires PostgreSQL.')
    executor = MigrationExecutor(db)
    if executor.migration_plan(executor.loader.graph.leaf_nodes()):
        raise ValueError('Apply outstanding migrations before cloud backup.')
    with transaction.atomic(using=alias):
        with db.cursor() as cursor:
            cursor.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY')
        return serialize_database(alias)


def export_backup(destination, alias='default', storage=None):
    storage = storage or default_storage
    destination = Path(destination)
    if destination.exists():
        raise ValueError('Backup destination already exists.')
    return write_archive(destination, database_snapshot(alias), storage)


def write_archive(destination, fixture, storage):
    records = json.loads(fixture)
    files = {'records.json': fixture}
    total = len(fixture)
    for name in sorted(photo_names(records)):
        with storage.open(name, 'rb') as photo:
            data = photo.read(MAX_BYTES + 1)
        total += len(data)
        if total > MAX_BYTES:
            raise ValueError('Backup exceeds supported 512 MB limit.')
        files['photos/' + name] = data
    if total > MAX_BYTES:
        raise ValueError('Backup exceeds supported 512 MB limit.')
    manifest = {'format': 1, 'schema': schema_signature(),
                'files': {name: hashlib.sha256(data).hexdigest() for name,data in files.items()}}
    destination.parent.mkdir(parents=True, exist_ok=True)
    created_archive = False
    try:
        with destination.open('xb') as output:
            created_archive = True
            with zipfile.ZipFile(output, 'w', zipfile.ZIP_DEFLATED) as archive:
                for name, data in files.items(): archive.writestr(name, data)
                archive.writestr('manifest.json', json.dumps(manifest))
        read_archive(destination)
    except Exception:
        if created_archive:
            destination.unlink(missing_ok=True)
        raise
    return destination


def restore_new(archive_path, source_alias='default', storage_options=None):
    """Always creates a random new DB and media prefix; never accepts a target DB."""
    records, photos = read_archive(archive_path)  # Validate before any cloud write.
    return restore_records(records, photos, source_alias, storage_options)


def restore_records(records, photos, source_alias='default', storage_options=None):
    source = connections[source_alias]
    if source.vendor != 'postgresql' or source.in_atomic_block:
        raise ValueError('Restore requires an autocommit PostgreSQL admin connection.')
    from .photo_storage import PrivatePhotoStorage
    name = 'gym_restore_' + uuid.uuid4().hex[:16]
    alias = name
    prefix = 'restored/' + name
    options = dict(storage_options or settings.STORAGES['default']['OPTIONS'])
    options['location'] = prefix
    storage = PrivatePhotoStorage(**options)
    created = False
    uploaded = []
    try:
        with source.cursor() as cursor:
            cursor.execute('CREATE DATABASE ' + source.ops.quote_name(name))
        created = True
        connections.databases[alias] = copy.deepcopy(source.settings_dict)
        connections.databases[alias]['NAME'] = name
        with tempfile.TemporaryDirectory() as folder:
            quiet = io.StringIO()
            call_command('migrate', database=alias, interactive=False, verbosity=0, stdout=quiet)
            # The backup includes content types and permissions with original IDs.
            # Do not recreate these rows after clearing the new database.
            call_command('flush', database=alias, interactive=False, verbosity=0,
                         inhibit_post_migrate=True, stdout=quiet)
            fixture = Path(folder)/'records.json'
            fixture.write_text(json.dumps(records), encoding='utf-8')
            for filename, data in photos.items():
                # A PUT can succeed even when its response is lost. This new
                # prefix is ours, so attempted keys must also be cleaned up.
                uploaded.append(filename)
                saved = storage.save(filename, ContentFile(data))
                if saved != filename:
                    uploaded.append(saved)
                    raise ValueError('Restore photo name collision.')
            call_command('loaddata', str(fixture), database=alias, verbosity=0, stdout=quiet)
            # Match all backed-up records, not merely table counts.
            recovered = json.loads(serialize_database(alias))
            if canonical_records(recovered) != canonical_records(records):
                raise ValueError('Restored records differ from backup.')
            for filename, data in photos.items():
                with storage.open(filename, 'rb') as photo:
                    if photo.read() != data: raise ValueError('Restored photo differs from backup.')
        return {'database': name, 'photo_prefix': prefix, 'records': len(records), 'photos': len(photos)}
    except Exception:
        cleanup_failed = False
        for filename in uploaded:
            try:
                storage.delete(filename)
            except Exception:
                cleanup_failed = True
        if alias in connections:
            connections[alias].close()
        if created:
            try:
                with source.cursor() as cursor:
                    cursor.execute('DROP DATABASE ' + source.ops.quote_name(name) + ' WITH (FORCE)')
            except Exception:
                cleanup_failed = True
        if cleanup_failed:
            raise CleanupIncomplete(f'Restore failed; cleanup needs review for new database {name} and photo prefix {prefix}.') from None
        raise
    finally:
        if alias in connections:
            connections[alias].close()
            del connections[alias]
            connections.databases.pop(alias, None)
