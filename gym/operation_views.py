import calendar

from datetime import datetime, date, timedelta

from django import forms
from django.core import signing

from django.core.exceptions import PermissionDenied

from django.core.paginator import Paginator

from django.db import transaction,IntegrityError

from django.db.models import Count, F

from django.shortcuts import get_object_or_404,redirect

from django.contrib import messages

from django.utils import timezone

from .views import allowed,page,form_page

from .forms import PhotoForm, DATE, StaffPhotoMixin

from .models import Member,Trainer,TrainerVisit,GymHoliday,Membership,TrainingPhoto,SPTVisit,active_member_ids

from .operations import record_spt,save_holiday,trainer_month,record_trainer,adjust_trainer_day,trainer_day_snapshot

from .services import audit

class SessionForm(forms.Form):

    membership=forms.ModelChoiceField(queryset=Membership.objects.none(),label='Member / SPT package')

    day=forms.DateField(initial=timezone.localdate,widget=forms.DateInput(attrs=DATE))

    batch=forms.ChoiceField(choices=[('morning','Morning'),('evening','Evening')])

    def __init__(self,*args,**kwargs):

        super().__init__(*args,**kwargs)

        self.fields['membership'].queryset=Membership.objects.filter(category='spt',member__section='spt',member__archived=False,start__lte=timezone.localdate()).annotate(used_sessions=Count('spt_visits')).filter(session_limit__gt=F('used_sessions')).select_related('member').order_by('member__name')

        self.fields['membership'].label_from_instance=lambda m:f'#{m.member.member_number} {m.member.name} · {m.plan_name} · {m.sessions_remaining} remaining'

@allowed()

def spt(request):
    from .views import directory_revision
    revision=directory_revision()

    if not request.user.has_perm('gym.view_sptvisit'):raise PermissionDenied

    if request.method=='POST' and not request.user.has_perm('gym.add_sptvisit'):raise PermissionDenied

    form=SessionForm(request.POST or None)

    if request.method=='POST' and form.is_valid():

        try:

            record_spt(request.user,**form.cleaned_data)

            messages.success(request,'One SPT session recorded. Remaining sessions updated.')

            return redirect('spt')

        except (ValueError,IntegrityError) as exc:form.add_error(None,str(exc) if isinstance(exc,ValueError) else 'This session was already recorded.')

    rows=Membership.objects.filter(category='spt',member__section='spt').select_related('member').order_by('-start','-pk')

    selected_status=request.GET.get('status','')

    members=Member.objects.filter(Member.registered,section='spt',archived=selected_status=='archived').order_by('-member_number')

    if selected_status=='active':members=members.filter(pk__in=active_member_ids(timezone.localdate()))

    elif selected_status=='inactive':members=members.exclude(pk__in=active_member_ids(timezone.localdate()))

    query=request.GET.get('q','').strip()

    if query:

        from django.db.models import Q

        condition=Q(name__icontains=query)|Q(phone__icontains=query)

        if query.isdigit():condition|=Q(member_number=int(query))

        members=members.filter(condition)

    photo_filter=request.GET.get('photo','')
    if photo_filter=='missing':members=members.filter(photo='')
    elif photo_filter=='present':members=members.exclude(photo='')
    else:photo_filter=''

    rows=rows.filter(member__in=members)

    has_spt_packages=Membership.objects.filter(category='spt',member__section='spt',member__archived=False).exists()

    response=page(request,'spt.html','Super Personal Training',revision=revision,form=form,rows=rows,members=members,query=query,photo_filter=photo_filter,selected_status=selected_status,has_spt_packages=has_spt_packages,active_count=members.filter(pk__in=active_member_ids(timezone.localdate())).count(),visits=SPTVisit.objects.filter(member__section='spt',day=timezone.localdate()).values('member_id').distinct().count())

    response['Cache-Control']='private, no-store'
    return response

class TrainerForm(StaffPhotoMixin, forms.ModelForm):
    phone = forms.RegexField(r'^(?:\+?91[ -]?)?[6-9][0-9]{9}$', label='Phone number',
                             widget=forms.TextInput(attrs={'type':'tel'}),
                             error_messages={'invalid':'Enter a 10-digit mobile number, optionally with +91.'})
    shift = forms.ChoiceField(choices=[('', 'Choose a shift'), *Trainer.SHIFTS], initial='')
    photo = forms.ImageField(label='Trainer photo')


    class Meta:

        model = Trainer
        fields = ['name','phone','shift','start','photo']
        labels = {'name':'Full name', 'start':'Start date'}
        widgets = {'start':forms.DateInput(attrs=DATE)}

    def clean_start(self):

        day=self.cleaned_data['start']

        if day>timezone.localdate():raise forms.ValidationError('Start date cannot be in the future.')

        return day

class TrainerVisitForm(forms.Form):

    trainer=forms.ModelChoiceField(queryset=Trainer.objects.filter(active=True))

    day=forms.DateField(initial=timezone.localdate,widget=forms.DateInput(attrs=DATE))

    batch=forms.ChoiceField(choices=[('morning','Morning'),('evening','Evening')])

    def clean(self):

        data=super().clean();day=data.get('day');trainer=data.get('trainer')

        if day and trainer and not trainer.start<=day<=timezone.localdate():raise forms.ValidationError('Attendance must be between the trainer’s start date and today.')

        return data

def selected_month(request):

    try:

        month=datetime.strptime(request.GET.get('month',timezone.localdate().strftime('%Y-%m')),'%Y-%m').date()

        if not 1900<=month.year<=2100:raise ValueError

        return month

    except ValueError:return timezone.localdate().replace(day=1)

@allowed('view_trainer')
def trainers(request):
    if not request.user.is_superuser:
        if request.method != 'GET':
            raise PermissionDenied
        return page(request, 'trainers_directory.html', 'Trainers', trainers=Trainer.objects.filter(active=True).order_by('name'))

    form=TrainerVisitForm(request.POST or None)

    if request.method=='POST' and form.is_valid():

        try:

            visit,created=record_trainer(request.user,**form.cleaned_data)

            messages.success(request,'Trainer shift recorded.' if created else 'This shift already has a record. The owner can review or correct it in the trainer calendar.')

            return redirect('trainers')

        except ValueError as exc:form.add_error(None,str(exc))

    month=selected_month(request)

    today_scope=request.GET.get('scope')=='today'
    batch=request.GET.get('batch','')
    if batch not in ('morning','evening'):batch=''
    visits=TrainerVisit.objects.select_related('trainer').order_by('-day','-pk')
    if today_scope:
        visits=visits.filter(day=timezone.localdate(),status='present')
        if batch:visits=visits.filter(batch=batch)
    else:visits=visits[:60]
    return page(request,'trainers.html','Trainers',form=form,month=month,rows=[trainer_month(t,month) for t in Trainer.objects.filter(active=True).select_related('staffreaderlink')],visits=visits,today_scope=today_scope,selected_batch=batch)

@allowed(admin=True)

def trainer_calendar(request,pk):

    trainer=get_object_or_404(Trainer,pk=pk)

    month=selected_month(request)

    report=trainer_month(trainer,month)

    by_day={row['day']:row for row in report['days']}

    weeks=[[by_day.get(day) for day in week] for week in calendar.Calendar().monthdatescalendar(month.year,month.month)]

    from .models import Audit

    history=Audit.objects.filter(action='trainer.shift_adjusted',object_id=trainer.pk,object_type='trainer').select_related('actor').order_by('-at','-pk')[:30]

    return page(request,'trainer_calendar.html',trainer.name+' · Attendance',trainer=trainer,month=month,report=report,weeks=weeks,history=history)

class TrainerCorrectionForm(forms.Form):

    choices=[('keep','Keep current status'),('auto','Reset to calendar rules (remove entry)'),*TrainerVisit.STATUS]
    snapshot=forms.CharField(widget=forms.HiddenInput)

    morning=forms.ChoiceField(choices=choices)

    evening=forms.ChoiceField(choices=choices)

    reason=forms.CharField(max_length=500,widget=forms.Textarea(attrs={'rows':3}),label='Reason for correction / paid leave')

@allowed(admin=True)

def trainer_day(request,pk,day):

    from django.http import HttpResponseBadRequest

    trainer=get_object_or_404(Trainer,pk=pk)

    try:day=date.fromisoformat(day)

    except ValueError:return HttpResponseBadRequest('Choose a valid date.')

    if not trainer.start<=day<=timezone.localdate():return HttpResponseBadRequest('Choose a date between the trainer’s start date and today.')

    records={v.batch:v for v in trainer.visits.filter(day=day)}

    initial={'morning':'keep','evening':'keep','snapshot':signing.dumps({'trainer':pk,'day':str(day),'entries':trainer_day_snapshot(trainer,day)},salt='trainer-day')}
    form=TrainerCorrectionForm(request.POST or None,initial=initial)
    if request.method=='POST' and form.is_valid():
        data=dict(form.cleaned_data)
        try:
            snapshot=signing.loads(data.pop('snapshot'),salt='trainer-day',max_age=28800)
            if snapshot['trainer']!=pk or snapshot['day']!=str(day):raise signing.BadSignature
            adjust_trainer_day(request.user,trainer,day,expected=snapshot['entries'],**data)
        except signing.BadSignature:form.add_error(None,'This form has expired or is invalid. Reload and try again.')
        except ValueError as exc:form.add_error(None,str(exc))
        else:
            messages.success(request,'Trainer attendance updated. The reason and previous values are saved in activity history.')
            return redirect(f'/trainers/{trainer.pk}/?month={day:%Y-%m}')
    report=trainer_month(trainer,day)
    current=next(row for row in report['days'] if row['day']==day)
    current_text=' / '.join(f"{shift['batch'].title()}: {shift['label']}" for shift in current['shifts'])
    return form_page(request,form,f'{trainer.name} - {day:%d %b %Y}',submit='Save owner correction',intro=current_text+'. Keep current status leaves that shift untouched. Present means attended; paid leave means an approved absence without a salary cut. Reset removes a manual entry and uses calendar rules. Only assigned shifts count towards salary.')

@allowed(admin=True)

def trainer_new(request):

    form=TrainerForm(request.POST if request.method=='POST' else None, request.FILES or None, initial={'shift':''})

    if request.method=='POST' and form.is_valid():

        with transaction.atomic():

            obj=form.save();audit(request.user,'trainer.created',obj)

        messages.success(request, 'Trainer saved. Link the fingerprint now or finish later.')
        return redirect('trainer_fingerprint', obj.pk)

    return form_page(request,form,'Add trainer',submit='Next → Fingerprint',intro='Step 1 of 2 · Trainer details')


@allowed(admin=True)
def trainer_fingerprint(request, pk):
    from .staff_reader import StaffLinkForm, change_link
    from .models import StaffReaderLink
    trainer = get_object_or_404(Trainer, pk=pk, active=True)
    if StaffReaderLink.objects.filter(trainer=trainer).exists():
        messages.info(request, 'This trainer already has a fingerprint link.')
        return redirect('trainers')
    form = StaffLinkForm(request.POST if request.method == 'POST' else None,
                         initial={'trainer':trainer.pk})
    for field in ('trainer','user'):
        form.fields[field].disabled = True
        form.fields[field].widget = forms.HiddenInput()
    readers = form.fields['reader'].queryset
    if readers.count() == 1:
        form.initial['reader'] = readers.first().pk
    if request.method == 'POST' and request.POST.get('action') == 'link_staff' and change_link(request, form):
        messages.success(request, f'Fingerprint linked for {trainer.name}.')
        return redirect('trainers')
    return page(request, 'trainer_fingerprint.html', 'Link fingerprint', trainer=trainer,
                form=form, paired=readers.exists())


class HolidayForm(forms.Form):

    day=forms.DateField(widget=forms.DateInput(attrs=DATE),label='Date')

    kind=forms.ChoiceField(choices=[('holiday','Holiday / gym closed'),('working','Full working day / both trainer shifts required')],label='Day type',initial='holiday')

    title=forms.CharField(max_length=150,label='Reason / festival')

@allowed('view_gymholiday')
def holidays(request):

    initial={}

    try:

        chosen=date.fromisoformat(request.GET.get('day',''))

        item=GymHoliday.objects.filter(day=chosen).first()

        initial={'day':chosen,'kind':'working' if item and item.is_working else 'holiday','title':item.title if item else ''}

    except ValueError:pass

    form=HolidayForm(request.POST or None,initial=initial)

    if request.method=='POST':

        if not request.user.is_superuser:raise PermissionDenied

        if form.is_valid():

            data=form.cleaned_data

            save_holiday(request.user,data['day'],data['title'],is_working=data['kind']=='working')

            messages.success(request,'Calendar updated. Attendance records are preserved. Share any notice through your gym channel.')

            return redirect(f'/holidays/?month={data["day"]:%Y-%m}')

    month=selected_month(request)

    entries={h.day:h for h in GymHoliday.objects.filter(day__year=month.year,day__month=month.month)}

    weeks=[]

    for week in calendar.Calendar().monthdatescalendar(month.year,month.month):

        cells=[]

        for day in week:

            item=entries.get(day)

            working=item.is_working if item else day.weekday()!=6

            cells.append({'day':day,'inside':day.month==month.month,'working':working,'title':item.title if item else '', 'label':'Working day' if working else 'Holiday' if item else 'Morning open; trainer attendance optional. Evening closed.'})

        weeks.append(cells)

    return page(request,'holidays.html','Gym calendar',form=form,rows=GymHoliday.objects.order_by('-day'),weeks=weeks,month=month)

@allowed('open_lockers')

def lockers(request):

    return page(request,'lockers.html','Member lockers',rows=Membership.objects.filter(category='locker').select_related('member').order_by('-end'))

class TrainingPhotoForm(PhotoForm):

    class Meta:

        model=TrainingPhoto;fields=['stage','photo','promotional_consent'];widgets={'photo':forms.FileInput(attrs={'accept':'image/jpeg,image/png,image/webp','capture':'user'})}

        labels={'promotional_consent':'Use this photo for publicity in About (member permission confirmed)'}

def training_photo_months(membership, today):
    start = membership.start
    cutoff = today
    if membership.category == 'spt':
        visits = membership.spt_visits.order_by('day')
        if membership.session_limit and visits.count() >= membership.session_limit:
            cutoff = min(today, visits[membership.session_limit-1].day)
    elif membership.category == 'pt':
        from .pt_validity import windows_for
        window = windows_for(membership.member_id, today)[membership.pk]
        # Historical imports without GT dates retain their original photo slots.
        cutoff = min(today, window.covered_until or membership.end)
    elif membership.end:
        cutoff = min(today, membership.end)
    elapsed = (cutoff.year-start.year)*12 + cutoff.month-start.month
    slots = {}
    for month in range(elapsed+1):
        year, index = divmod(start.year*12 + start.month-1 + month, 12)
        due = date(year,index+1,min(start.day,calendar.monthrange(year,index+1)[1]))
        if membership.category == 'pt' and window.periods:
            offset = (due - start).days
            for first,last in window.periods:
                span = (last-first).days + 1
                if offset < span:
                    due = first + timedelta(days=offset)
                    break
                offset -= span
            else:
                continue
        if due <= cutoff:
            slots[month] = due
    return slots


@allowed(admin=True)
def training_photo(request,pk):
    membership=get_object_or_404(Membership,pk=pk,member__archived=False)
    if not (membership.includes_pt or membership.category in ('pt','spt')):
        from django.http import Http404
        raise Http404
    is_spt = membership.category == 'spt'
    form = TrainingPhotoForm(request.POST if request.method=='POST' else None,request.FILES or None)
    taken = set(membership.training_photos.values_list('progress_month',flat=True))
    if not is_spt and membership.training_photos.filter(stage='before',progress_month__isnull=True).exists():
        taken.add(0)
    slots = training_photo_months(membership,timezone.localdate())
    choices = [(str(i), ('Joining photo' if i==0 else f'Month {i}') + day.strftime(' · %d %b %Y'))
               for i,day in slots.items() if i not in taken]
    if not is_spt and slots:
        choices.append(('after','After training'))
    del form.fields['stage']
    form.fields['period'] = forms.ChoiceField(label='Photo for', choices=choices)
    form.order_fields(['period','photo','promotional_consent'])
    if request.method=='POST' and form.is_valid():
        with transaction.atomic():
            locked=get_object_or_404(Membership.objects.select_for_update(),pk=pk,member__archived=False)
            obj=form.save(commit=False)
            obj.membership=locked
            obj.created_by=request.user
            obj.show_in_about = obj.promotional_consent
            period = form.cleaned_data['period']
            if period == 'after':
                obj.stage='after'
            else:
                obj.progress_month=int(period)
                obj.stage='before' if obj.progress_month==0 else 'monthly'
                if locked.training_photos.filter(progress_month=obj.progress_month).exists():
                    form.add_error('period','A photo has already been saved for this period.')
            if not form.errors:
                obj.save()
                audit(request.user,'training.photo_added',obj,{'show_in_about':obj.show_in_about})
                return redirect('spt_member' if locked.member.section=='spt' else 'member',pk=locked.member_id)
    return form_page(request,form,'SPT progress photo' if is_spt else 'PT progress photo',
                     submit='Save photo',blocked='No progress photos are due.' if not choices else '',
                     intro=f'{membership.member.name} · {membership.plan_name} · Started {membership.start:%d %b %Y}.')


class SPTConvertForm(forms.Form):

    member=forms.ModelChoiceField(queryset=Member.objects.filter(Member.registered,section='normal',archived=False).order_by('name'),label='Existing gym member')

    def __init__(self,*args,**kwargs):

        super().__init__(*args,**kwargs)

        self.fields['member'].label_from_instance=lambda m:f'#{m.member_number} · {m.name} · {m.phone}'

@allowed('add_member')

def spt_convert(request):
    if not request.user.has_perm('gym.view_sptvisit'):raise PermissionDenied

    form=SPTConvertForm(request.POST or None)

    if request.method=='POST' and form.is_valid():

        with transaction.atomic():

            member=get_object_or_404(Member.objects.select_for_update().filter(Member.registered),pk=form.cleaned_data['member'].pk,archived=False)

            if member.section!='spt':

                member.section='spt';member.save(update_fields=['section'])
                member.biometric_mappings.update(spt_enabled_from=timezone.now())

                audit(request.user,'member.converted_to_spt',member,{'previous_section':'normal','history_preserved':True})

        messages.success(request,'Member moved to SPT. Existing details and payment history are preserved. Add an SPT session pack on this profile.')

        return redirect('spt_member',pk=member.pk)

    from .views import member_directory
    if request.method=='POST':
        messages.error(request,'Choose a current gym member. The list may have changed.')
    return member_directory(request,convert=True)
