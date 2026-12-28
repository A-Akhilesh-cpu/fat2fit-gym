"""Owner pairing and device-scoped attendance ingestion."""
import hashlib
import json
import secrets
from datetime import datetime

from django.conf import settings
from django import forms
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.http import JsonResponse
from django.shortcuts import redirect
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods
from .biometric import preview_rows, save_punch
from django.db.models import Count, F
from .models import AttendanceReader, BiometricMapping, SPTDevicePunch, SPTVisit
from .operations import record_spt
from .services import audit
from .staff_reader import StaffLinkForm, active_links, change_link, record_scan
from .models import StaffReaderLink
from .views import allowed, page


class ReaderForm(forms.Form):
    device = forms.CharField(max_length=100, label="Device name in Fat2Fit")
    serial = forms.CharField(max_length=100, label="Serial number on machine")


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


@allowed(admin=True)
@never_cache
def pairing(request):
    staff_action = request.POST.get('action') in ('link_staff', 'unlink_staff')
    form = ReaderForm(None if staff_action else request.POST or None)
    staff_form = StaffLinkForm(request.POST if staff_action else None)
    key = None
    if staff_action:
        if change_link(request, staff_form):
            return redirect('reader_pairing')
    elif request.method == 'POST':
        if request.POST.get('action') == 'disable':
            pk = forms.IntegerField(min_value=1, max_value=2**63-1)
            try:
                reader_id = pk.clean(request.POST.get('reader'))
            except ValidationError:
                messages.error(request, 'Missing or invalid reader. Refresh this page and try again.')
                return redirect('reader_pairing')
            with transaction.atomic():
                reader = AttendanceReader.objects.select_for_update().filter(pk=reader_id).first()
                if reader:
                    audit(request.user, 'reader.disconnected', reader, {'device':reader.device})
                    reader.delete()
                    messages.success(request, 'Reader disconnected.')
                else:
                    messages.info(request, 'This reader is no longer paired.')
            return redirect('reader_pairing')
        if form.is_valid():
            candidate = secrets.token_urlsafe(32)
            try:
                with transaction.atomic():
                    reader = AttendanceReader.objects.create(**form.cleaned_data, owner=request.user, key_digest=digest(candidate))
                    audit(request.user, 'reader.paired', reader)
                key = candidate
            except IntegrityError:
                form.add_error(None, 'This device is already paired. Disconnect it first to issue a new key.')
    return page(request, 'reader_pairing.html', 'Automatic attendance', form=form, key=key,
                staff_form=staff_form, staff_links=StaffReaderLink.objects.select_related("user","reader"),
                readers=AttendanceReader.objects.order_by('device'))


def sync_start(reader, link):
    start = max(reader.paired_at, link.requested_at, settings.CLIENT_FINGERPRINTS_FROM)
    return max(start, link.spt_enabled_from) if link.member.section == 'spt' else start


def save_spt_punch(actor, link, when):
    # Sync holds the member row lock, also used by manual session recording.
    punch, created = SPTDevicePunch.objects.get_or_create(mapping=link, punched_at=when)
    if not created:
        return False
    day = timezone.localdate(when)
    if SPTVisit.objects.filter(member=link.member, day=day).exists():
        punch.reason = 'SPT session already recorded today'
    else:
        pack = link.member.memberships.filter(category='spt', start__lte=day).annotate(
            used=Count('spt_visits')).filter(session_limit__gt=F('used')).order_by('start','pk').first()
        if pack:
            batch = 'morning' if timezone.localtime(when).hour < 12 else 'evening'
            punch.visit = record_spt(actor, pack, day, batch)
        else:
            punch.reason = 'No available SPT pack on punch date'
    punch.save(update_fields=['visit','reason'])
    audit(actor,'spt.device_punch',punch,{'member':link.member_id,'result':punch.reason or 'Session recorded'})
    return True


@csrf_exempt
@never_cache
@require_http_methods(['GET','POST'])
def sync(request):
    from .sync_hours import reader_open
    if getattr(settings, 'GYM_SYNC_HOURS', False) and not reader_open(timezone.now()):
        # A non-success response keeps queued punches in older connectors too.
        return JsonResponse({'paused': True}, status=503, headers={'Retry-After':'60'})
    scheme, _, key = request.headers.get('Authorization','').partition(' ')
    reader = (AttendanceReader.objects.select_related('owner')
              .filter(key_digest=digest(key), owner__is_active=True, owner__is_superuser=True)
              .only('id','serial','device','paired_at','owner__id').first()
              if scheme == 'Bearer' and key else None)
    if not reader:
        return JsonResponse({'error': 'Pair this reader with an active owner.'}, status=403)
    links = BiometricMapping.objects.filter(device=reader.device, requested_at__isnull=False,
                                             member__archived=False).select_related('member')
    if settings.CLIENT_FINGERPRINTS_FROM is None:
        links = links.none()
    if request.method == 'GET':
        AttendanceReader.objects.filter(pk=reader.pk).update(last_connected=timezone.now())
        codes = {
            link.employee_code: timezone.localtime(sync_start(reader, link)).isoformat(timespec='seconds')[:19]
            for link in links}
        for staff in active_links(reader).only('code','linked_at'):
            codes[staff.code] = timezone.localtime(max(reader.paired_at, staff.linked_at)).strftime('%Y-%m-%dT%H:%M:%S')
        return JsonResponse({'serial': reader.serial, 'codes': codes})
    try:
        payload = json.loads(request.body)
        if not isinstance(payload, dict) or payload.get('serial') != reader.serial:
            raise ValueError
        if 'machine' in payload:
            machine = payload['machine']
            if machine not in ('online','offline') or 'punches' in payload:
                raise ValueError
            now = timezone.now()
            AttendanceReader.objects.filter(pk=reader.pk).update(last_connected=now, machine_checked=now, machine_online=machine=='online')
            return JsonResponse({'received':True})
        items = payload['punches']
        if not isinstance(items, list) or not 0 < len(items) <= 100:
            raise ValueError
        punches = []
        for item in items:
            code, stamp = item
            if not isinstance(code,str) or not 0 < len(code) <= 64 or not isinstance(stamp,str):
                raise ValueError
            when = datetime.strptime(stamp,'%Y-%m-%dT%H:%M:%S')
            punches.append([reader.device,code,when.isoformat(),'in'])
    except (KeyError, TypeError, ValueError, ValidationError):
        return JsonResponse({'error':'Invalid punch batch.'}, status=400)
    now = timezone.now()
    if any(timezone.make_aware(datetime.fromisoformat(p[2])) > now for p in punches):
        return JsonResponse({'error':'Check the clock on the terminal.'}, status=409)
    saved = verified = 0
    with transaction.atomic():
        current = {m.employee_code:m for m in links.select_for_update().filter(employee_code__in=[p[1] for p in punches]).order_by('pk')}
        staff = {s.code:s for s in active_links(reader).select_for_update(of=('self',)).filter(
            code__in=[p[1] for p in punches]).order_by('pk')}
        eligible = []
        for punch in sorted(punches,key=lambda p:p[2]):
            link = current.get(punch[1])
            when = timezone.make_aware(datetime.fromisoformat(punch[2]))
            if punch[1] in staff:
                saved += record_scan(reader, staff[punch[1]], when)
                continue
            if not link or when <= sync_start(reader, link):
                continue
            if not link.verification_punch:
                link.verification_punch = when
                link.save(update_fields=['verification_punch'])
                audit(reader.owner,'fingerprint.device_verified',link,{'reader':reader.pk})
                verified += 1
            elif when > link.verification_punch:
                if link.member.section == 'spt':
                    saved += int(save_spt_punch(reader.owner, link, when))
                else:
                    eligible.append(punch)
        for row in preview_rows(eligible,lock=True) if eligible else []:
            if row['result'] in ('First check-in','Repeat entry'):
                save_punch(row, reader.owner, automatic=True)
                saved += 1
        if saved or verified:
            AttendanceReader.objects.filter(pk=reader.pk).update(last_connected=now,last_punch_synced=now)
    return JsonResponse({'saved':saved,'verified':verified})
