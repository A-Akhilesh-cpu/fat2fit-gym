import hashlib
import uuid
import calendar
import csv
from datetime import date, timedelta
from decimal import Decimal
from functools import wraps
from urllib.parse import urlencode
from django import forms
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model, login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import Permission
from django.contrib.auth.views import LoginView, PasswordChangeView
from django.core.exceptions import PermissionDenied
from django.core import signing
from django.core.paginator import Paginator
from django.db import transaction, IntegrityError
from django.db.models.deletion import ProtectedError
from django.db.models import Q, Sum, F, Value, BigIntegerField
from django.db.models.functions import Coalesce
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import render, redirect, get_object_or_404
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST, require_http_methods
from .models import Member, Lead, Plan, Membership, Payment, Attendance, Audit, LoginAttempt, active_member_ids, SPTVisit
from .pt_validity import expiring as expiry_rows, expiry_dates, windows_for, active_pt_by_member
from .forms import MemberForm, LeadForm, PlanForm, MembershipForm, PaymentForm, AttendanceForm, AccountForm, PlanEditForm, PaymentCorrectionForm, ReportForm
from .domain import to_paise
from .forms import QuickPlanForm
from .services import paused_gt, purchase, receive_payment, audit, renewal_evidence, attendance_warnings, edit_snapshot, edit_plan, correct_payment
from .reports import REPORTS, report_query, report_row, csv_cell
from .models import WhatsAppWording
from .forms import WhatsAppWordingForm
from .message_templates import enquiry_message, PRESETS, render_message, confirmation, gym_rules
from .attendance_feed import recent_visits
from .models import AttendanceReader, SPTDevicePunch, AttendanceAlert
from django.http import JsonResponse
from .models import Measurement
from .forms import MeasurementForm, MeasurementStatusForm
from .models import BackupRun
from .forms import BackupForm


from .staff_permissions import LABELS
PERMISSIONS = list(LABELS)


def allowed(permission=None, admin=False):
    def decorate(fn):
        @wraps(fn)
        @login_required
        def wrapped(request,*args,**kwargs):
            if not request.user.is_superuser and (admin or (permission and not request.user.has_perm('gym.'+permission))):
                raise PermissionDenied
            return fn(request,*args,**kwargs)
        return wrapped
    return decorate


def page(request, template, title, **context):
    return render(request,template,{'title':title,'today':timezone.localdate(), 'client_fingerprints':settings.CLIENT_FINGERPRINTS_FROM is not None, **context})


def form_page(request, form, title, **context):
    return page(request,'form.html',title,form=form,**context)


@allowed(admin=True)
def backups(request):
    if getattr(settings, 'CLOUD_BACKUPS', False):
        from .cloud_backup_views import cloud_backups
        return cloud_backups(request)
    from .backup_service import create_verified_backup
    form = BackupForm(request.POST if request.method == 'POST' else None, initial={'request_key':uuid.uuid4()})
    if request.method == 'POST' and form.is_valid():
        run, created = BackupRun.objects.get_or_create(request_key=form.cleaned_data['request_key'], defaults={'created_by':request.user})
        if run.created_by_id != request.user.pk:
            raise PermissionDenied
        if created:
            create_verified_backup(run)
        if request.POST.get('action') == 'finish_day' and not created:
            messages.warning(request, 'Start a new backup before signing out. This form was already used; older backups may not include the latest records.')
            return redirect('backups')
        if run.status == 'success':
            if request.POST.get('action') == 'finish_day':
                from .models import OwnerBackupDeadline
                OwnerBackupDeadline.objects.filter(owner=request.user).delete()
                from django.contrib.auth import logout
                logout(request)
                messages.success(request, 'Backup saved and restore check passed. You are signed out; you can now close this browser window.')
                return redirect('login')
            messages.success(request, 'Backup saved and restore check passed.')
        elif run.status == 'failed':
            messages.error(request, 'Backup failed. See the details below and try again after fixing the issue.')
        else:
            messages.warning(request, 'This backup has not finished verification. It is not marked successful.')
        return redirect('backups')
    response = page(request, 'backups.html', 'Backups', form=form,
                    runs=BackupRun.objects.select_related('created_by').order_by('-started_at')[:50],
                    last_success=BackupRun.objects.filter(status='success').order_by('-finished_at').first())
    response['Cache-Control'] = 'private, no-store'
    return response


@allowed(admin=True)
def backup_download(request, pk):
    if getattr(settings, 'CLOUD_BACKUPS', False):
        raise Http404('Cloud backups are downloaded directly when created.')
    from pathlib import Path
    run = get_object_or_404(BackupRun, pk=pk, status='success')
    root = Path(settings.BACKUP_DIR).resolve()
    path = (root / run.filename).resolve()
    if path.parent != root or not run.filename or not path.is_file():
        raise Http404('Backup file is not available on this computer.')
    response = FileResponse(path.open('rb'), as_attachment=True, filename=run.filename, content_type='application/zip')
    response['Cache-Control'] = 'private, no-store'
    return response


@allowed(admin=True)
def whatsapp(request):
    editor_error = None
    form = WhatsAppWordingForm(request.POST if request.method == 'POST' else None)
    if request.method == 'POST':
        if form.is_valid():
            with transaction.atomic():
                wording, _ = WhatsAppWording.objects.update_or_create(kind=form.cleaned_data['kind'], defaults={'message':form.cleaned_data['message']})
                audit(request.user, 'whatsapp.wording_saved', wording, {'kind':wording.kind, 'message':wording.message})
            messages.success(request, 'Message wording saved. No messages have been sent.')
            return redirect('/whatsapp/#' + wording.kind)
        editor_error = form.errors
    saved = dict(WhatsAppWording.objects.values_list('kind', 'message'))
    wording = {kind:saved.get(kind, data['templates'][0][1]) for kind, data in PRESETS.items()}
    editors = []
    for kind, data in PRESETS.items():
        text = request.POST.get('message', '') if editor_error and request.POST.get('kind') == kind else wording[kind]
        editors.append(dict(data, kind=kind, message=text, saved=kind in saved))
    today = timezone.localdate()
    members = Member.objects.filter(Member.registered,archived=False)
    previews = []
    from .models import GymProfile
    from .message_templates import with_location
    profile = GymProfile.details()
    gym_name = profile['name']
    for member in with_package_status(members.filter(legacy_status="",created_at__date=today)).order_by('name'):
        if not member.list_has_package:
            text, brochure = enquiry_message(request, member, gym_name, profile)
            previews.append({'kind':'Awaiting package', 'member':member, 'text':text, 'brochure':brochure})
            continue
        previews.append({'kind':'Welcome', 'member':member, 'text':with_location(render_message(wording['welcome'], {'Name':member.name}), profile)})
    active_ids = active_member_ids(today)
    for member in members.filter(dob__month=today.month, dob__day=today.day).order_by('name'):
        previews.append({'kind':'Birthday', 'member':member, 'text':render_message(wording['birthday'], {'Name':member.name})})
    expiring = expiry_rows(Membership.objects.filter(member__archived=False, member_id__in=active_ids,
        start__lte=today, renewal__isnull=True).select_related('member'), today, today+timedelta(days=5))
    for membership in expiring:
        category = 'Locker' if membership.category=='locker' else ('Personal training' if membership.category=='pt' else 'Gym membership')
        previews.append({'kind':'Membership expiry', 'member':membership.member,
                         'text':render_message(wording['expiry'], {'Name':membership.member.name, 'Type':category, 'Plan':membership.plan_name, 'Date':membership.valid_until.strftime('%d %b %Y')})})
    purchases=Membership.objects.filter(member__archived=False,created_at__date=today).select_related('member').order_by('created_at','pk')
    rules = gym_rules()
    for membership in purchases:
        title, text = confirmation(membership, wording, rules)
        previews.append({'kind':title,'member':membership.member,'text':text})
    payments = Payment.objects.filter(created_at__date=today).select_related('membership__member').order_by('created_at','pk')
    for payment in payments:
        member = payment.membership.member
        amount = Decimal(payment.amount_paise) / 100
        text = (f"Hi {member.name}, Fat2Fit received ₹{amount:,.2f} for {payment.membership.plan_name}. "
                f"Receipt: {payment.receipt}. Note: Payments are non-refundable and non-transferable.")
        previews.append({'kind':'Payment receipt', 'member':member, 'text':text})
    return page(request, 'whatsapp.html', 'WhatsApp messages', previews=previews, editors=editors, editor_error=editor_error)


def setup(request):
    if get_user_model().objects.exists():
        return redirect('login')
    form=AccountForm(request.POST or None)
    if request.method=='POST' and form.is_valid():
        with transaction.atomic():
            if get_user_model().objects.exists():
                return redirect('login')
            user=form.save(commit=False);user.is_superuser=True;user.is_staff=True;user.save()
        login(request,user,backend="django.contrib.auth.backends.ModelBackend")
        return redirect('home')
    return form_page(request,form,'Create your owner account',intro='Local pilot · Choose your own login. No shared/default password. Real device, messages and cloud sync are not connected.',submit='Create owner account',public=True)


class GymLogin(LoginView):
    template_name='login.html'
    redirect_authenticated_user=True

    def dispatch(self,request,*args,**kwargs):
        if not get_user_model().objects.exists():
            return redirect('setup')
        if request.method=='POST':
            key=hashlib.sha256(request.POST.get('username','').strip().lower().encode()).hexdigest()
            self.attempt,_=LoginAttempt.objects.get_or_create(key=key)
            if self.attempt.blocked_until and self.attempt.blocked_until > timezone.now():
                return render(request,'login.html',{'form':self.get_form(),'blocked':'Too many attempts. Try again in 15 minutes.'},status=429)
        return super().dispatch(request,*args,**kwargs)

    def form_invalid(self,form):
        attempt=self.attempt
        if attempt.blocked_until and attempt.blocked_until <= timezone.now():
            attempt.failures=0
        attempt.failures+=1
        if attempt.failures>=5:
            attempt.blocked_until=timezone.now()+timedelta(minutes=15)
        attempt.save()
        return super().form_invalid(form)

    def form_valid(self,form):
        self.attempt.delete()
        return super().form_valid(form)


def with_package_status(rows):
    relevant = Membership.objects.filter(
        Q(member__section='spt', category='spt') |
        (Q(member__section='normal') & ~Q(category='spt')))
    return rows.annotate(list_has_package=Q(pk__in=relevant.values('member_id')))


def dues_query():
    return Membership.objects.select_related('member').annotate(received=Coalesce(Sum('payments__amount_paise'),Value(0),output_field=BigIntegerField())).annotate(outstanding=F('price_paise')-F('received')).filter(outstanding__gt=0)


def total_outstanding():
    return dues_query().values('pk','outstanding').aggregate(total=Sum('outstanding', default=0))['total']


def membership_summary_rows(kind, period, today, dates=None):
    start=today if period=='today' else today.replace(day=1)
    rows=Membership.objects.filter(member__section='normal').select_related('member').order_by('-created_at','-pk')
    if kind=='expiry':
        end=today if period=='today' else today.replace(day=calendar.monthrange(today.year,today.month)[1])
        return expiry_rows(rows.filter(renewal__isnull=True,member__archived=False),start,end,dates)
    return rows.filter(created_at__date__range=(start,today),previous__isnull=kind=='new')


@allowed('view_member')
def membership_list(request):
    kind=request.GET.get('kind','new');period=request.GET.get('period','today')
    if kind not in ('new','renewals','expiry') or period not in ('today','month'):raise Http404
    rows=membership_summary_rows(kind,period,timezone.localdate())
    title={'new':'New memberships','renewals':'Renewals','expiry':'Unrenewed expiry'}[kind]
    return page(request,'memberships.html',title+(' today' if period=='today' else ' this month'),rows=Paginator(rows,25).get_page(request.GET.get('page')),filter_query=urlencode({'kind':kind,'period':period}),expiry_report=kind=='expiry')


@login_required
def landing(request):
    if request.user.has_perm('gym.open_new_clients'):
        return new_clients(request)
    if request.user.has_perm('gym.open_dashboard'):
        return dashboard(request)
    return page(request, 'staff_home.html', 'Workspace')


@allowed('open_new_clients')
def new_clients(request):
    today = timezone.localdate()
    custom = 'from' in request.GET or 'to' in request.GET
    first, last = today.replace(day=1), today
    start = request.GET.get('from', '') if custom else first.isoformat()
    end = request.GET.get('to', '') if custom else last.isoformat()
    error = ''
    if custom:
        try:
            first, last = date.fromisoformat(start), date.fromisoformat(end)
            if first > last:
                error = 'From must be on or before To.'
        except ValueError:
            error = 'Choose both a From date and a To date.'
    clients = Member.objects.none() if error else Member.objects.filter(
        legacy_status="",created_at__date__range=(first, last)).order_by('-created_at', '-pk')
    return page(request, 'new_clients.html', 'New clients',
                rows=Paginator(clients, 36).get_page(request.GET.get('page')),
                range_error=error, custom=custom, first=first, last=last, start=start, end=end,
                filter_query=urlencode({'from': start, 'to': end}) if custom else '')


@allowed('open_dashboard')
def dashboard(request):
    today=timezone.localdate()
    active=Member.objects.filter(Member.registered,section="normal",archived=False,pk__in=active_member_ids(today))
    members=Member.objects.filter(Member.registered,section="normal",archived=False)
    finance=request.user.is_superuser or request.user.has_perm('gym.view_payment')
    sums={}
    if finance:
        sums={'today_collection':Payment.objects.filter(date=today).aggregate(total=Sum('amount_paise'))['total'] or 0,'month_collection':Payment.objects.filter(date__gte=today.replace(day=1),date__lte=today).aggregate(total=Sum('amount_paise'))['total'] or 0,'balance':total_outstanding()}
    if request.user.has_perm('gym.view_membership') and not finance:
        sums['balance']=total_outstanding()
    if request.user.has_perms(['gym.view_member','gym.view_membership']):
        from .personal_training import overview
        sums['training'] = overview(include_spt=request.user.has_perm('gym.view_sptvisit'))
    dates = expiry_dates()
    packaged=Membership.objects.filter(member__section='normal').exclude(category='spt').values('member_id')
    summaries={'no_plan_count':members.exclude(pk__in=packaged).count()}
    if request.user.is_superuser:
        from .models import TrainerVisit
        trainer_visits=TrainerVisit.objects.filter(day=today,status='present')
        summaries.update(trainers_morning=trainer_visits.filter(batch='morning').count(),
                         trainers_evening=trainer_visits.filter(batch='evening').count())
    if finance or request.user.has_perm('gym.view_member'):
        from .dashboard_charts import dashboard_charts
        summaries.update(dashboard_charts(request, today, finance))
    if request.user.has_perm('gym.view_member'):
        summaries['birthdays'] = Member.objects.filter(
            archived=False, dob__month=today.month, dob__day=today.day,
        ).filter(Q(legacy_status='') | Q(converted_at__isnull=False)).order_by('name', 'pk')
        for kind,label in [('new','new'),('renewals','renew'),('expiry','expiry')]:
            for period in ('today','month'):
                summaries[label+'_'+period]=membership_summary_rows(kind,period,today,dates).count()
    if request.user.has_perm('gym.view_lead'):
        summaries.update(leads_month=Lead.objects.filter(created_at__date__range=(today.replace(day=1),today)).count(),leads_year=Lead.objects.filter(created_at__date__range=(today.replace(month=1,day=1),today)).count(),lead_calls_today=Lead.objects.filter(member__isnull=True,next_call=today).count())
    if request.user.has_perm("gym.view_membership"):summaries['pending_today_count']=dues_query().filter(due_date=today).count()
    from .record_alerts import panel
    return page(request,'dashboard.html','Dashboard',alerts=panel(request, compact=True),active_count=active.count(),inactive_count=members.filter(pk__in=packaged).exclude(pk__in=active).distinct().count(),total_members=Member.objects.filter(Member.registered).count(),visits=Attendance.objects.filter(member__section='normal',day=today).values('member_id').distinct().count(),expiry=expiry_rows(Membership.objects.filter(renewal__isnull=True,member__section="normal",member__archived=False).select_related('member'),today,today+timedelta(days=5),dates)[:8],due_rows=dues_query().order_by('due_date')[:8] if finance else [],recent=members.filter(legacy_status='').order_by('-created_at')[:5],lead_count=Lead.objects.filter(member__isnull=True).count() if request.user.is_superuser or request.user.has_perm('gym.view_lead') else None,**sums,**summaries)


@allowed('view_member')
def members(request, old_clients=False):
    return member_directory(request,old_clients)


def member_directory(request,old_clients=False,convert=False):
    revision=directory_revision()
    query=request.GET.get('q','').strip();status=request.GET.get('status','')
    section=request.GET.get('section','all')
    if section not in ('normal','spt','all'):section='all'
    rows=Member.objects.defer('legacy_data').order_by('-member_number')
    if old_clients:
        rows=rows.exclude(legacy_status='').filter(converted_at__isnull=True)
    else:
        rows=rows.filter(Member.registered)
    if not request.user.has_perm('gym.view_sptvisit'):
        rows=rows.filter(section='normal')
    if convert:
        section='normal'
        rows=rows.filter(archived=False)
    if section!='all':rows=rows.filter(section=section)
    if query:
        condition=Q(name__icontains=query)|Q(phone__icontains=query)
        if query.lstrip('#').isdecimal() and len(query)<=12:condition|=Q(member_number=int(query.lstrip('#')))
        rows=rows.filter(condition)
    active=active_member_ids(timezone.localdate())
    if status=='active':rows=rows.filter(pk__in=active,archived=False)
    elif status in ('inactive','none'):
        relevant=Membership.objects.filter(Q(member__section='spt',category='spt') | (Q(member__section='normal') & ~Q(category='spt'))).values('member_id')
        rows=rows.filter(archived=False)
        rows=rows.filter(Q(pk__in=relevant)|Q(legacy_status='Inactive',converted_at__isnull=True,memberships__isnull=True)).exclude(pk__in=active).distinct() if status=='inactive' else rows.exclude(pk__in=relevant).filter(Q(converted_at__isnull=False)|Q(legacy_status__in=['','No membership']))
    elif old_clients and status in ('hold','cancelled'):
        rows=rows.filter(legacy_status=status.title(),memberships__isnull=True,archived=False)
    elif status=='archived':rows=rows.filter(archived=True)
    elif status!='all':rows=rows.filter(archived=False)
    batch=request.GET.get('batch','')
    gender=request.GET.get('gender','')
    month=request.GET.get('month','')
    batches=Member._meta.get_field('batch').choices
    genders=[choice for choice in Member._meta.get_field('gender').choices if choice[0]!='other']
    if batch in dict(batches):rows=rows.filter(batch=batch)
    else:batch=''
    if gender in dict(genders):rows=rows.filter(gender=gender)
    else:gender=''
    if month:
        try:
            joined = date.fromisoformat(month + '-01')
        except ValueError:
            month = ''
        else:
            rows = rows.filter(Q(legacy_status="",created_at__year=joined.year,created_at__month=joined.month) | Q(legacy_joined_on__year=joined.year,legacy_joined_on__month=joined.month))
    photo_filter=request.GET.get('photo','')
    if photo_filter=='missing':rows=rows.filter(photo='')
    elif photo_filter=='present':rows=rows.exclude(photo='')
    else:photo_filter=''
    fingerprint = request.GET.get('fingerprint', '') if settings.CLIENT_FINGERPRINTS_FROM is not None else ''
    linked = Member.objects.filter(biometric_mappings__verification_punch__isnull=False).values('pk')
    if fingerprint == 'missing':
        rows = rows.exclude(pk__in=linked)
    elif fingerprint == 'linked':
        rows = rows.filter(pk__in=linked)
    filters={'fingerprint':fingerprint,'section':section,'q':query,'status':status,'batch':batch,'gender':gender,'month':month,'photo':photo_filter}
    page_sizes = (25, 50, 100, 500, 1000)
    per_page = 15
    if old_clients:
        per_page = next((size for size in page_sizes if str(size) == request.GET.get('per_page')), 25)
        filters['per_page'] = per_page
        rows = rows.annotate(list_active=Q(pk__in=active))
    rows = with_package_status(rows)
    filter_query=urlencode({k:v for k,v in filters.items() if v})
    if not convert: request.session['member_list_query']=urlencode({**filters,'page':request.GET.get('page','1')})
    return page(request,'members.html','Convert existing member to SPT' if convert else 'Old clients' if old_clients else 'Members',convert=convert,revision=revision,old_clients=old_clients,page_sizes=page_sizes,per_page=per_page,rows=Paginator(rows,per_page).get_page(request.GET.get('page')),
                query=query,status=status,section=section,batch=batch,gender=gender,month=month,photo_filter=photo_filter,
                batches=batches,genders=genders,filter_query=filter_query)


@allowed('change_member')
def member_photo(request,pk):
    member=get_object_or_404(Member,pk=pk,archived=False)
    return photo_form(request, member)


def photo_form(request, member):
    from .forms import MemberPhotoForm
    old_photo=member.photo.name
    form=MemberPhotoForm(request.POST if request.method=='POST' else None,request.FILES or None,instance=member)
    if request.method=='POST' and form.is_valid():
        saved_photo=None
        try:
            with transaction.atomic():
                member.photo=form.cleaned_data['photo']
                member.photo.save(member.photo.name, member.photo.file, save=False)
                saved_photo=member.photo.name
                member.save(update_fields=['photo'])
                audit(request.user,'member.photo_updated',member,{'previous_photo':old_photo,'photo':saved_photo})
        except Exception:
            if saved_photo:member.photo.storage.delete(saved_photo)
            raise
        messages.success(request,'Photo saved. Member ID and history are unchanged.')
        return redirect('spt_member' if member.section=='spt' else 'member',pk=member.pk)
    return form_page(request,form,'Member photo',submit='Save photo',intro=f'{member.name} · #{member.member_number}. Confirm this is the right member before taking a photo.')


@allowed()
def member_detail(request,pk,spt=False):
    member=get_object_or_404(with_package_status(Member.objects.all()),pk=pk)
    if not request.user.has_perm('gym.view_sptvisit' if member.section=='spt' else 'gym.view_member'):raise PermissionDenied
    if member.section=='spt' and not spt:return redirect('spt_member',pk=pk)
    if spt and member.section!='spt':return redirect('member',pk=pk)
    conversion_promise = member.legacy_data.get('promised_date')
    if conversion_promise and member.memberships.exclude(reason='legacy.carry_forward').exists():
        conversion_promise = None
    packages = list(member.memberships.select_related('trainer').order_by('-start').prefetch_related('payments','training_photos','spt_visits'))
    active_pt = active_pt_by_member(packages).get(member.pk)
    return page(request,'member.html',member.name,member=member,active_pt=active_pt,latest_gt=member.memberships.filter(category='fitness').order_by('-end','-pk').first(),conversion_promise=conversion_promise,fingerprint_link=member.biometric_mappings.exclude(finger='').first() if settings.CLIENT_FINGERPRINTS_FROM is not None else None,cancelled=Membership.history.filter(member=member,cancelled_at__isnull=False).order_by('-cancelled_at').prefetch_related('payments') if request.user.is_superuser else [],memberships=packages,attendance=member.attendance.order_by('-day')[:12],return_query=request.session.get('member_list_query',''))


@allowed(admin=True)
def member_progress(request, pk):
    member = get_object_or_404(Member, pk=pk)
    form = MeasurementForm(request.POST if request.method == 'POST' else None, request.FILES or None,
                           instance=Measurement(member=member), initial={'request_key':uuid.uuid4(), 'height_cm':member.height_cm})
    if request.method == 'POST' and form.is_valid():
        saved = None
        try:
            with transaction.atomic():
                member = Member.objects.select_for_update().get(pk=member.pk)
                if member.archived:
                    raise ValueError('Restore the member before adding new measurements.')
                existing = Measurement.objects.filter(request_key=form.cleaned_data['request_key']).first()
                if existing:
                    if existing.member_id != member.pk or existing.created_by_id != request.user.pk:
                        raise ValueError('This submission belongs to another record. Reload the page.')
                else:
                    saved = form.save(commit=False)
                    saved.created_by = request.user
                    saved.request_key = form.cleaned_data['request_key']
                    saved.save()
                    audit(request.user, 'measurement.added', saved, {'member_id':member.pk,'day':str(saved.day)})
            messages.success(request, 'Measurements saved. Earlier records are preserved.')
            return redirect('member_progress', pk=member.pk)
        except Exception as exc:
            if saved and saved.photo and saved.photo._committed:
                saved.photo.delete(save=False)
            if isinstance(exc, ValueError):
                form.add_error(None, str(exc))
            else:
                raise
    fields = [('weight_kg','Weight','kg'), ('height_cm','Height','cm'), ('waist_cm','Waist','cm'),
              ('chest_cm','Chest','cm'), ('hips_cm','Hips','cm'), ('arm_cm','Arm','cm'), ('thigh_cm','Thigh','cm')]
    if member.section=='spt':
        fields += [(f+'_cm',label,'cm') for f,label in [('neck','Neck'),('shoulder','Shoulder'),('chest_expanded','Chest expanded'),('forearm','Forearm'),('upper_abs','Upper abs'),('lower_abs','Lower abs'),('calf','Calf')]]
    rows = list(member.measurements.filter(is_incorrect=False).select_related('created_by').order_by('-day','-created_at','-pk'))
    records = []
    for index, record in enumerate(rows):
        previous = rows[index+1] if index+1 < len(rows) else None
        changes = {key:getattr(record,key)-getattr(previous,key) if previous and getattr(record,key) is not None and getattr(previous,key) is not None else None for key, _, _ in fields}
        records.append({'record':record, 'previous':previous, 'changes':changes,
                        'cells':[{'label':label,'value':getattr(record,key),'unit':unit,'change':changes[key]} for key,label,unit in fields]})
    response = page(request, 'progress.html', 'Measurements & progress', member=member, form=form,
                    measurement_fields=fields,records=Paginator(records,20).get_page(request.GET.get('page')),
                    incorrect_records=[{'record':record,'cells':[{'label':label,'value':getattr(record,key),'unit':unit} for key,label,unit in fields]} for record in member.measurements.filter(is_incorrect=True).select_related('created_by').order_by('-day','-pk')],
                    status_history=Audit.objects.filter(object_type='measurement',object_id__in=member.measurements.values('pk'),action='measurement.status_changed').select_related('actor').order_by('-at','-pk'))
    response['Cache-Control'] = 'private, no-store'
    return response


@allowed(admin=True)
def measurement_status(request, pk):
    record = get_object_or_404(Measurement.objects.select_related('member'), pk=pk)
    action = 'restore' if record.is_incorrect else 'incorrect'
    form = MeasurementStatusForm(request.POST if request.method == 'POST' else None,
                                 initial={'action':action, 'version':record.status_version})
    if request.method == 'POST' and form.is_valid():
        with transaction.atomic():
            record = Measurement.objects.select_for_update().select_related('member').get(pk=pk)
            desired = form.cleaned_data['action'] == 'incorrect'
            if record.status_version != form.cleaned_data['version'] or record.is_incorrect == desired:
                form.add_error(None, 'This record has changed. Reopen it from the progress page before making another change.')
            else:
                before = record.is_incorrect
                record.is_incorrect = desired
                record.status_version += 1
                record.save(update_fields=['is_incorrect','status_version'])
                audit(request.user, 'measurement.status_changed', record,
                      {'before_incorrect':before,'after_incorrect':desired,'reason':form.cleaned_data['reason'],
                       'member_id':record.member_id,'day':str(record.day)})
                messages.success(request, 'Record marked as incorrect. Comparisons updated.' if desired else 'Record restored. Comparisons updated.')
                return redirect('member_progress', pk=record.member_id)
    response = page(request, 'measurement_status.html', 'Restore measurement' if record.is_incorrect else 'Mark measurement as incorrect',
                    record=record, form=form)
    response['Cache-Control'] = 'private, no-store'
    return response


@transaction.atomic
def staff_member_edit(request, pk):
    from .forms import StaffMemberDetailsForm
    if not request.user.has_perm('gym.edit_member_details'):
        raise PermissionDenied
    members = Member.objects.select_for_update() if request.method == 'POST' else Member.objects
    member = get_object_or_404(members, pk=pk, archived=False)
    is_spt = member.section == 'spt'
    if not request.user.has_perm('gym.view_sptvisit' if is_spt else 'gym.view_member'):
        raise PermissionDenied
    form = StaffMemberDetailsForm(request.POST if request.method == 'POST' else None, instance=member)
    if request.method == 'POST' and form.is_valid():
        if form.changed_data:
            member.save(update_fields=form.changed_data)
            audit(request.user, 'member.updated', member, {'fields': form.changed_data})
        messages.success(request, 'Member details updated.')
        return redirect('spt_member' if is_spt else 'member', pk=pk)
    return form_page(request, form, 'Edit member', member=member, submit='Save changes')


@allowed()
def member_form(request,pk=None,lead_id=None,spt=False):
    if pk and not request.user.is_superuser:
        return staff_member_edit(request, pk)
    if not request.user.has_perm('gym.add_member'):raise PermissionDenied
    if spt and not request.user.has_perm('gym.view_sptvisit'):raise PermissionDenied
    member=get_object_or_404(Member,pk=pk) if pk else None
    lead=get_object_or_404(Lead,pk=lead_id) if lead_id else None
    if lead and not (request.user.is_superuser or request.user.has_perm('gym.view_lead')):raise PermissionDenied
    if lead and lead.member_id:return redirect('member',pk=lead.member_id)
    initial={'location':'Vijayawada','member_number':Member.next_number() if not member else member.member_number}
    if lead:
        initial.update({name:getattr(lead,name) for name in ['name','phone','email','no_whatsapp','location','batch']})
    form=MemberForm(request.POST or None,request.FILES or None,instance=member,initial={} if member else initial)
    if not member:
        form.fields.pop('whatsapp_updates', None)
        form.fields['gender'].widget = forms.RadioSelect()
        form.fields['gender'].widget.choices = [('male', 'Male'), ('female', 'Female')]
        form.fields['batch'].label = 'Group'
    if lead:
        form.fields['photo'].required=False
        form.add_promise_field()
    packages=[]
    can_purchase=request.user.has_perm('gym.add_membership')
    if not member:
        if any(request.POST.get('add_'+category) for category in ('fitness','pt','spt','locker')) and not can_purchase:raise PermissionDenied
        if can_purchase:
            categories=[('spt','Super Personal Training sessions')] if spt else [('fitness','Gym package (GT / GT + PT / Strength)'),('locker','Locker package')]
            if not spt and (request.POST.get('add_pt') == 'on' or Plan.for_sale().filter(category='pt').exists()):
                categories.append(('pt', 'PT (active GT required)'))
            if lead and not spt:
                categories.insert(1,('spt','Super Personal Training sessions'))
            for category,label in categories:
                selected=request.POST.get('add_'+category)=='on'
                package=MembershipForm(request.POST if selected else None,prefix=category,initial={'start':timezone.localdate(),'paid':0,'request_key':uuid.uuid4()})
                if not request.user.has_perm('gym.assign_pt_trainer'):
                    package.fields.pop('trainer')
                package.fields['plan'].queryset=Plan.for_sale().filter(category=category)
                if category!='locker':package.fields.pop('locker_number',None)
                if category=='spt':
                    package.fields['start'].help_text='SPT start date. This session package has no expiry date.'
                packages.append({'category':category,'label':label,'selected':selected,'form':package})
    valid=form.is_valid() if request.method=='POST' else False
    if lead and request.POST.get('add_spt')=='on' and any(request.POST.get('add_'+category)=='on' for category in ('fitness','pt')):
        form.add_error(None,'Choose either SPT or normal gym/personal training packages. SPT members are managed separately and gym entry for their sessions is included.')
        valid=False
    for package in packages:
        if not package['selected']:
            continue
        purchase_form = package['form']
        if not purchase_form.is_valid():
            valid=False
        elif lead and form.cleaned_data.get('promised_date'):
            sale = purchase_form.cleaned_data
            if sale['paid'] < sale['price'] and not sale['due_date']:
                sale['due_date'] = form.cleaned_data['promised_date']
    if request.method=='POST' and valid:
        saved_photo=None
        try:
            with transaction.atomic():
                if lead:
                    lead=get_object_or_404(Lead.objects.select_for_update(),pk=lead.pk)
                    if lead.member_id:return redirect('member',pk=lead.member_id)
                obj=form.save(commit=False)
                if member and not Member.objects.select_for_update().filter(pk=member.pk,section=member.section,archived=member.archived,member_number=member.member_number).exists():
                    raise ValueError('This member changed or was removed. Refresh the member list.')
                if not member:
                    obj.member_number = Member.next_number(allocate=True)
                    obj.section='spt' if spt or (lead and request.POST.get('add_spt')=='on') else 'normal'
                if lead and not obj.photo:obj.photo=lead.photo.name
                obj.save()
                if request.FILES.get('photo'):saved_photo=obj.photo.name
                for package in packages:
                    if package['selected']:purchase(request.user,obj,package['form'].cleaned_data)
                if lead:lead.member=obj;lead.save(update_fields=['member'])
                audit(request.user,'member.updated' if member else 'member.created',obj,{'lead_id':lead.pk if lead else None})
            messages.success(request,'Member details updated.' if member else ('Member and selected packages/payments saved.' if any(p['selected'] for p in packages) else 'Member details saved. No package selected; find them under Awaiting package until a plan is added.'))
            if not member and request.user.is_superuser and settings.CLIENT_FINGERPRINTS_FROM is not None:
                return redirect('fingerprint',pk=obj.pk)
            return redirect('member',pk=obj.pk) if request.user.has_perm('gym.view_member') else redirect('/')
        except (IntegrityError,ValueError) as exc:
            if saved_photo:
                # New uploads are uniquely named; remove only this rolled-back file.
                obj.photo.storage.delete(saved_photo)
            if not member:
                form.instance.pk=None;form.instance._state.adding=True
            form.add_error(None,str(exc) if isinstance(exc,ValueError) else 'This record changed or the member number is already used. Review and try again.')
    return form_page(request,form,'Edit member' if pk else ('Add SPT member' if spt else ('Complete member registration' if lead else 'Add member')),intro=('Register directly in SPT. Select an SPT session pack below, or add it later.' if spt else 'Complete registration and select the required gym or locker package below.') if not member else 'Update the member details.',lead=lead,registration=not member,submit='Save member & selected packages' if packages else 'Save member',packages=packages,plan_prices=[{'id':p.pk,'price':str(Decimal(p.price_paise)/100),'coached':p.is_coached,'pt':p.category=='pt','days':p.days} for p in Plan.for_sale()] if packages else [])


@allowed(admin=True)
@require_POST
def delete_member(request, pk):
    try:
        with transaction.atomic():
            member = get_object_or_404(Member.objects.select_for_update(), pk=pk)
            if request.POST.get('confirm_number', '').strip() != str(member.member_number):
                messages.error(request, 'Enter the matching member number to confirm deletion.')
                return redirect('member', pk=pk)
            destination = 'spt' if member.section == 'spt' else 'members'
            if member.legacy_status and not member.converted_at:
                destination = 'old_clients'
            if member.has_active_plan:
                messages.error(request,'An active plan prevents deletion. Check the membership dates or remaining SPT sessions.')
                return redirect('member',pk=pk)
            photo = member.photo
            member.biometric_mappings.all().delete()
            audit(request.user, 'member.deleted', member)
            try:
                with transaction.atomic():
                    member.delete()
            except ProtectedError:
                # Keep protected receipts and attendance reachable by their original foreign keys.
                member.archived=True
                member.deleted_at=timezone.now()
                member.save(update_fields=['archived','deleted_at'])
                messages.success(request,'Member removed. Linked history has been retained.')
                return redirect(destination)
            if photo:
                transaction.on_commit(lambda: photo.delete(save=False), robust=True)
    except ProtectedError as exc:
        linked = sorted({str(record._meta.verbose_name) for record in exc.protected_objects})
        messages.error(request, f"Cannot delete this member. Linked records: {', '.join(linked)}. Use Archive to keep their history.")
        return redirect('member', pk=pk)
    except IntegrityError:
        messages.error(request, 'Deletion failed. Refresh the profile and check for new linked records.')
        return redirect('member', pk=pk)
    messages.success(request, 'Member deleted.')
    return redirect(destination)


@allowed(admin=True)
@require_POST
def archive_member(request,pk):
    member=get_object_or_404(Member,pk=pk)
    member.archived=not member.archived;member.save(update_fields=['archived'])
    audit(request.user,'member.archived' if member.archived else 'member.restored',member)
    messages.success(request,'Member visibility updated. Financial and attendance history retained.')
    return redirect('member',pk=pk)


@allowed('view_lead')
def leads(request):
    rows=Lead.objects.select_related('member').order_by('member_id','next_call','-created_at')
    open_only=request.GET.get('status')=='open'
    if open_only:rows=rows.filter(member__isnull=True)
    today=timezone.localdate();title='Open leads' if open_only else 'Leads'
    period=request.GET.get('period')
    if period in ('month','year'):
        start=today.replace(day=1) if period=='month' else today.replace(month=1,day=1)
        rows=rows.filter(created_at__date__range=(start,today));title='Leads added this '+period
    if request.GET.get('calls')=='today':
        rows=rows.filter(member__isnull=True,next_call=today);title="Today's lead reminders"
    return page(request,'leads.html',title,rows=rows,open_only=open_only,filtered=bool(request.GET))


@allowed('view_lead')
@allowed('delete_lead')
@require_POST
@transaction.atomic
def delete_lead(request,pk):
    lead=get_object_or_404(Lead.objects.select_for_update(),pk=pk)
    if lead.member_id:
        messages.error(request,'This lead has joined. The member and lead were kept.')
    elif request.POST.get('confirm')!=str(pk):
        messages.error(request,'Confirm the lead before deleting.')
    else:
        photo=lead.photo
        audit(request.user,'lead.deleted',lead,{'name':lead.name})
        lead.delete()
        if photo and not Member.objects.filter(photo=photo.name).exists() and not Lead.objects.filter(photo=photo.name).exists():
            transaction.on_commit(lambda: photo.delete(save=False),robust=True)
        messages.success(request,'Lead deleted.')
    return redirect('leads')


@allowed()
def lead_form(request,pk=None):
    if not request.user.has_perm('gym.change_lead' if pk else 'gym.add_lead'):raise PermissionDenied
    lead=get_object_or_404(Lead,pk=pk) if pk else None
    if lead and lead.member_id:return redirect('member',pk=lead.member_id)
    form=LeadForm(request.POST if request.method=='POST' else None,request.FILES or None,instance=lead)
    if request.method=='POST' and form.is_valid():
        with transaction.atomic():
            if lead:
                current=get_object_or_404(Lead.objects.select_for_update(),pk=pk)
                if current.member_id:return redirect('member',pk=current.member_id)
            obj=form.save()
            audit(request.user,'lead.updated' if lead else 'lead.created',obj)
        messages.success(request,'Lead saved.')
        if not lead and not request.user.has_perm('gym.view_lead'):
            request.session['new_lead_confirmation'] = obj.pk
            return redirect('lead_confirmation')
        return redirect(f'/leads/#lead-{obj.pk}')
    return form_page(request,form,'Follow up / edit lead' if pk else 'Add lead',submit='Save lead',intro='Choose a date for the next follow-up.' if pk else '')


@allowed('add_lead')
def lead_confirmation(request):
    lead = get_object_or_404(Lead, pk=request.session.get('new_lead_confirmation'))
    return page(request, 'lead_confirmation.html', 'Lead saved', lead=lead)


def _create_plan(actor, data):
    with transaction.atomic():
        plan = Plan.objects.create(
            name=data['name'], category=data['category'], includes_pt=data['includes_pt'],
            session_limit=data['session_limit'], days=data['days'], price_paise=to_paise(data['price']),
        )
        audit(actor, 'plan.created', plan)
        return plan


@allowed('view_plan')
@require_http_methods(['GET', 'HEAD', 'POST'])
def plans(request):
    quick_forms = {}
    if request.method == 'POST':
        if not request.user.is_superuser:
            raise PermissionDenied
        group = request.GET.get('add')
        if group not in QuickPlanForm.modes:
            raise Http404
        form = QuickPlanForm(group, request.POST)
        quick_forms[group] = form
        if form.is_valid():
            try:
                plan = _create_plan(request.user, form.cleaned_data)
            except IntegrityError:
                form.add_error(None, 'A plan with this name already exists. Refresh and check the catalogue.')
            else:
                messages.success(request, f'{plan.display_name} added.')
                return redirect(reverse('plans') + f'#plan-{plan.pk}')
    if request.user.is_superuser:
        for key in QuickPlanForm.modes:
            if key not in quick_forms:
                quick_forms[key] = QuickPlanForm(key)
    groups = {
        'gt': ('GT · General Training', 'Gym equipment for self-guided workouts. Add PT any time during GT.'),
        'pt': ('PT · Personal Training', 'Choose 1, 2, 3, 6 or 12 months. PT pauses when GT expires and resumes when you renew GT.'),
        'combo': ('GT + PT · Personal & General Training', 'Trainer and gym equipment for the full plan duration.'),
        'strength': ('Strength', 'Strength equipment only, without treadmill or cycling.'),
        'spt': ('Super Personal Training', 'Session packages with no expiry.'),
        'locker': ('Locker', 'Locker rental.'),
        'stopped': ('Stopped plans', 'Existing memberships keep their original terms.'),
    }
    rows = {key: [] for key in groups}
    for plan in Plan.objects.order_by('days', 'session_limit', 'name'):
        key = plan.catalogue_group
        if not plan.available and plan.name == 'Previous software · ' + plan.category:
            continue
        if key == 'locker' and not plan.available:
            key = 'stopped'
        rows[key].append(plan)
    sections = [dict(key=k, title=title, description=description, plans=rows[k], form=quick_forms.get(k))
                for k, (title, description) in groups.items() if rows[k] or k == 'pt' or k in quick_forms]
    return page(request,'plans.html','Plans',sections=sections)


@allowed(admin=True)
def plan_form(request):
    monthly = request.GET.get('monthly') == 'pt'
    form=PlanForm(request.POST or None, initial={'category':'pt','days':30,'name':'PT'} if monthly else {})
    if monthly:
        for field in ('category','days','name'):
            form.fields[field].disabled = True
        form.fields['price'].label = 'PT monthly price (₹)'
    if request.method=='POST' and form.is_valid():
        try:
            _create_plan(request.user, form.cleaned_data)
            return redirect('plans')
        except IntegrityError:form.add_error('name','A plan with this name already exists.')
    return form_page(request,form,'Create plan',submit='Save plan',intro='Use approved prices. Changes to future catalogue entries do not alter existing purchases.')


@allowed(admin=True)
def plan_edit(request,pk):
    plan=get_object_or_404(Plan,pk=pk)
    initial={**edit_snapshot(plan),'price':Decimal(plan.price_paise)/100,'original':signing.dumps(edit_snapshot(plan),salt='plan-edit')}
    if request.method=='POST' and request.POST.get('availability') in ('stop','resume'):
        available=request.POST['availability']=='resume'
        try:
            edit_plan(request.user,plan,{**initial,'original':request.POST.get('original',''),
                'available':available,'reason':'Resumed sales' if available else 'Stopped sales'})
        except ValueError as exc:
            messages.error(request,str(exc))
            return redirect('plan_edit',pk=pk)
        messages.success(request,'Plan available again.' if available else 'Plan stopped for new purchases and renewals. Existing memberships are unchanged.')
        return redirect('plans')
    form=PlanEditForm(request.POST or None,initial=initial)
    if plan.membership_set.exists():form.fields['category'].disabled=True
    if request.method=='POST' and form.is_valid():
        try:
            edit_plan(request.user,plan,form.cleaned_data)
            messages.success(request,'Plan updated. Existing purchased memberships are unchanged.')
            return redirect('plans')
        except (ValueError,IntegrityError) as exc:
            form.add_error(None,str(exc) if isinstance(exc,ValueError) else 'A plan with this name already exists.')
    return form_page(request,form,'Edit / stop plan',submit='Save plan changes',catalogue_plan=plan,plan_token=initial['original'],intro='Use Save plan changes to update the details below.')


@allowed(admin=True)
@require_POST
@transaction.atomic
def cancel_subscription(request,pk,subscription):
    member=get_object_or_404(Member.objects.select_for_update(),pk=pk)
    item=get_object_or_404(Membership.objects.select_for_update(),member=member,pk=subscription)
    reason=request.POST.get('reason','').strip()
    if not reason or len(reason)>300 or request.POST.get('confirm')!='yes':
        messages.error(request,'Confirm the subscription and enter a reason.')
    else:
        before={'plan':item.plan_name,'member_number':member.member_number,
                'paid_paise':item.paid,'balance_paise':item.balance,'previous':item.previous_id}
        item.cancelled_at=timezone.now()
        item.previous=None
        item.save(update_fields=['cancelled_at','previous'])
        audit(request.user,'membership.cancelled',item,{'before':before,'reason':reason})
        messages.success(request,'Subscription removed. Payments and receipts are retained. Apply any agreed discount when adding the next plan.')
    return redirect('spt_member' if member.section=='spt' else 'member',pk=pk)


@allowed()
@require_POST
@transaction.atomic
def edit_promise(request, pk, membership_id=None):
    member = get_object_or_404(Member.objects.select_for_update(), pk=pk, archived=False)
    permission = 'gym.view_sptvisit' if member.section == 'spt' else 'gym.view_member'
    if not request.user.has_perm(permission):
        raise PermissionDenied
    destination = redirect('spt_member' if member.section == 'spt' else 'member', pk=pk)
    if membership_id is not None:
        target = get_object_or_404(member.memberships.select_for_update(), pk=membership_id)
        if target.balance <= 0:
            messages.error(request, 'There is no outstanding balance for this membership.')
            return destination
        old = target.due_date.isoformat() if target.due_date else ''
    else:
        target = member
        old = member.legacy_data.get('promised_date')
        if not old or member.memberships.exclude(reason='legacy.carry_forward').exists():
            messages.error(request, 'Review the current membership before updating the promise.')
            return destination
    if request.POST.get('original') != old:
        messages.error(request, 'The promised date changed. Review the latest date and try again.')
        return destination
    try:
        new = date.fromisoformat(request.POST.get('due_date', ''))
    except ValueError:
        messages.error(request, 'Choose a valid promised payment date.')
        return destination
    if old != new.isoformat():
        if target is member:
            member.legacy_data['promised_date'] = new.isoformat()
            member.save(update_fields=['legacy_data'])
        else:
            target.due_date = new
            target.save(update_fields=['due_date'])
        audit(request.user, 'payment.promise_updated', target, {
            'before': {'due_date': old}, 'after': {'due_date': new.isoformat()},
        })
        messages.success(request, 'Promised payment date updated.')
    return destination


@allowed('add_membership')
def membership_form(request,pk,previous_id=None):
    member=get_object_or_404(Member,pk=pk)
    previous=get_object_or_404(Membership,pk=previous_id,member=member) if previous_id else None
    error='';start=timezone.localdate()
    resume = paused_gt(member) if not previous or previous.category == 'fitness' else None
    if resume and previous and previous.pk != resume.pk:
        resume = None
    if previous:
        try:start=renewal_evidence(previous)
        except ValueError as exc:error=str(exc)
    available_plans=Plan.for_sale()
    available_plans=available_plans.filter(category__in=['spt','locker']) if member.section=='spt' else available_plans.exclude(category='spt')
    if resume and previous:
        available_plans = available_plans.filter(category='fitness',includes_pt=False)
    plan=previous.plan if previous and previous.plan.available else None
    if resume and previous and (not plan or plan.includes_pt):
        plan = available_plans.first()
    elif previous and not plan:
        plan = available_plans.filter(category=previous.category,includes_pt=previous.includes_pt,days=previous.plan.days).first()
    if not previous and member.section!='spt':
        plan=available_plans.first()
    initial={'locker_number':previous.locker_number if previous else '', 'plan':plan,'start':start,'price':Decimal(plan.price_paise)/100 if plan else None,'paid':0,'request_key':uuid.uuid4()}
    if not previous and member.legacy_data.get('promised_date') and not member.memberships.exclude(reason='legacy.carry_forward').exists():
        initial['due_date'] = member.legacy_data['promised_date']
    if request.user.has_perm('gym.assign_pt_trainer') and previous and previous.trainer_id and previous.trainer.active:
        initial['trainer']=previous.trainer_id
    form=MembershipForm(request.POST or None,initial=initial)
    if not request.user.has_perm('gym.assign_pt_trainer'):
        form.fields.pop('trainer')
    if member.section=='spt':form.fields['plan'].empty_label='Select a plan'
    form.fields['plan'].queryset=available_plans
    form.fields['start'].label = 'Start date'
    if resume and request.user.has_perm('gym.backdate_membership'):
        form.fields['start'].help_text = 'GT renewal can start after the last GT expiry. Earlier dates use PT days from that date.'
        if previous:
            form.fields['start'].widget.attrs.update(min=(resume.end+timedelta(days=1)).isoformat(),max=timezone.localdate().isoformat())
    elif previous:
        form.fields['start'].widget.attrs['readonly'] = True
    elif not request.user.has_perm('gym.backdate_membership'):
        form.fields['start'].widget.attrs['min'] = start.isoformat()
        form.fields['start'].help_text = 'Use today for a first membership. Earlier dates require owner permission.'
    if not previous and not member.blood_group:
        form.fields['blood_group'] = Member._meta.get_field('blood_group').formfield()
    if request.method=='POST' and form.is_valid() and not error:
        try:
            obj=purchase(request.user,member,form.cleaned_data,previous)
            if obj.category == 'pt' and not obj.valid_until:
                messages.success(request, 'PT saved. Unused days pause when GT ends and resume with GT renewal.')
            else:
                messages.success(request,f'{obj.plan_name} saved. {obj.sessions_remaining} sessions remaining; no expiry.' if obj.category=='spt' else f'{obj.plan_name} saved. Valid {obj.start:%d %b %Y} to {obj.end_label}.')
            return redirect('member',pk=member.pk)
        except (ValueError,IntegrityError) as exc:form.add_error(None,str(exc) if isinstance(exc,ValueError) else 'This record changed. Reload and review before submitting again.')
    coverage = list(member.memberships.filter(category='fitness').order_by('start').values_list('start','end'))
    resume_info = None
    if resume:
        resume_info = dict(today=timezone.localdate(), expiry=resume.end,
            remaining=sum(w.remaining for w in windows_for(member.pk).values() if w.paused))
    return form_page(request,form,'Renew GT' if previous and resume else 'Renew membership' if previous else 'Add membership',resume_info=resume_info,gt_coverage=coverage,submit='Save membership & payment',member=member,blocked=error,renewal_start=start if previous and not resume else None,plan_prices=[{'id':p.pk,'gt':p.category=='fitness','price':str(Decimal(p.price_paise)/100),'coached':p.is_coached,'pt':p.category=='pt','days':p.days if p.category!='spt' else None} for p in available_plans],intro='PT resumes from the GT start date. Payment is recorded today.' if resume and previous else 'Start date is calculated from attendance. Review it before saving.' if previous else 'Record the confirmed first workout date. Payment collection date is today.')


@allowed('add_payment')
def pay(request,pk):
    membership=get_object_or_404(Membership,pk=pk)
    form=PaymentForm(request.POST or None,initial={'amount':Decimal(membership.balance)/100,'request_key':uuid.uuid4()})
    if request.method=='POST' and form.is_valid():
        try:
            payment=receive_payment(request.user,membership,form.cleaned_data)
            messages.success(request,'Payment recorded. Membership dates were not changed.')
            return redirect('receipt',pk=payment.pk)
        except ValueError as exc:form.add_error(None,str(exc))
    return form_page(request,form,'Receive balance payment',submit='Record payment',intro=f'{membership.member.name} · {membership.plan_name} · Remaining ₹{membership.balance/100:,.2f}')


@allowed()
def receipt(request,pk):
    if not (request.user.has_perm('gym.add_payment') or
            request.user.has_perms(['gym.open_reports','gym.view_payment'])):
        raise PermissionDenied
    if request.GET.get('download')=='pdf':
        from .receipt_pdf import receipt_pdf
        from .models import GymProfile
        payment=get_object_or_404(Payment.objects.select_related('membership__member','created_by'),pk=pk)
        response=HttpResponse(receipt_pdf(payment,GymProfile.details()['name']),content_type='application/pdf')
        response['Content-Disposition']=f'attachment; filename="{payment.receipt}.pdf"'
        response['Cache-Control']='private, no-store'
        return response
    payment=get_object_or_404(Payment.objects.select_related('membership__member','created_by'),pk=pk)
    corrections=Audit.objects.filter(action='payment.corrected',object_type='payment',object_id=pk).select_related('actor').order_by('at','pk')
    return page(request,'receipt.html',payment.receipt,payment=payment,corrected=corrections.exists(),corrections=corrections if request.user.is_superuser else [])


@allowed(admin=True)
def payment_correct(request,pk):
    payment=get_object_or_404(Payment.objects.select_related('membership__member'),pk=pk,membership__cancelled_at__isnull=True)
    initial={**edit_snapshot(payment),'amount':Decimal(payment.amount_paise)/100,'due_date':payment.membership.due_date,'original':signing.dumps(edit_snapshot(payment),salt='payment-edit')}
    form=PaymentCorrectionForm(request.POST or None,initial=initial)
    if request.method=='POST' and form.is_valid():
        try:
            correct_payment(request.user,payment,form.cleaned_data)
            messages.success(request,'Payment corrected. Original values and reason are retained in receipt history; collections and balance now use the corrected entry.')
            return redirect('receipt',pk=pk)
        except ValueError as exc:form.add_error(None,str(exc))
    return form_page(request,form,'Correct payment entry',submit='Save correction',intro=f'{payment.receipt} · {payment.membership.member.name}. Fix a recorded entry mistake only. This does not send money or create a refund. Original values are retained in history.')


@allowed('open_reports')
def reports(request):
    choices=[(key,label) for key,label in ReportForm.base_fields['kind'].choices if request.user.has_perm('gym.'+REPORTS[key][0])]
    if not choices:return page(request,'staff_home.html','Receipts · No categories assigned')
    kind=request.GET.get('kind',choices[0][0])
    if kind not in REPORTS:raise Http404
    if not request.user.has_perm('gym.'+REPORTS[kind][0]):raise PermissionDenied
    data=request.GET.copy();data['kind']=kind
    form=ReportForm(data);form.fields['kind'].choices=choices
    headers=REPORTS[kind][2];preview=[];count=0
    if form.is_valid():
        query=report_query(kind,form.cleaned_data,dues_query())
        count=query.count()
        if request.GET.get('download')=='1':
            response=HttpResponse(content_type='text/csv; charset=utf-8')
            response['Content-Disposition']=f'attachment; filename="gym-{kind}-{timezone.localdate()}.csv"'
            response['Cache-Control']='no-store'
            response.write('\ufeff');writer=csv.writer(response);writer.writerow(headers)
            for item in query.iterator():writer.writerow([csv_cell(value) for value in report_row(kind,item)])
            return response
        preview=[(item.pk if kind=='collections' else None, report_row(kind,item)) for item in query[:50]]
    return page(request,'reports.html','Receipts & downloads',form=form,headers=headers,rows=preview,count=count)


@allowed()
def payments(request):
    if not (request.user.has_perm('gym.view_payment') or request.user.has_perm('gym.view_membership')):raise PermissionDenied
    form=forms.Form(request.GET or None)
    form.fields['from_date']=forms.DateField(required=False,widget=forms.DateInput(attrs={'type':'date'}))
    form.fields['to_date']=forms.DateField(required=False,widget=forms.DateInput(attrs={'type':'date'}))
    rows=Payment.objects.select_related('membership__member').order_by('-date','-pk')
    if form.is_bound and form.is_valid():
        if form.cleaned_data['from_date']:rows=rows.filter(date__gte=form.cleaned_data['from_date'])
        if form.cleaned_data['to_date']:rows=rows.filter(date__lte=form.cleaned_data['to_date'])
    today_dues=request.GET.get('dues')=='today'
    dues=dues_query().order_by('due_date')
    if today_dues:dues=dues.filter(due_date=timezone.localdate())
    return page(request,'payments.html','Collections & dues',rows=Paginator(rows,25).get_page(request.GET.get('page')),filter_query=urlencode({k:v for k,v in request.GET.items() if k!='page'}),total=rows.aggregate(total=Sum('amount_paise'))['total'] or 0,dues=dues,form=form,today_dues=today_dues)


@allowed()
def attendance(request):
    if not request.user.has_perm('gym.record_attendance') and (request.method != 'GET' or not request.user.has_perm('gym.view_attendance')):
        raise PermissionDenied
    now=timezone.localtime()
    form=AttendanceForm(request.POST or None,initial={'check_in':now.strftime('%H:%M')})
    if request.method=='POST' and form.is_valid():
        data=form.cleaned_data
        if data['day']>now.date():form.add_error('day','Future attendance cannot be recorded.')
        elif data['day']==now.date() and data['check_in']>now.time():form.add_error('check_in','Check-in cannot be in the future.')
        elif data['day']!=now.date() and (not request.user.is_superuser or not data['note'].strip()):form.add_error('day','Past attendance needs admin access and a reason.')
        else:
            try:
                with transaction.atomic():
                    locked_member=Member.objects.select_for_update().get(pk=data['member'].pk)
                    if locked_member.section!='normal':raise PermissionDenied
                    if data['pt_session'] and not locked_member.memberships.filter(
                            category='fitness',start__lte=data['day'],end__gte=data['day']).exists():
                        raise ValueError('PT requires active GT on the visit date. Renew GT to resume PT.')
                    repeated = Attendance.objects.filter(member=data['member'], day=data['day']).exists()
                    warning=attendance_warnings(data['member'],data['day'])
                    if repeated:
                        warning = ('Repeated entry: one workout visit per day. Owner review needed. ' + warning).strip()
                    obj=Attendance.objects.create(**data,recorded_by=request.user,warnings=warning)
                    if repeated:
                        AttendanceAlert.objects.create(attendance=obj)
                    audit(request.user,'attendance.recorded',obj,{'day':str(obj.day),'manual':True})
                request.session['scan_notice']={'name':data['member'].name,'warning':warning,'member_id':data['member'].pk}
                if repeated:
                    messages.warning(request,'Repeated entry recorded for owner review. This is not approval for a second workout. Owner WhatsApp notification is not connected.')
                else:
                    messages.success(request,'Attendance recorded. Entry allowed.')
                return redirect('attendance')
            except ValueError as exc:form.add_error('pt_session',str(exc))
            except IntegrityError:form.add_error(None,'This member already has a check-in at this date and time. The same entry has not been added twice.')
    today_only=request.GET.get('scope')=='today'
    rows=recent_visits(request.GET.get('page'), now.date() if today_only else None, request.user.has_perm('gym.view_sptvisit'))
    return page(request,'attendance.html','Attendance',form=form,notice=request.session.pop('scan_notice',None),rows=rows,readers=AttendanceReader.objects.order_by('device') if request.user.is_superuser else [],today_only=today_only,filter_query='scope=today' if today_only else '',spt_alerts=spt_punch_alerts() if request.user.is_superuser else [],pending_alerts=AttendanceAlert.objects.filter(reviewed_at__isnull=True).select_related('attendance__member').order_by('-created_at'))


def spt_punch_alerts():
    return SPTDevicePunch.objects.filter(visit__isnull=True,reviewed_at__isnull=True).select_related('mapping__member').order_by('-punched_at')


@allowed(admin=True)
@require_POST
def review_spt_punch(request, pk):
    with transaction.atomic():
        punch = get_object_or_404(SPTDevicePunch.objects.select_for_update(), pk=pk, visit__isnull=True)
        if not punch.reviewed_at:
            punch.reviewed_at = timezone.now()
            punch.save(update_fields=['reviewed_at'])
            audit(request.user,'spt.punch_reviewed',punch)
    return redirect('attendance')


@allowed('record_attendance')
def attendance_alerts(request):
    pending = AttendanceAlert.objects.filter(reviewed_at__isnull=True).select_related('attendance__member').order_by('-created_at')
    alerts = [{'id':item.pk, 'text':f'{item.attendance.member.name} (#{item.attendance.member.member_number}) — repeated entry on {item.attendance.day:%d %b %Y} at {item.attendance.check_in:%H:%M}'} for item in pending[:5]]
    count = pending.count()
    if request.user.is_superuser:
        spt = spt_punch_alerts()
        count += spt.count()
        alerts = [{'id':f'spt-{p.pk}', 'text':f'{p.mapping.member.name} — {p.reason} ({timezone.localtime(p.punched_at):%d %b %H:%M})'} for p in spt[:5]] + alerts
    response = JsonResponse({'count':count, 'alerts':alerts[:5]})
    response['Cache-Control'] = 'no-store'
    return response


@allowed(admin=True)
@require_POST
def review_attendance_alert(request, pk):
    with transaction.atomic():
        item = get_object_or_404(AttendanceAlert.objects.select_for_update(), pk=pk)
        if item.reviewed_at is None:
            item.reviewed_at = timezone.now()
            item.reviewed_by = request.user
            item.save(update_fields=['reviewed_at','reviewed_by'])
            audit(request.user, 'attendance.alert_reviewed', item)
    messages.success(request, 'Alert marked as reviewed. Attendance history is preserved; this does not approve an extra workout.')
    return redirect('attendance')


@allowed('record_attendance')
@require_POST
def checkout(request,pk):
    with transaction.atomic():
        obj=get_object_or_404(Attendance.objects.select_for_update(),pk=pk)
        now=timezone.localtime()
        if obj.day!=now.date():messages.error(request,'Only today’s open visits can be checked out here.')
        elif not obj.check_out:
            obj.check_out=now.time();obj.save(update_fields=['check_out']);audit(request.user,'attendance.checkout',obj)
    return redirect('attendance')


@allowed('open_reminders')
def reminders(request):
    from .operations import absent_members
    today=timezone.localdate()
    upcoming=expiry_rows(Membership.objects.filter(renewal__isnull=True,member__archived=False).select_related('member'),today,today+timedelta(days=5))
    # Delivery is deliberately not represented as queued/sent before a provider is connected.
    return page(request,'reminders.html','Reminder review',rows=upcoming,leads=Lead.objects.filter(member__isnull=True,next_call__lte=today) if request.user.is_superuser or request.user.has_perm('gym.view_lead') else [],absent=absent_members(today))


@allowed('open_connections')
def status(request):
    from .desktop_sync import status as pc_status
    desktop = request.user.is_superuser and getattr(settings,'CLOUD_BACKUP_DESKTOP_ONLY',False)
    from .quick_setup import context
    return page(request,'status.html','Setup & connections', desktop=desktop, pc=pc_status() if desktop else None, **context(request))


@allowed(admin=True)
def staff_password(request, pk):
    from django.contrib.auth.forms import SetPasswordForm
    account=get_object_or_404(get_user_model(),pk=pk,is_superuser=False)
    form=SetPasswordForm(account, data=request.POST if request.method=='POST' else None)
    if request.method=='POST' and form.is_valid():
        form.save()
        audit(request.user,'staff.password_changed',account)
        messages.success(request,'Staff password updated.')
        return redirect('staff')
    return form_page(request,form,'Change staff password',intro=account.username)


from .forms import StaffAccountForm, StaffPhotoMixin
from .models import StaffPortrait


class StaffProfileForm(StaffPhotoMixin, forms.ModelForm):
    photo = forms.ImageField(required=False)

    class Meta:
        model=get_user_model()
        fields=('username','first_name','last_name','email')


@allowed(admin=True)
def staff(request):
    from django.contrib.contenttypes.models import ContentType
    from .staff_permissions import STAFF_SWITCHES
    content_type = ContentType.objects.get_for_model(Member)
    existing = set(Permission.objects.filter(content_type=content_type, codename__in=STAFF_SWITCHES).values_list('codename', flat=True))
    for code in STAFF_SWITCHES.keys() - existing:
        Permission.objects.get_or_create(content_type=content_type, codename=code, defaults={'name': STAFF_SWITCHES[code]})
    choices=list(Permission.objects.filter(content_type__app_label='gym',codename__in=PERMISSIONS))
    by_code = {permission.codename: permission for permission in choices}
    sections = [
        ('Workspace', ('open_new_clients','open_dashboard','view_member','add_member','convert_old_client','edit_member_details','change_member','view_lead','add_lead','change_lead','delete_lead')),
        ('Training and nutrition', ('view_dietplan','open_spt_food','view_measurement','view_sptvisit','add_sptvisit','view_trainer','view_attendance','record_attendance')),
        ('Packages and payments', ('view_plan','add_membership','backdate_membership','assign_pt_trainer','view_payment','view_membership','add_payment')),
        ('Gym operations', ('open_reminders','view_gymholiday','open_lockers','view_feedback','add_feedback','open_reports','open_connections')),
    ]
    groups = [(title, [by_code[code] for code in codes]) for title, codes in sections]
    for permission in choices:
        permission.name = LABELS[permission.codename]
    form=StaffAccountForm(request.POST or None, request.FILES or None)
    if request.method=='POST' and 'save_access' in request.POST:
        with transaction.atomic():
            user=get_object_or_404(get_user_model(),pk=request.POST.get('user_id'),is_superuser=False)
            before={'active':user.is_active,'permissions':sorted(user.user_permissions.values_list('codename',flat=True))}
            if 'username' in request.POST:
                profile=StaffProfileForm(request.POST,request.FILES,instance=user)
                if not profile.is_valid():
                    messages.error(request,'Staff details could not be saved. '+profile.errors.as_text())
                    return redirect('staff')
                profile.save()
                if profile.cleaned_data['photo']:
                    StaffPortrait.objects.update_or_create(user=user, defaults={'photo': profile.cleaned_data['photo']})
            user.is_active='active' in request.POST;user.save(update_fields=['is_active'])
            user.user_permissions.set([p for p in choices if str(p.pk) in request.POST.getlist('permissions')])
            after={'active':user.is_active,'permissions':sorted(user.user_permissions.values_list('codename',flat=True))}
            audit(request.user,'staff.access_changed',user,{'before':before,'after':after})
        return redirect('staff')
    if request.method=='POST' and form.is_valid():
        with transaction.atomic():
            user=form.save()
            StaffPortrait.objects.create(user=user, photo=form.cleaned_data['photo'])
            user.user_permissions.set([p for p in choices if str(p.pk) in request.POST.getlist('permissions')]);audit(request.user,'staff.created',user)
        messages.success(request,'Reception account created. You can adjust access below.');return redirect('staff')
    rows=list(get_user_model().objects.filter(is_superuser=False).select_related('staff_portrait'))
    for user in rows:
        effective=user.get_all_permissions()
        user.permission_ids=[p.pk for p in choices if 'gym.'+p.codename in effective]
    return page(request,'staff.html','Staff access',form=form,rows=rows,permission_groups=groups)


class AccountPasswordChangeView(PasswordChangeView):
    @transaction.atomic
    def form_valid(self, form):
        response = super().form_valid(form)
        audit(self.request.user, 'account.password_changed', self.request.user)
        return response


def directory_revision(history=False):
    events=Audit.objects.all()
    if not history:
        events=events.filter(object_type__in=['member','membership','biometricmapping','sptvisit'])
    return str(events.order_by('-pk').values_list('pk',flat=True).first() or 0)


@allowed()
def directory_changes(request):
    history=request.GET.get('scope')=='history'
    permission='gym.view_sptvisit' if request.GET.get('scope')=='spt' else 'gym.view_member'
    if not request.user.is_superuser and (history or not request.user.has_perm(permission)):
        raise PermissionDenied
    response=JsonResponse({'revision':directory_revision(history)})
    response['Cache-Control']='no-store, private'
    return response


@allowed(admin=True)
def audit_log(request):
    revision=directory_revision(True)
    rows=list(Audit.objects.select_related('actor').order_by('-at','-pk')[:150])
    detail_actions={'membership.cancelled','staff.access_changed','payment.corrected','plan.updated','trainer.shift_adjusted','calendar.updated','measurement.status_changed'}
    members=Member._base_manager.in_bulk([r.object_id for r in rows if r.object_type=='member'])
    for item in rows:
        if item.object_type=='member':
            person=members.get(item.object_id)
            number=item.detail.get('member_number',getattr(person,'member_number',None))
            name=item.detail.get('member_name',getattr(person,'name',''))
            label='Old client' if item.detail.get('old_client',person and person.legacy_status and not person.converted_at) else 'Member'
            item.record_label=f'{label} #{number} {name}' if number else 'Former member'
        item.visible_details=[]
        if item.action in detail_actions:
            for key in ('before','after','reason','day','batch','status','title','is_working','active','permissions'):
                if key in item.detail:
                    value=item.detail[key]
                    # Show only these operational fields, never arbitrary audit payloads.
                    if isinstance(value,dict):
                        value='; '.join(f'{k.replace("_", " ")}: {v}' for k,v in value.items())
                    item.visible_details.append((key.replace('_',' ').capitalize(),value))
    response=page(request,'audit.html','Activity history',rows=rows,revision=revision)
    response['Cache-Control']='private, no-store'
    return response


@allowed()
def photo(request,kind,pk):
    if kind=='trainer':
        if not request.user.is_superuser:
            raise PermissionDenied
        from .models import Trainer
        obj=get_object_or_404(Trainer,pk=pk)
        if not obj.photo:
            raise Http404
    elif kind=='staff':
        if request.user.pk != pk and not request.user.is_superuser:
            raise PermissionDenied
        obj=get_object_or_404(StaffPortrait,user_id=pk)
    elif kind=='progress':
        if not request.user.is_superuser:raise PermissionDenied
        obj=get_object_or_404(Measurement,pk=pk)
    elif kind=='lead':
        if not (request.user.is_superuser or request.user.has_perm('gym.view_lead')):raise PermissionDenied
        obj=get_object_or_404(Lead,pk=pk)
    elif kind=='member':
        obj=get_object_or_404(Member,pk=pk)
        can_view=request.user.has_perm('gym.view_sptvisit' if obj.section=='spt' else 'gym.view_member')
        if not can_view and not (request.user.has_perm('gym.open_new_clients') and timezone.localtime(obj.created_at).date().replace(day=1)==timezone.localdate().replace(day=1)):raise PermissionDenied
    elif kind=='training':
        if not request.user.is_superuser:raise PermissionDenied
        from .models import TrainingPhoto
        obj=get_object_or_404(TrainingPhoto,pk=pk)
    else:raise Http404
    try:
        response=FileResponse(obj.photo.open('rb'),content_type='image/jpeg')
        response['Cache-Control']='private, no-store'
        return response
    except (FileNotFoundError,ValueError):raise Http404 from None





@allowed()
@require_POST
def workspace_search(request):
    from django.db.models.functions import Replace
    from django.urls import reverse
    from django.utils.cache import add_never_cache_headers
    from .models import Trainer

    query = ' '.join(request.POST.get('q', '')[:80].split())
    results = []

    def add(name, detail, url):
        results.append({'name': name, 'detail': detail, 'url': url})

    def matches(rows, member=False, include_phone=True):
        condition = Q(name__icontains=query)
        number = query.lstrip('#')
        if number.isdecimal() and len(number) <= 9:
            if member:
                condition |= Q(member_number=int(number)) | Q(previous_number=int(number))
            else:
                condition |= Q(pk=int(number))
        digits = query.translate(str.maketrans('', '', '+- ()'))
        if include_phone and digits.isdecimal():
            if len(digits) == 12 and digits.startswith('91'):
                digits = digits[2:]
            phone = F('phone')
            for char in ' -()':
                phone = Replace(phone, Value(char), Value(''))
            rows = rows.alias(search_phone=phone)
            condition |= Q(search_phone__contains=digits)
        return rows.filter(condition).order_by('name', 'pk')[:6]

    user = request.user
    if query:
        for permission, section, route in [('view_member', 'normal', 'member'), ('view_sptvisit', 'spt', 'spt_member')]:
            if not user.has_perm('gym.' + permission):
                continue
            rows = Member.objects.filter(section=section).only(
                'name', 'phone', 'member_number', 'previous_number', 'legacy_status', 'converted_at', 'archived')
            for person in matches(rows, member=True):
                label = 'SPT' if section == 'spt' else 'Member'
                if person.legacy_status and not person.converted_at:
                    label = 'Old client'
                if person.archived:
                    label += ' (archived)'
                detail = f'{label} #{person.member_number}'
                if person.phone:
                    detail += ' · ' + person.phone
                add(person.name, detail, reverse(route, args=[person.pk]))
        if user.has_perm('gym.view_lead'):
            for lead in matches(Lead.objects.only('name', 'phone')):
                add(lead.name, f'Lead #{lead.pk} · {lead.phone}', reverse('leads') + f'#lead-{lead.pk}')
        if user.has_perm('gym.view_trainer'):
            for trainer in matches(Trainer.objects.filter(active=True), include_phone=user.is_superuser):
                url = reverse('trainers') + f'#trainer-{trainer.pk}'
                if user.is_superuser:
                    url = reverse('staff_overview', args=['trainer', trainer.pk])
                add(trainer.name, 'Trainer' + (' · ' + trainer.phone if user.is_superuser else ''), url)
        if user.has_perm('gym.view_plan'):
            for plan in Plan.objects.filter(name__icontains=query).order_by('name')[:5]:
                add(plan.name, 'Plan', reverse('plans') + f'#plan-{plan.pk}')
        receipt = query.upper().removeprefix('F2F-')
        if receipt.isdecimal() and 5 <= len(receipt) <= 12 and (
                user.has_perm('gym.add_payment') or user.has_perms(['gym.open_reports', 'gym.view_payment'])):
            payment = Payment.objects.filter(pk=int(receipt)).first()
            if payment:
                add(payment.receipt, 'Receipt', reverse('receipt', args=[payment.pk]))
    response = JsonResponse({'results': results})
    add_never_cache_headers(response)
    return response
