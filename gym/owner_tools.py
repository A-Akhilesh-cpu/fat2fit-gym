from datetime import timedelta
import logging
import threading
import time
import uuid

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import logout
from django.db import close_old_connections, transaction
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.utils import timezone
from django.views.decorators.http import require_POST
from .backup_service import create_verified_backup
from .custom_foods import CustomFoodForm
from .forms import MemberForm
from .models import BackupRun, Member, OwnerBackupDeadline
from .services import audit, carry_old_packages
from .views import allowed, form_page


@allowed('view_member')
@allowed('convert_old_client')
def convert_old_client(request, pk):
    with transaction.atomic():
        member=get_object_or_404(Member.objects.select_for_update(), pk=pk, archived=False)
        if member.section=='spt' and not request.user.has_perm('gym.view_sptvisit'):
            raise Http404
        if member.converted_at:
            return redirect('member',pk=pk)
        if not member.can_convert:
            raise Http404
        form=MemberForm(request.POST if request.method=='POST' else None,request.FILES or None,instance=member)
        if member.legacy_status == 'Active' and member.legacy_dates['end']:
            form.fields['legacy_end_date'].disabled=True
            form.fields['legacy_end_date'].help_text='Valid packages carry over through their original end dates without a new payment.'
        for key in ('name','phone','photo','location','batch','dob','gender','height_cm','weight_kg','health_notes'):
            form.fields[key].required=True
        if request.method=='POST' and form.is_valid():
            converted=form.save(commit=False)
            converted.section='normal'
            converted.previous_number = converted.member_number
            converted.member_number = Member.next_number(allocate=True)
            converted.converted_at=timezone.now()
            converted.save()
            carried = carry_old_packages(request.user, converted)
            if carried:
                until = max(item.end for item in carried)
                messages.success(request, f'Active through {until:%d %b %Y}. No new payment required.')
            audit(request.user,'member.converted_from_old_clients',converted,{'previous_status':member.legacy_status, 'old_client_id':converted.previous_number, 'member_number':converted.member_number})
            if not request.user.is_superuser or settings.CLIENT_FINGERPRINTS_FROM is None:
                messages.success(request,f'Member #{converted.member_number} registration complete.')
                return redirect('member',pk=pk)
            messages.success(request,f'Member #{converted.member_number} registration complete. Set up the fingerprint now or later from the profile.')
            return redirect('fingerprint',pk=pk)
    return form_page(request,form,'Convert to member',member=member,
                     intro=f'Next member number: #{Member.next_number()}. Assigned when saved.' + (' Fingerprint setup follows.' if request.user.is_superuser and settings.CLIENT_FINGERPRINTS_FROM is not None else ''),
                     submit='Save member and continue to fingerprint' if request.user.is_superuser and settings.CLIENT_FINGERPRINTS_FROM is not None else 'Save member')


@allowed(admin=True)
@require_POST
def custom_food(request):
    form=CustomFoodForm(request.POST)
    if not form.is_valid():
        return JsonResponse({'error':' '.join(str(e) for errors in form.errors.values() for e in errors)},status=400)
    return JsonResponse(form.save(),status=201)


def ensure_local():
    if not settings.DATABASES['default']['ENGINE'].endswith('sqlite3'):
        raise Http404


def verified_run(owner):
    run=BackupRun.objects.create(created_by=owner,request_key=uuid.uuid4())
    create_verified_backup(run)
    return run


def process_due_backups():
    now=timezone.now()
    for lease in OwnerBackupDeadline.objects.filter(due__lte=now).select_related('owner'):
        retry=now+timedelta(minutes=5)
        claim=OwnerBackupDeadline.objects.filter(pk=lease.pk,due=lease.due)
        if claim.update(due=retry):
            if verified_run(lease.owner).status=='success':
                OwnerBackupDeadline.objects.filter(pk=lease.pk,due=retry).delete()


def monitor():
    while True:
        try:
            process_due_backups()
        except Exception:
            logging.getLogger(__name__).exception('Local backup check failed')
        finally:
            close_old_connections()
        time.sleep(15)


_monitor=None
_lock=threading.Lock()


def start_monitor():
    global _monitor
    with _lock:
        if not _monitor or not _monitor.is_alive():
            _monitor=threading.Thread(target=monitor,daemon=True,name='local-day-end-backup')
            _monitor.start()


@allowed(admin=True)
@require_POST
def backup_heartbeat(request):
    ensure_local()
    OwnerBackupDeadline.objects.update_or_create(owner=request.user,defaults={'due':timezone.now()+timedelta(minutes=2)})
    start_monitor()
    return HttpResponse(status=204)


@allowed(admin=True)
@require_POST
def finish_local_day(request):
    ensure_local()
    run=verified_run(request.user)
    if run.status!='success':
        messages.error(request,'Backup verification failed. You are still signed in.')
        return redirect('backups')
    OwnerBackupDeadline.objects.filter(owner=request.user).delete()
    logout(request)
    from .quick_setup import enabled, queue_logout
    if enabled(request):
        try:
            queue_logout()
        except Exception:
            messages.error(request, 'Local backup verified. Check the backup PC connection.')
            return redirect('login')
    messages.success(request,'Backup verified. You are signed out.')
    return redirect('login')
