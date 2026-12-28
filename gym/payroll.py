"""Local clock times are IST. Money stays in paise until display."""
from calendar import monthrange
from datetime import timedelta

from django.utils import timezone

from .models import GymHoliday, StaffSalary, StaffShift, TrainerVisit

# Start, last permitted arrival, earliest full-credit departure.
SLOTS = {'morning': (420, 425, 660), 'evening': (1080, 1090, 1290)}


def minute(value):
    local = timezone.localtime(value)
    return local.hour * 60 + local.minute


def slot_at(value):
    return 'morning' if minute(value) < 15 * 60 else 'evening'


def lost_minutes(shift):
    start, grace, end = SLOTS[shift.slot]
    arrival, departure = minute(shift.started), minute(shift.ended)
    late = min(240, arrival - start) if arrival > grace else 0
    early = min(240 - late, max(0, end - departure))
    if arrival >= end or departure <= start:
        return late, 240 - late
    return late, early


def rate_for(person, month):
    return StaffSalary.objects.filter(**person, month__lte=month).order_by('-month').first()


def overview(person, month, now):
    days = monthrange(month.year, month.month)[1]
    first = max(month, person['trainer'].start if 'trainer' in person else
                timezone.localdate(person['user'].date_joined))
    last = min(now.date(), month.replace(day=days))
    period = dict(day__range=(first, last))
    shifts = {(s.day, s.slot): s for s in StaffShift.objects.filter(**person, **period)}
    visits = {}
    if 'trainer' in person:
        visits = {(v.day, v.batch): v.status for v in TrainerVisit.objects.filter(**person, **period)}
    calendar = dict(GymHoliday.objects.filter(**period).values_list('day','is_working'))
    rate = rate_for(person, month)
    salary = rate.monthly_paise if rate else None
    trainer = person.get('trainer')
    daily_minutes = 240 if trainer and trainer.shift != 'both' else 480
    rows = []
    late = early = absent = pending = attended = 0
    day = first
    while day <= last:
        working = calendar.get(day, day.weekday() != 6)
        sessions = []
        present = False
        for slot, (_, _, end) in SLOTS.items():
            shift = shifts.get((day, slot))
            status = visits.get((day, slot))
            a = b = missing = hold = 0
            if trainer and not trainer.scheduled(slot):
                label = 'Extra visit' if shift or status == 'present' else 'Off'
            elif (day, 'legacy') in shifts and not shift:
                label, hold = 'Legacy · review', 240
            elif status == 'paid_leave' or not working:
                label = 'Paid leave' if status == 'paid_leave' else 'Paid day off'
            elif status == 'absent':
                label, missing = 'Absent', 240
            elif shift and shift.ended:
                a, b = lost_minutes(shift)
                label = 'Completed'
                present = True
            elif shift:
                present = True
                label, hold = ('On shift' if day == now.date() and minute(now) <= end else 'Missed checkout'), 240
            elif status == 'present':
                present, label = True, 'Present · manual'
            elif day == now.date() and minute(now) <= end:
                label, hold = 'Upcoming' if minute(now) < SLOTS[slot][0] else 'Awaiting scan', 240
            else:
                label, missing = 'No attendance', 240
            late += a
            early += b
            absent += missing
            pending += hold
            sessions.append(dict(slot=slot, shift=shift, label=label, late=a, early=b,
                                 short=a+b+missing, pending=hold))
        attended += int(present)
        rows.append(dict(day=day, sessions=sessions, short=sum(s['short'] for s in sessions)))
        day += timedelta(days=1)
    def amount(minutes):
        return ((salary or 0) * minutes + days * daily_minutes // 2) // (days * daily_minutes)
    gross = amount(len(rows)*daily_minutes)
    deduction = amount(late+early+absent)
    payable = amount(len(rows)*daily_minutes-late-early-absent-pending)
    return dict(rows=rows[::-1], salary=salary, days=days, elapsed=len(rows), attended=attended,
                late=late, early=early, absent=absent//240, pending=pending//240,
                gross=gross, deduction=deduction, current=payable, late_cost=amount(late),
                held=max(0, gross-payable-deduction), month=month.strftime('%Y-%m'), period=month, last=last)
