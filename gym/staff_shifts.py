from datetime import datetime, timedelta
from decimal import Decimal

from django import forms
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect
from django.utils import timezone
from django.views.decorators.http import require_POST

from .domain import to_paise
from .models import DeskContact, StaffSalary, StaffShift, Trainer
from .payroll import overview, rate_for, slot_at
from .services import audit
from .views import allowed, page


class EmployeeForm(forms.Form):
    name = forms.CharField(max_length=120)
    phone = forms.CharField(max_length=20, required=False)
    salary = forms.DecimalField(min_value=1, max_value=10000000, decimal_places=2,
                                label='Monthly salary (INR)', required=False)


class CorrectionForm(forms.Form):
    started = forms.DateTimeField(widget=forms.DateTimeInput(format='%Y-%m-%dT%H:%M', attrs={'type':'datetime-local'}))
    ended = forms.DateTimeField(widget=forms.DateTimeInput(format='%Y-%m-%dT%H:%M', attrs={'type':'datetime-local'}))
    reason = forms.CharField(max_length=300)


def period(request):
    month = request.GET.get('month')
    if month:
        try:
            return datetime.strptime(month, '%Y-%m').date()
        except ValueError:
            pass
    return timezone.localdate().replace(day=1)


def details(obj):
    if isinstance(obj, Trainer):
        return dict(kind='trainer', role='Trainer', shift_label=obj.get_shift_display(), has_photo=bool(obj.photo), pk=obj.pk, name=obj.name, phone=obj.phone, active=obj.active)
    return dict(kind='user', role='Receptionist', pk=obj.pk, name=obj.first_name or obj.username,
                phone=getattr(getattr(obj, 'deskcontact', None), 'phone', ''), active=obj.is_active)


@allowed()
def shifts(request):
    now = timezone.localtime()
    if not request.user.is_superuser:
        rows = StaffShift.objects.filter(user=request.user).order_by('-started')
        slot = slot_at(now)
        return page(request, 'staff_shifts.html', 'My shifts', rows=rows[:62], slot=slot,
                    current=rows.filter(day=now.date(), slot=slot).first())
    month = period(request)
    people = []
    rates = {}
    for rate in StaffSalary.objects.filter(month__lte=month).order_by('month'):
        rates[rate.user_id, rate.trainer_id] = rate.monthly_paise
    users = get_user_model().objects.filter(is_superuser=False).select_related('deskcontact').order_by('username')
    for obj in [*users, *Trainer.objects.order_by('name')]:
        item = details(obj)
        key = (obj.pk, None) if item['kind'] == 'user' else (None, obj.pk)
        people.append(dict(**item, salary=rates.get(key)))
    legacy = StaffShift.objects.filter(slot='legacy', day__year=month.year, day__month=month.month).select_related('user')
    previous = {}
    for shift in legacy:
        totals = previous.setdefault(shift.user.username, dict(pay=0, pending=0))
        if shift.payable is None:
            totals['pending'] += 1
        else:
            totals['pay'] += shift.payable
    return page(request, 'staff_shifts.html', 'Staff', people=people, legacy=legacy, previous=previous,
                month=month.strftime('%Y-%m'), period=month)


@allowed(admin=True)
@transaction.atomic
def employee(request, kind, pk, edit=False):
    if kind == 'user':
        qs = get_user_model().objects.filter(is_superuser=False)
    elif kind == 'trainer':
        qs = Trainer.objects.all()
    else:
        raise Http404
    obj = get_object_or_404(qs.select_for_update() if request.method == 'POST' else qs, pk=pk)
    person = {kind: obj}
    info = details(obj)
    month = period(request)
    if edit:
        month = timezone.localdate().replace(day=1)
        rate = rate_for(person, month)
        form = EmployeeForm(request.POST if request.method == 'POST' else None,
                            initial=dict(info, salary=Decimal(rate.monthly_paise)/100 if rate else None))
        form.fields['salary'].required = bool(rate)
        if request.method == 'POST' and form.is_valid():
            data = form.cleaned_data
            if kind == 'user':
                obj.first_name = data['name']
                obj.save(update_fields=['first_name'])
                DeskContact.objects.update_or_create(user=obj, defaults={'phone':data['phone']})
            else:
                obj.name, obj.phone = data['name'], data['phone']
                obj.save(update_fields=['name','phone'])
            amount = to_paise(data['salary']) if data['salary'] else None
            if amount:
                StaffSalary.objects.update_or_create(**person, month=month, defaults={'monthly_paise':amount})
            audit(request.user, 'staff.details_updated', obj, {'month':str(month),
                  'previous_paise':rate.monthly_paise if rate else None, 'monthly_paise':amount})
            messages.success(request, 'Staff details saved.')
            result = redirect('staff_overview', kind, pk)
            if request.GET.get('month'):
                result['Location'] += f'?month={period(request):%Y-%m}'
            return result
        return page(request, 'form.html', 'Edit staff', form=form, submit='Save details',
                    intro=f"{info['role']} · Salary applies from {month:%B %Y} until changed. Earlier months stay unchanged.")
    return page(request, 'staff_overview.html', info['name'], person=info,
                **overview(person, month, timezone.localtime()))


@allowed()
@require_POST
@transaction.atomic
def punch(request):
    if request.user.is_superuser:
        raise PermissionDenied
    user = get_user_model().objects.select_for_update().get(pk=request.user.pk)
    now = timezone.localtime().replace(second=0, microsecond=0)
    key = dict(user=user, day=now.date(), slot=slot_at(now))
    shift = StaffShift.objects.select_for_update().filter(**key).first()
    action = request.POST.get('action')
    if action == 'in' and not shift:
        shift = StaffShift.objects.create(**key, started=now)
        audit(user, 'staff.check_in', shift)
    elif (action == 'out' and shift and not shift.ended and shift.started < now
          and str(shift.pk) == request.POST.get('shift')):
        shift.ended = now
        shift.save(update_fields=['ended'])
        audit(user, 'staff.check_out', shift)
    else:
        messages.warning(request, 'Check the current shift and punch times.')
    return redirect('staff_shifts')


@allowed(admin=True)
@transaction.atomic
def correct(request, pk):
    shift = get_object_or_404(StaffShift.objects.select_for_update(), pk=pk)
    form = CorrectionForm(request.POST if request.method == 'POST' else None,
                          initial={'started':shift.started,'ended':shift.ended})
    if request.method == 'POST' and form.is_valid():
        start, end = form.cleaned_data['started'], form.cleaned_data['ended']
        wrong_slot = shift.slot != 'legacy' and (
            timezone.localdate(end) != shift.day or slot_at(start) != shift.slot or slot_at(end) != shift.slot)
        if wrong_slot or timezone.localdate(start) != shift.day or not start < end <= timezone.now() or end-start > timedelta(days=1):
            form.add_error(None, 'Use times in the original shift, with checkout after check-in and no later than now.')
        else:
            before = [str(shift.started), str(shift.ended)]
            shift.started, shift.ended = start, end
            shift.save(update_fields=['started','ended'])
            audit(request.user, 'staff.shift_corrected', shift, {'before':before, 'after':[str(start),str(end)],
                                                                 'reason':form.cleaned_data['reason']})
            if shift.slot == 'legacy':
                return redirect('staff_shifts')
            result = redirect('staff_overview', 'trainer' if shift.trainer_id else 'user', shift.trainer_id or shift.user_id)
            result['Location'] += f'?month={shift.day:%Y-%m}'
            return result
    return page(request, 'form.html', f'Correct {shift.slot} shift · {shift.user or shift.trainer} · {shift.day}',
                form=form, submit='Save correction')
