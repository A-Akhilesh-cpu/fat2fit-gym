"""Encrypted daily snapshots and immutable photo copies in a separate R2 prefix."""
import gzip
import json
import logging
import os
import re
import secrets
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, time, timedelta
from hmac import compare_digest

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from django.contrib.auth import get_user_model
from django.core.files.storage import default_storage
from django.db import transaction
from django.http import Http404, JsonResponse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from .cloud_backup import database_snapshot, photo_names, schema_signature
from .models import BackupRun

PREFIX = 'fat2fit-backups/v1/'
RUN_PREFIX = 'automatic-'
logger = logging.getLogger(__name__)


def expired_days(days, today):
    # Keep the first successful snapshot of every month, even after 30 days.
    monthly = {}
    for day in sorted(days):
        monthly.setdefault(day.replace(day=1), day)
    return {day for day in days if (today - day).days >= 30} - set(monthly.values())


class Vault:
    def __init__(self):
        self.cipher = AESGCM(bytes.fromhex(os.environ['GYM_BACKUP_KEY']))
        self.bucket = default_storage.bucket_name
        self.client = default_storage.connection.meta.client

    def names(self, folder):
        pages = self.client.get_paginator('list_objects_v2').paginate(Bucket=self.bucket, Prefix=PREFIX+folder)
        for page in pages:
            for item in page.get('Contents', []):
                yield item['Key'][len(PREFIX):]

    def read(self, name):
        body = self.client.get_object(Bucket=self.bucket, Key=PREFIX+name)['Body']
        try:
            data = body.read()
        finally:
            body.close()
        return self.cipher.decrypt(data[:12], data[12:], name.encode())

    def write(self, name, data):
        nonce = secrets.token_bytes(12)
        encrypted = nonce + self.cipher.encrypt(nonce, data, name.encode())
        self.client.put_object(Bucket=self.bucket, Key=PREFIX+name, Body=encrypted,
                               ContentType='application/octet-stream', CacheControl='private, no-store')
        if self.read(name) != data:
            raise ValueError('Backup verification failed')

    def snapshot(self, day):
        fixture = database_snapshot('default')
        names = sorted(photo_names(json.loads(fixture)))
        # Upload paths use a fresh UUID for each photo, including replacements.
        existing = set(self.names('photos/'))
        if existing:
            # Refuse to mix keys after an accidental environment change.
            self.read(min(existing))

        def copy_photo(name):
            key = 'photos/' + name
            if key not in existing:
                with default_storage.open(name, 'rb') as image:
                    self.write(key, image.read())

        with ThreadPoolExecutor(max_workers=6) as workers:
            list(workers.map(copy_photo, names))
        header = json.dumps({'schema':schema_signature(), 'photos':names}).encode()
        self.write(f'daily/{day}', gzip.compress(header+b'\n'+fixture))
        self.prune(day)

    def prune(self, today):
        days = [date.fromisoformat(name[6:]) for name in self.names('daily/')
                if re.fullmatch(r'daily/\d{4}-\d{2}-\d{2}', name)]
        if today not in days:
            raise ValueError('Snapshot not found')
        expired = expired_days(days, today)
        if not expired:
            return
        # Only remove photo copies referenced exclusively by expiring backups.
        retained = set()
        obsolete = set()
        for day in days:
            header = gzip.decompress(self.read(f'daily/{day}')).split(b'\n', 1)[0]
            target = obsolete if day in expired else retained
            target.update(json.loads(header)['photos'])
        for day in sorted(expired):
            self.client.delete_object(Bucket=self.bucket, Key=PREFIX+f'daily/{day}')
        for name in obsolete - retained:
            if re.fullmatch(r'[A-Za-z0-9_-]+\.jpg', name):
                self.client.delete_object(Bucket=self.bucket, Key=PREFIX+'photos/'+name)

    def load(self, day):
        header, fixture = gzip.decompress(self.read(f'daily/{day}')).split(b'\n', 1)
        metadata = json.loads(header)
        records = json.loads(fixture)
        names = photo_names(records)
        if metadata['schema'] != schema_signature() or sorted(names) != metadata['photos']:
            raise ValueError('Snapshot requires its matching release and photo list')
        return records, PhotoCopies(self, names)


class PhotoCopies:
    """Stream one authenticated photo at a time during recovery."""
    def __init__(self, vault, names):
        self.vault = vault
        self.names = names

    def items(self):
        for name in self.names:
            yield name, self.vault.read('photos/'+name)

    def __len__(self):
        return len(self.names)


def run_backup(day):
    now = timezone.now()
    key = uuid.uuid5(uuid.NAMESPACE_URL, f'fat2fit:automatic:{day}')
    with transaction.atomic():
        owner = get_user_model().objects.filter(is_superuser=True, is_active=True).order_by('pk').first()
        if owner is None:
            raise ValueError('No owner configured')
        run, created = BackupRun.objects.select_for_update().get_or_create(
            request_key=key, defaults={'created_by':owner, 'filename':RUN_PREFIX+str(day)})
        if not created:
            scheduled = timezone.make_aware(datetime.combine(day, time(22, 30)))
            if run.status == 'success' and (run.started_at >= scheduled or now < scheduled):
                return 'verified'
            if run.status == 'running' and now-run.started_at < timedelta(minutes=6):
                return 'running'
            run.started_at, run.finished_at, run.status, run.error = now, None, 'running', ''
            run.save()
    try:
        Vault().snapshot(day)
    except Exception as error:
        logger.error('Automatic backup failed (%s)', type(error).__name__)
        BackupRun.objects.filter(pk=run.pk).update(status='failed', finished_at=timezone.now(),
                                                  error='Check cloud storage and database connectivity.')
        return 'failed'
    BackupRun.objects.filter(pk=run.pk).update(status='success', finished_at=timezone.now())
    return 'verified'


@never_cache
@require_GET
def scheduled_backup(request):
    secret = os.environ.get('CRON_SECRET')
    if not secret or not compare_digest(request.headers.get('Authorization','').encode(), ('Bearer '+secret).encode()):
        raise Http404
    # The late retry can arrive just after midnight in India.
    day = (timezone.localtime()-timedelta(hours=1)).date()
    if 'verify' in request.GET:
        try:
            target = date.fromisoformat(request.GET['verify'])
            records, photos = Vault().load(target)
            count = sum(1 for _ in photos.items())
        except Exception as error:
            logger.error('Backup read check failed (%s)', type(error).__name__)
            return JsonResponse({'status':'failed'}, status=503)
        return JsonResponse({'status':'verified', 'day':target, 'records':len(records), 'photos':count})
    status = run_backup(day)
    return JsonResponse({'status':status, 'day':day}, status=503 if status=='failed' else 200)
