"""Owner-reviewed eTimeTrackLite device-wise XLS check-ins."""
import hashlib
import io
import json
import secrets
from datetime import date, datetime

import xlrd
from django.conf import settings
from django import forms
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.shortcuts import redirect
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from .models import Attendance, AttendanceAlert, BiometricMapping, Member, StaffReaderLink
from .services import attendance_warnings, audit
from .views import allowed, page


class DeviceCodeForm(forms.Form):
    def clean(self):
        data = super().clean()
        if StaffReaderLink.objects.filter(reader__device=data.get('device'), code=data.get('employee_code')).exists():
            self.add_error('employee_code', 'This machine ID is linked to staff.')
        return data


class MappingForm(DeviceCodeForm):
    device = forms.CharField(label='Device name in Excel', max_length=100)
    employee_code = forms.CharField(label='Employee Code in Excel', max_length=64)
    member = forms.ModelChoiceField(queryset=Member.objects.none(), label='Fat2Fit member')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['member'].queryset = Member.objects.filter(Member.registered, section='normal', archived=False).order_by('name', 'pk')
        self.fields['member'].label_from_instance = lambda m: f'{m.name} · #{m.member_number}'


def read_export(upload):
    if not upload or upload.size > 2_000_000:
        raise ValidationError('Choose a device-wise .xls export up to 2 MB.')
    try:
        book = xlrd.open_workbook(file_contents=upload.read(), logfile=io.StringIO(), on_demand=True)
    except Exception as exc:
        raise ValidationError('Could not read this file. Export the original Excel .xls report from eTimeTrackLite.') from exc
    rows = []
    try:
        for sheet in book.sheets():
            device = ''
            columns = {}
            for i in range(sheet.nrows):
                values = sheet.row_values(i)
                if 'Device Name' in values:
                    device = next((str(v).strip() for v in values[values.index('Device Name')+1:] if str(v).strip()), '')
                    columns = {}
                    continue
                if 'Log Date' in values:
                    columns = {v:j for j,v in enumerate(values) if v}
                    if not {'Direction','Employee Code'} <= columns.keys():
                        raise ValidationError('Missing Direction or Employee Code in the export.')
                    continue
                if not columns:
                    continue
                raw = values[columns['Log Date']]
                if raw == '':
                    continue
                code = values[columns['Employee Code']]
                code = str(int(code)) if isinstance(code,float) and code.is_integer() else str(code).strip()
                if not device or not code or len(code)>64 or len(device)>100:
                    raise ValidationError(f'Check device name and employee code at row {i+1}.')
                try:
                    stamp = (xlrd.xldate_as_datetime(raw,book.datemode) if sheet.cell_type(i,columns['Log Date'])==xlrd.XL_CELL_DATE
                             else datetime.strptime(str(raw).strip(),'%d-%b-%Y %H:%M:%S'))
                except (ValueError, OverflowError) as exc:
                    raise ValidationError(f'Unrecognised log date at row {i+1}.') from exc
                rows.append([device,code,stamp.isoformat(timespec='seconds'),str(values[columns['Direction']]).strip()])
                if len(rows)>2000:
                    raise ValidationError('Export a shorter date range, up to 2,000 punches at a time.')
    finally:
        book.release_resources()
    if not rows:
        raise ValidationError('No punches found. Choose Log Records Report (Device Wise).')
    return sorted(rows, key=lambda row:row[2])


def preview_rows(punches, lock=False):
    mappings = {(m.device,m.employee_code):m for m in BiometricMapping.objects.filter(
        device__in={p[0] for p in punches},employee_code__in={p[1] for p in punches})}
    people = Member.objects.filter(pk__in=[m.member_id for m in mappings.values()]).order_by('pk')
    if lock:
        people = people.select_for_update()
    members = {m.pk:m for m in people}
    visits = Attendance.objects.filter(member_id__in=members,day__range=[
        date.fromisoformat(punches[0][2][:10]),date.fromisoformat(punches[-1][2][:10])]).values_list('member_id','day','check_in')
    existing = set(visits)
    days = {item[:2] for item in existing}
    now = timezone.localtime().replace(tzinfo=None)
    rows = []
    for device,code,stamp,direction in punches:
        when = datetime.fromisoformat(stamp)
        link = mappings.get((device,code))
        member = members.get(link.member_id) if link else None
        key = (member.pk if member else None,when.date(),when.time())
        if not member:
            result = 'Unmapped'
        elif link.finger and (not link.verification_punch or when <= timezone.localtime(link.verification_punch).replace(tzinfo=None)):
            result = 'Before or during fingerprint verification'
        elif member.archived or member.section != 'normal':
            result = 'Ineligible member'
        elif direction.lower() not in ('','in','check in','check-in','checkin'):
            result = 'Skipped direction'
        elif when > now:
            result = 'Future punch'
        elif key in existing:
            result = 'Already recorded'
        else:
            result = 'Repeat entry' if key[:2] in days else 'First check-in'
            existing.add(key)
            days.add(key[:2])
        rows.append(dict(device=device,code=code,when=when,member=member,result=result))
    return rows


def save_punch(row, actor, automatic=False):
    member, when = row['member'], row['when']
    repeat = row['result']=='Repeat entry'
    warning = attendance_warnings(member,when.date())
    if repeat:
        warning = ('Repeated entry: one workout visit per day. Owner review needed. '+warning).strip()
    visit = Attendance.objects.create(member=member,day=when.date(),check_in=when.time(),
        recorded_by=actor,warnings=warning,note=f"Biometric · {row['device']} / {row['code']}")
    if repeat:
        AttendanceAlert.objects.create(attendance=visit)
    audit(actor,'attendance.device_synced' if automatic else 'attendance.imported',visit,{'device':row['device'],'employee_code':row['code']})


def review_signature(rows, token):
    decisions = [(r['member'].pk if r['member'] else None, r['result']) for r in rows]
    return hashlib.sha256((token + json.dumps(decisions)).encode()).hexdigest()


@allowed(admin=True)
@require_http_methods(['GET','POST'])
def biometric_import(request):
    if settings.CLIENT_FINGERPRINTS_FROM is None:
        from django.http import Http404
        raise Http404
    pending = request.session.get('biometric_preview')
    mapping = MappingForm()
    action = request.POST.get('action')
    if request.method == 'POST' and action == 'map':
        mapping = MappingForm(request.POST)
        if mapping.is_valid():
            data = mapping.cleaned_data
            with transaction.atomic():
                link, created = BiometricMapping.objects.get_or_create(device=data['device'],employee_code=data['employee_code'],
                    defaults={'member':data['member']})
                if created:
                    audit(request.user,'biometric.mapped',link,{'member':link.member_id})
            if link.member_id != data['member'].pk:
                mapping.add_error('employee_code','This device code is already linked to another member.')
            else:
                messages.success(request,'Member link saved.')
                return redirect('biometric_import')
    elif request.method == 'POST' and action == 'preview':
        request.session.pop('biometric_preview',None)
        try:
            punches = read_export(request.FILES.get('report'))
        except (ValidationError, xlrd.XLRDError) as exc:
            messages.error(request,exc.messages[0] if isinstance(exc,ValidationError) else 'Damaged Excel workbook.')
        else:
            request.session['biometric_preview'] = {'punches':punches,'token':secrets.token_urlsafe(20)}
        return redirect('biometric_import')
    elif request.method == 'POST' and action == 'confirm':
        if not pending or request.POST.get('token') != pending['token']:
            messages.error(request,'This preview expired. Upload the report again.')
        else:
            with transaction.atomic():
                rows = preview_rows(pending['punches'],lock=True)
                if request.POST.get('review') != review_signature(rows, pending['token']):
                    messages.info(request,'Attendance or links changed. Review the updated preview.')
                    return redirect('biometric_import')
                eligible = [r for r in rows if r['result'] in ('First check-in','Repeat entry')]
                for row in eligible:
                    save_punch(row, request.user)
            request.session.pop('biometric_preview',None)
            messages.success(request,f'Imported {len(eligible)} punches. Skipped {len(rows)-len(eligible)}.')
        return redirect('biometric_import')
    rows = preview_rows(pending['punches']) if pending else []
    return page(request,'biometric_import.html','Biometric import',mapping=mapping,rows=rows,token=pending['token'] if pending else '',
                links=BiometricMapping.objects.select_related('member').order_by('device','employee_code'),
                review=review_signature(rows,pending['token']) if pending else '',eligible=sum(r['result'] in ('First check-in','Repeat entry') for r in rows))

class FingerprintForm(DeviceCodeForm):
    finger = forms.ChoiceField(choices=[('', 'Select the enrolled finger')] + [
        (f'{hand} {finger}', f'{hand} {finger}') for hand in ('Left', 'Right')
        for finger in ('thumb', 'index', 'middle', 'ring', 'little')])
    device = forms.CharField(label='Device name in report', max_length=100)
    employee_code = forms.CharField(label='User ID on the machine', max_length=64)


@allowed(admin=True)
@require_http_methods(['GET', 'POST'])
def fingerprint(request, pk):
    if settings.CLIENT_FINGERPRINTS_FROM is None:
        from django.http import Http404
        raise Http404
    from django.shortcuts import get_object_or_404
    member = get_object_or_404(Member, pk=pk, archived=False)
    return fingerprint_form(request, member)


def fingerprint_form(request, member, *, from_alert=False):
    from django.db import IntegrityError
    pk = member.pk
    link = member.biometric_mappings.exclude(finger='').first()
    form = FingerprintForm(request.POST or None)
    if request.method == 'POST' and request.POST.get('action') == 'start' and not link and form.is_valid():
        data = form.cleaned_data
        try:
            with transaction.atomic():
                link, _ = BiometricMapping.objects.select_for_update().get_or_create(
                    device=data['device'], employee_code=data['employee_code'], defaults={'member': member})
                if link.member_id != member.pk:
                    raise ValidationError('This device ID belongs to another member.')
                if not link.finger:
                    link.finger = data['finger']
                    link.requested_at = timezone.now()
                    link.save(update_fields=['finger', 'requested_at'])
                    audit(request.user, 'fingerprint.requested', link, {'member': member.pk})
            if from_alert:
                return redirect(request.path)
            return redirect('fingerprint', pk=pk)
        except (IntegrityError, ValidationError) as exc:
            form.add_error(None, exc.messages[0] if isinstance(exc, ValidationError) else 'Another request already reserved a fingerprint. Reload this page.')
            link = member.biometric_mappings.exclude(finger='').first()
    elif not from_alert and request.method == 'POST' and request.POST.get('action') == 'verify' and link:
        try:
            punches = read_export(request.FILES.get('report'))
            with transaction.atomic():
                link = BiometricMapping.objects.select_for_update().get(pk=link.pk)
                if not link.verification_punch:
                    now = timezone.now()
                    for device, code, stamp, direction in punches:
                        when = timezone.make_aware(datetime.fromisoformat(stamp))
                        if ((device, code) == (link.device, link.employee_code)
                                and link.requested_at < when <= now
                                and direction.lower() in ('', 'in', 'check in', 'check-in', 'checkin')):
                            link.verification_punch = when
                            link.save(update_fields=['verification_punch'])
                            audit(request.user, 'fingerprint.verified', link, {'member': pk})
                            break
                    else:
                        raise ValidationError('No fresh matching punch. Check the device clock and ID, scan once, then export again.')
            return redirect('fingerprint', pk=pk)
        except (ValidationError, xlrd.XLRDError) as exc:
            messages.error(request, exc.messages[0] if isinstance(exc, ValidationError) else 'Damaged Excel report.')
    return page(request, 'fingerprint.html', 'Fingerprint setup', member=member, link=link, form=form)
