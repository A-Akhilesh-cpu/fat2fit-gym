"""Authorize the gym's USB desk. Only the desk sees the fingerprint templates."""
from datetime import timedelta
import hashlib
import hmac
import json
import secrets
import time

from django.contrib.auth.decorators import permission_required
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404
from django.urls import path
from django.utils.crypto import salted_hmac
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from .desktop_sync import load, save
from .nitgen import ACCESS, eligible, record
from .services import audit

DEVICE = 'nitgen.desk.v1'
PENDING = 'nitgen.pending'
LIFETIME = timedelta(days=365)
EDIT = ('enroll', 'replace', 'confirm', 'cancel', 'forget')


def context(request):
    if not request.user.is_authenticated or not request.user.has_perms(ACCESS):
        return {}
    route = request.resolver_match
    return dict(nitgen=True, usb_hosted=True, usb_profile=bool(
        route and route.url_name == 'member' and eligible().filter(pk=route.kwargs['pk']).exists()))


def secret(device):
    return salted_hmac('nitgen.device', device['id'], algorithm='sha256').hexdigest()


def tag(request):
    return salted_hmac('nitgen.login', request.session.session_key).hexdigest()


def signature(key, domain, body):
    return hmac.new(key.encode(), (domain + ':' + body).encode(), 'sha256').hexdigest()


def ref(member):
    return f'{member.pk}.{int(member.created_at.timestamp() * 1000000)}'


@never_cache
@require_POST
@permission_required(ACCESS, raise_exception=True)
@transaction.atomic
def command(request):
    op = request.POST.get('op')
    if op in ('pair', 'revoke'):
        if not request.user.is_superuser:
            raise PermissionDenied
        if op == 'revoke':
            save(PENDING, {}, timedelta(0))
            save(DEVICE, {}, timedelta(0))
            audit(request.user, 'nitgen.revoked', request.user)
            return JsonResponse({'revoked': True})
        code = secrets.token_hex(32)
        save(PENDING, {'digest': hashlib.sha256(code.encode()).hexdigest(),
                       'owner': request.user.pk}, timedelta(seconds=90))
        return JsonResponse({'code': code})
    if op not in ('status', 'probe', 'scan', 'start', 'pause', *EDIT):
        raise Http404
    if op in EDIT and not request.user.has_perm('gym.change_member'):
        raise PermissionDenied
    if op == 'forget' and not request.user.is_superuser:
        raise PermissionDenied
    device = load(DEVICE)
    if not device:
        return JsonResponse({'error': 'Ask the owner to pair this PC in Attendance.'}, status=409)
    pk = request.POST.get('pk')
    member = ''
    if op in EDIT or (op == 'status' and pk):
        if not pk or not pk.isdecimal() or len(pk) > 15:
            raise Http404
        member = ref(get_object_or_404(eligible(), pk=pk))
    body = json.dumps(dict(op=op, member=member, tag=tag(request), nonce=secrets.token_hex(16),
                           exp=int(time.time()) + (300 if op == 'status' else 45)))
    return JsonResponse({'body': body, 'sig': signature(secret(device), 'command', body)})


@csrf_exempt
@never_cache
@require_POST
@transaction.atomic
def exchange(request):
    # The helper redeems the one-use owner code directly over HTTPS.
    pending = load(PENDING, lock=True)
    digest = hashlib.sha256(request.POST.get('code', '').encode()).hexdigest()
    if not pending or not hmac.compare_digest(digest, pending['digest']):
        raise PermissionDenied
    owner = get_object_or_404(get_user_model(), pk=pending['owner'], is_superuser=True, is_active=True)
    save(PENDING, {}, timedelta(0))
    device = {'id': secrets.token_hex(32), 'seen': {}}
    save(DEVICE, device, LIFETIME)
    audit(owner, 'nitgen.paired', owner)
    return JsonResponse({'key': secret(device)})


@never_cache
@require_POST
@permission_required(ACCESS, raise_exception=True)
@transaction.atomic
def result(request):
    device = load(DEVICE, lock=True)
    body = request.POST.get('body', '')
    sig = request.POST.get('sig', '')
    if not device or len(body) > 512 or not sig.isascii() or not hmac.compare_digest(
            signature(secret(device), 'visit', body), sig):
        raise PermissionDenied
    event = json.loads(body)
    now = int(time.time())
    if event['tag'] != tag(request) or not -10 <= now - event['at'] <= 60:
        raise PermissionDenied
    seen = {key: ts for key, ts in device['seen'].items() if ts >= now - 70}
    if event['nonce'] in seen:
        return JsonResponse({'accepted': True})
    person = get_object_or_404(eligible().select_for_update(), pk=event['member'].split('.')[0])
    if event['member'] != ref(person):
        raise Http404
    visit, duplicate = record(request.user, person.pk)
    seen[event['nonce']] = event['at']
    device['seen'] = seen
    save(DEVICE, device, LIFETIME)
    detail = f'{person.name} · #{person.member_number} · {visit.check_in:%I:%M:%S %p} IST'
    return JsonResponse(dict(title='Already checked in' if duplicate else 'Check-in recorded',
                             detail=detail + (' · ' + visit.warnings if visit.warnings else ''),
                             warning=bool(visit.warnings)))


urlpatterns = [
    path('command/', command, name='nitgen_command'),
    path('exchange/', exchange),
    path('result/', result, name='nitgen_result'),
]
