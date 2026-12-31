"""Local USB attendance. The desktop preview supplies the process-local SDK reader."""
from datetime import datetime, timedelta

from django.conf import settings
from django.contrib.auth.decorators import permission_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import Http404, HttpResponseRedirect
from django.shortcuts import get_object_or_404
from django.urls import path, reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from .biometric import save_punch
from .models import Member, Attendance

from .nitgen_auto import ACCESS, control, desk


def eligible():
    return Member.objects.filter(Member.registered, archived=False, section='normal')


def context(request):
    reader = getattr(settings, 'NITGEN_LOCAL_READER', None)
    if settings.HOSTED or not reader or not request.user.has_perms(ACCESS):
        return {}
    state = {'nitgen': True, 'usb_auto': desk.status(request.session.session_key)['enabled']}
    route = request.resolver_match
    if not route or route.url_name not in ('member', 'attendance'):
        return state
    linked = reader.enrolled
    state.update(usb_pending=reader.pending, usb_links=linked)
    if route.url_name == 'member':
        state['usb_profile'] = eligible().filter(pk=route.kwargs['pk']).exists()
    else:
        state['usb_count'] = eligible().filter(pk__in=linked).count()
        state['usb_choices'] = eligible().exclude(pk__in=linked).order_by('member_number')[:3]
    feedback = request.session.pop('nitgen_result', None)
    if feedback:
        state['usb_result'] = feedback
        if feedback.get('visit'):
            state['usb_visit'] = Attendance.objects.select_related('member').filter(pk=feedback['visit']).first()
    return state


@transaction.atomic
def record(user, pk):
    person = get_object_or_404(eligible().select_for_update(), pk=pk)
    now = timezone.localtime().replace(tzinfo=None, microsecond=0)
    previous = person.attendance.filter(day=now.date()).order_by('-check_in').first()
    if previous and now - datetime.combine(previous.day, previous.check_in) < timedelta(minutes=1):
        return previous, True
    save_punch({'member':person, 'when':now, 'device':'Nitgen USB', 'code':str(person.member_number),
                'result':'Repeat entry' if previous else 'First check-in'}, user, automatic=True)
    return person.attendance.get(day=now.date(), check_in=now.time()), False


@require_POST
@permission_required(ACCESS, raise_exception=True)
def action(request, mode, pk=None):
    if settings.HOSTED or settings.DATABASES['default']['ENGINE'] != 'django.db.backends.sqlite3':
        raise Http404
    reader = settings.NITGEN_LOCAL_READER
    target = reverse('attendance')
    replacing = pk is not None and reader.pending == pk and pk in reader.enrolled
    if pk is not None:
        if not request.user.has_perm('gym.change_member'):
            raise PermissionDenied
        person = get_object_or_404(eligible(), pk=pk)
        target = reverse('member', args=[pk])
        if mode == 'cancel' and reader.pending != pk:
            raise Http404
    feedback = {}
    try:
        hit = reader.request(mode, pk)
    except ValueError as error:
        feedback = {'warning':True, 'title':str(error)}
    except (RuntimeError, OSError) as error:
        print('Nitgen reader stopped:', error, flush=True)
        feedback = {'warning':True, 'title':'Scan stopped. No visit saved.',
                    'detail':'Check the USB connection, close other scanner windows and enroll again.'}
    else:
        if mode == 'scan':
            if hit is None:
                feedback = {'warning':True, 'title':'Fingerprint not recognized',
                            'detail':'No visit saved. Try again with an enrolled finger.'}
            else:
                visit, duplicate = record(request.user, hit)
                feedback = {'title':'Already checked in' if duplicate else 'Check-in recorded',
                            'detail':'No new visit saved.' if duplicate else '',
                            'visit':visit.pk, 'warning':bool(visit.warnings)}
        elif mode == 'confirm':
            if replacing:
                feedback = {'title':f'Fingerprint changed for {person.name}.',
                            'detail':'Only the new finger can check in now.'}
            else:
                feedback = {'title':f'Fingerprint linked to {person.name}.'}
        elif mode == 'cancel' and replacing:
            feedback = {'title':'Change cancelled. The original finger is still enrolled.'}
        elif mode == 'end':
            feedback = {'title':'Fingerprint session cleared. Attendance history kept.'}
    request.session['nitgen_result'] = feedback
    return HttpResponseRedirect(target + '#nitgen')


urlpatterns = [
    path('auto/<str:command>/', control, name='usb_auto'),
    path('scan/', action, {'mode':'scan'}, name='usb_scan'),
    path('end/', action, {'mode':'end'}, name='usb_end'),
    *[path(f'{operation}/<int:pk>/', action, {'mode':operation}, name='usb_' + operation)
      for operation in ('enroll','replace','confirm','cancel')],
]
