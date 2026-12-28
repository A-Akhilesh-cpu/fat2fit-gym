import tempfile
import uuid
from django.contrib import messages
from django.contrib.auth.views import LogoutView
from django.core.files.storage import default_storage
from pathlib import Path
from django.conf import settings
from django.http import FileResponse
from django.shortcuts import render
from django.utils import timezone
from .cloud_backup import export_backup
from .models import BackupRun
from .automatic_backup import RUN_PREFIX
from datetime import timedelta


def request_desktop_copy():
    # One outstanding request is sufficient. The laptop always exports a full snapshot.
    default_storage.connection.meta.client.put_object(
        Bucket=default_storage.bucket_name, Key='fat2fit-backups/v1/desktop/signout',
        Body=uuid.uuid4().hex.encode('ascii'), CacheControl='private, no-store')


class BackupLogoutView(LogoutView):
    def post(self, request, *args, **kwargs):
        preview = request.user.is_superuser and getattr(settings, 'QUICK_PREVIEW', False)
        queue = request.user.is_superuser and getattr(settings, 'CLOUD_BACKUP_DESKTOP_ONLY', False)
        response = super().post(request, *args, **kwargs)
        if preview:
            from .quick_setup import enabled, queue_logout
            try:
                if enabled(request) and queue_logout():
                    messages.info(request, 'Signed out. Backup queued for the paired PC.', extra_tags='desktop-copy')
            except Exception:
                messages.error(request, 'Signed out. Check the backup PC connection.', extra_tags='desktop-copy')
        elif queue:
            try:
                from .quick_setup import queue_logout
                if not queue_logout():
                    request_desktop_copy()
            except Exception:
                messages.error(request, 'Signed out. Backup request failed. Open Fat2Fit Setup and choose Back up now.', extra_tags='desktop-copy')
            else:
                messages.info(request, 'Signed out. Backup requested. Check the backup computer for completion.', extra_tags='desktop-copy')
        return response


def cloud_backups(request):
    # Called only through the existing owner-only backups view.
    if getattr(settings, 'CLOUD_BACKUP_DESKTOP_ONLY', False):
        from .desktop_sync import status
        runs = BackupRun.objects.filter(filename__startswith=RUN_PREFIX).order_by('-started_at')
        latest = runs.first()
        verified = runs.filter(status='success').first()
        response = render(request, 'cloud_backups.html', {
            'title':'Backups', 'desktop_only':True, 'latest':latest, 'verified':verified, 'pc': status(),
            'stalled':latest and latest.status == 'running' and latest.started_at < timezone.now()-timedelta(minutes=6),
            'overdue':verified and verified.finished_at < timezone.now()-timedelta(hours=26),
        })
        response['Cache-Control'] = 'private, no-store'
        if request.method == 'POST': response.status_code = 409
        return response
    error = None
    if request.method == 'POST':
        folder = tempfile.TemporaryDirectory()
        try:
            name = f'fat2fit-cloud-{timezone.now():%Y%m%d-%H%M%S}.zip'
            archive = export_backup(Path(folder.name)/name)
            response = FileResponse(archive.open('rb'), as_attachment=True,
                                    filename=name, content_type='application/zip')
            response['Cache-Control'] = 'private, no-store'
            response._resource_closers.append(folder.cleanup)
            return response
        except Exception:
            folder.cleanup()
            error = 'Backup could not be completed. Check the database, photo storage and connection, then retry. No backup is marked successful.'
    response = render(request, 'cloud_backups.html', {'title':'Backups', 'error':error})
    response['Cache-Control'] = 'private, no-store'
    if error: response.status_code = 503
    return response
