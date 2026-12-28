"""Fat2Fit session, trainer and holiday rules."""

import calendar

from datetime import timedelta

from django.core.exceptions import PermissionDenied

from django.db import transaction

from django.utils import timezone

from .models import Member,Membership,SPTVisit,TrainerVisit,GymHoliday,Announcement

from .services import audit

@transaction.atomic

def record_spt(actor,membership,day,batch):

    if not (actor.is_superuser or (actor.has_perm('gym.view_sptvisit') and actor.has_perm('gym.add_sptvisit'))):raise PermissionDenied

    Member.objects.select_for_update().get(pk=membership.member_id)

    membership=Membership.objects.select_for_update().filter(pk=membership.pk).first()
    if not membership:raise ValueError('This subscription is no longer available.')

    if membership.category!='spt' or membership.member.section!='spt' or membership.member.archived:raise ValueError('Choose an active member’s SPT package.')

    if not membership.start<=day<=timezone.localdate():raise ValueError('Choose a date between the start date and today.')

    if day!=timezone.localdate() and not actor.is_superuser:raise ValueError('Only the owner may record a past session.')

    if batch not in ('morning','evening'):raise ValueError('Choose morning or evening.')

    if SPTVisit.objects.filter(member=membership.member,day=day).exists():raise ValueError('This member already used one SPT session on this date.')

    if not membership.sessions_remaining:raise ValueError('No SPT sessions remain.')

    visit=SPTVisit.objects.create(membership=membership,member=membership.member,day=day,batch=batch,recorded_by=actor)

    audit(actor,'spt.session_recorded',visit,{'member':membership.member_id,'remaining':membership.sessions_remaining})

    return visit

@transaction.atomic

def save_holiday(actor,day,title,is_working=False):

    if not (actor.is_superuser or actor.has_perm('gym.view_member')):raise PermissionDenied

    title=title.strip()

    if not title:raise ValueError('Enter a reason for this calendar change.')

    holiday,created=GymHoliday.objects.get_or_create(day=day,defaults={'title':title,'is_working':is_working,'created_by':actor})

    if not created and holiday.title==title and holiday.is_working==is_working:return holiday

    if (not created or is_working) and not actor.is_superuser:raise PermissionDenied

    before={'title':holiday.title,'is_working':holiday.is_working} if not created else None

    holiday.title=title

    holiday.is_working=is_working

    holiday.save()

    audit(actor,'holiday.created' if created else 'calendar.updated',holiday,{'day':str(day),'before':before,'title':title,'is_working':is_working,'announcement':holiday.announcement_id})

    return holiday

@transaction.atomic

def record_trainer(actor,trainer,day,batch):

    if not actor.is_superuser:raise PermissionDenied

    trainer=type(trainer).objects.select_for_update().get(pk=trainer.pk)

    if not trainer.active or not trainer.start<=day<=timezone.localdate():raise ValueError('Choose an active trainer and a date between their start date and today.')

    if day!=timezone.localdate() and not actor.is_superuser:raise ValueError('Only the owner may record a past day.')

    if batch not in ('morning','evening'):raise ValueError('Choose morning or evening.')

    if batch=='evening' and sunday_evening_closed(day):raise ValueError('Sunday evening is closed. Record morning attendance, or ask the owner to confirm a special working day in the gym calendar.')
    visit,created=TrainerVisit.objects.get_or_create(trainer=trainer,day=day,batch=batch,defaults={'recorded_by':actor})

    if created:audit(actor,'trainer.attendance',visit,{'trainer':trainer.pk,'day':str(day),'batch':batch})

    return visit,created

def sunday_evening_closed(day):
    return day.weekday()==6 and not GymHoliday.objects.filter(day=day,is_working=True).exists()


def trainer_day_snapshot(trainer,day):
    return list(TrainerVisit.objects.filter(trainer=trainer,day=day).order_by('batch').values('pk','batch','status','reason','recorded_by_id'))


@transaction.atomic

def adjust_trainer_day(actor,trainer,day,morning,evening,reason,expected):

    if not actor.is_superuser:raise PermissionDenied

    trainer=type(trainer).objects.select_for_update().get(pk=trainer.pk)

    if not trainer.start<=day<=timezone.localdate():raise ValueError('Choose a date between the trainer’s start date and today.')

    if trainer_day_snapshot(trainer,day)!=expected:raise ValueError('Attendance changed since this form was opened. Reload the page and review the latest entries.')
    reason=reason.strip()

    if not reason:raise ValueError('Enter a reason for the correction or paid leave.')

    if len(reason)>500:raise ValueError('Keep the reason within 500 characters.')

    if any(s not in ('keep','auto','present','absent','paid_leave') for s in (morning,evening)):raise ValueError('Choose a valid attendance status.')

    if evening=='present' and sunday_evening_closed(day):raise ValueError('Sunday evening is closed. Confirm a special working day in the gym calendar before marking evening present.')

    for batch,status in [('morning',morning),('evening',evening)]:

        if status=='keep':continue
        visit=TrainerVisit.objects.filter(trainer=trainer,day=day,batch=batch).first()

        before={'status':visit.status,'reason':visit.reason,'recorded_by':visit.recorded_by_id} if visit else None

        if status=='auto':

            if not visit:continue

            visit.delete()

        else:

            if visit and visit.status==status and visit.reason==reason:continue

            TrainerVisit.objects.update_or_create(trainer=trainer,day=day,batch=batch,defaults={'status':status,'reason':reason,'recorded_by':actor})

        audit(actor,'trainer.shift_adjusted',trainer,{'trainer':trainer.pk,'day':str(day),'batch':batch,'before':before,'status':status,'reason':reason})

def trainer_month(trainer,on):
    from .payroll import SLOTS, minute

    first=on.replace(day=1)

    now=timezone.localtime()

    today=now.date()

    overrides={h.day:h for h in GymHoliday.objects.filter(day__year=on.year,day__month=on.month)}

    visits={(v.day,v.batch):v for v in trainer.visits.filter(day__year=on.year,day__month=on.month)}

    days=[]

    counts={'present_shifts':0,'absent_shifts':0,'paid_leave_shifts':0,'extra_shifts':0,'sunday_morning_visits':0,'working_days':0}

    for n in range(calendar.monthrange(on.year,on.month)[1]):

        day=first+timedelta(days=n)

        override=overrides.get(day)

        working=override.is_working if override else day.weekday()!=6

        eligible=day>=trainer.start

        label=('Working day' if working else 'Holiday') if override else ('Sunday morning open; trainers optional' if not working else 'Working day')

        shifts=[]

        if eligible and working:counts['working_days']+=1

        for batch, (_, _, end) in SLOTS.items():

            visit=visits.get((day,batch))

            ended=day<today or (day==today and minute(now)>end)

            assigned = trainer.scheduled(batch)
            status=(visit.status if visit else 'not_started' if not eligible else 'off' if not working or not assigned else 'absent' if ended else 'pending')

            labels={'present':'Present','absent':'Absent','paid_leave':'Paid leave','not_started':'Not joined','off':'Off','pending':'Pending'}

            if not override and day.weekday()==6 and status=='off':labels['off']='Optional' if batch=='morning' else 'Closed'
            shifts.append({'batch':batch,'label':labels[status],'status':status,'reason':visit.reason if visit else ''})

            if eligible and day<=today:

                if working and assigned and status in ('present','absent','paid_leave'):counts[status+'_shifts']+=1

                elif (not working or not assigned) and status=='present':counts['extra_shifts']+=1
                if not override and day.weekday()==6 and batch=='morning' and status=='present':counts['sunday_morning_visits']+=1

        days.append({'day':day,'working':working,'label':label,'reason':override.title if override else '', 'shifts':shifts,'editable':eligible and day<=today})

    counts['other_extra_shifts']=counts['extra_shifts']-counts['sunday_morning_visits']
    return {'trainer':trainer,'days':days,**counts}

def absent_members(today):

    from .models import Attendance,active_member_ids

    # Holidays do not advance the five open-day absence window.

    holiday_dates=set(GymHoliday.objects.filter(day__lte=today,is_working=False).values_list('day',flat=True))

    cutoff=today

    open_days=0

    while open_days<5:

        if cutoff not in holiday_dates:open_days+=1

        if open_days<5:cutoff-=timedelta(days=1)

    recent=Attendance.objects.filter(day__range=(cutoff,today)).values('member_id')

    recent_spt=SPTVisit.objects.filter(day__range=(cutoff,today)).values('member_id')

    eligible=Membership.objects.exclude(category='locker').filter(start__lt=cutoff).values('member_id')

    return Member.objects.filter(archived=False,pk__in=active_member_ids(today)).filter(pk__in=eligible).exclude(pk__in=recent).exclude(pk__in=recent_spt)

