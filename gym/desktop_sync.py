"""Owner-approved backup PC. Session records are excluded from transferable gym backups."""
import hashlib
import json
import logging
import secrets
import tempfile
from datetime import timedelta
from pathlib import Path
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.sessions.models import Session
from django.core import signing
from django.db import transaction
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.utils.crypto import salted_hmac
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from .automatic_backup import Vault, PREFIX
from .cloud_backup import export_backup
from .services import audit
from .views import allowed

CHUNK = 2 * 1024 * 1024
FOLDER = 'desktop/transfer/'


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def slot(kind):
    # Separate namespace and signing salt from browser login sessions.
    return salted_hmac('gym.pc.slot', kind).hexdigest()


def load(kind, lock=False):
    rows = Session.objects.select_for_update() if lock else Session.objects
    row = rows.filter(pk=slot(kind), expire_date__gt=timezone.now()).first()
    return signing.loads(row.session_data, salt='gym.pc.'+kind) if row else {}


def save(kind, data, lifetime):
    Session.objects.update_or_create(pk=slot(kind), defaults={
        'session_data': signing.dumps(data, salt='gym.pc.'+kind),
        'expire_date': timezone.now()+lifetime})


# The old Windows worker still polls every 15 seconds. Only an idle reply can
# bypass Postgres. Export, download, acknowledgement and pairing always authenticate.
IDLE_KEY = 'desktop/idle-v4'


def quiet_hours():
    from .sync_hours import reader_open
    return getattr(settings, 'GYM_SYNC_HOURS', False) and not reader_open(timezone.now())


def wake_backup():
    if not getattr(settings, 'GYM_SYNC_HOURS', False):
        return
    try:
        Vault().write(IDLE_KEY, b'{}')
    except Exception:
        # The DB queue is authoritative and survives storage outages.
        logging.getLogger(__name__).warning('Backup wake signal unavailable')


def idle_status(token, now):
    from .quick_setup import due_day
    try:
        memo = json.loads(Vault().read(IDLE_KEY))
        if (memo and 0 <= now - memo['at'] < 3600
                and memo['daily'] == due_day(timezone.localtime())
                and secrets.compare_digest(memo['proof'], digest(token))):
            return JsonResponse({'job':'', 'verified':memo['verified']})
    except Exception:
        # An absent, stale or unreadable hint always falls back to the live queue.
        pass
    return None


def remember_idle(pc, verified, now):
    try:
        memo = dict(at=now, proof=pc['proof'], daily=pc['daily'], verified=verified)
        Vault().write(IDLE_KEY, json.dumps(memo).encode())
        # A logout or re-pair may have committed while the object was being written.
        fresh = load('pc')
        if fresh.get('signouts') or fresh.get('proof') != pc['proof'] or fresh.get('verified') != pc['verified']:
            wake_backup()
    except Exception:
        wake_backup()


def status():
    pc = load('pc')
    if not pc:
        return {}
    now = timezone.now()
    return {'retrying': pc.get('attempts',0) >= 2,
            'online': pc.get('seen',0) > now.timestamp()-180,
            'quiet': pc.get('v4') and quiet_hours(),
            'verified': timezone.datetime.fromtimestamp(pc['verified'], timezone.get_current_timezone())
                        if pc.get('verified') else None}


@allowed(admin=True)
@never_cache
@require_POST
@transaction.atomic
def manage(request):
    if not getattr(settings, 'CLOUD_BACKUP_DESKTOP_ONLY', False):
        raise Http404
    owner = request.user
    if request.POST.get('action') == 'revoke':
        Session.objects.filter(pk__in=[slot('code'),slot('pc'),slot('quick-approval')]).delete()
        transaction.on_commit(wake_backup)
        audit(owner,'backup.pc_revoked',owner)
        messages.success(request,'Backup PC disconnected. Existing ZIP files stay on the computer.')
        return redirect('backups')
    if request.POST.get('action') != 'issue' or not owner.check_password(request.POST.get('password','')):
        messages.error(request,'Enter your current owner password to create a code.')
        return redirect('backups')
    code = secrets.token_urlsafe(18)
    save('code', dict(owner=owner.pk, proof=digest(code), auth=owner.get_session_auth_hash()),
         timedelta(minutes=10))
    audit(owner,'backup.code_issued',owner)
    return render(request,'pc_code.html',dict(title='Pair backup PC',code=code))


def owner_for(data):
    owner = get_user_model().objects.filter(pk=data.get('owner'),is_superuser=True,is_active=True).first()
    if owner and secrets.compare_digest(data.get('auth',''),owner.get_session_auth_hash()):
        return owner
    raise Http404


@transaction.atomic
def exchange(code):
    pending = load('code',lock=True)
    if not secrets.compare_digest(pending.get('proof',''),digest(code)):
        raise Http404
    owner = owner_for(pending)
    Session.objects.filter(pk=slot('code')).delete()
    token = secrets.token_urlsafe(32)
    save('pc',dict(owner=owner.pk,auth=pending['auth'],proof=digest(token)),timedelta(days=365))
    audit(owner,'backup.pc_paired',owner)
    return JsonResponse({'token': token})


def authorize(token,lock=False):
    pc = load('pc',lock)
    if not secrets.compare_digest(pc.get('proof',''),digest(token)):
        raise Http404
    owner_for(pc)
    return pc


@transaction.atomic
def update(token, **changes):
    pc = authorize(token,True)
    pc.update(changes)
    save('pc',pc,timedelta(days=365))


def waiting(pc, direct, now):
    # An upgraded PC can recover immediately from a failed legacy download.
    return pc.get('retry_at',0)>now and not (direct and not pc.get('direct'))


@transaction.atomic
def reserve(token, direct, job):
    pc = authorize(token, True)
    now = timezone.now().timestamp()
    if waiting(pc, direct, now):
        return False
    if pc.get('v4') and job != 'manual':
        from .quick_setup import next_job
        if not job or job != next_job(pc, timezone.localtime()):
            raise Http404
    attempts = 1 if direct and not pc.get('direct') else pc.get('attempts',0)+1
    delay = (900,3600,21600)[min(attempts,3)-1]
    pc.update(attempts=attempts, retry_at=now+delay, direct=direct, transfer=None)
    save('pc', pc, timedelta(days=365))
    return True


def prepare(token, job=None, direct=False):
    if not reserve(token, direct, job):
        return JsonResponse({'retry': True}, status=429)
    with tempfile.TemporaryDirectory() as folder:
        path = export_backup(Path(folder)/'backup.zip')
        total = path.stat().st_size
        checksum = hashlib.sha256()
        vault = Vault()
        links = []
        if direct:
            key = AESGCM.generate_key(bit_length=256)
            cipher = AESGCM(key)
        # Bounded reusable slots. No unencrypted ZIPs or public URLs in storage.
        with path.open('rb') as src:
            count = 0
            while block := src.read(CHUNK):
                checksum.update(block)
                if direct:
                    # Each export has its own key, returned only to the paired PC.
                    nonce = secrets.token_bytes(12)
                    data = nonce + cipher.encrypt(nonce, block, str(count).encode())
                    obj = dict(Bucket=vault.bucket, Key=PREFIX+FOLDER+str(count))
                    vault.client.put_object(**obj, Body=data, CacheControl='private, no-store',
                                            ContentType='application/octet-stream')
                    links.append(vault.client.generate_presigned_url('get_object', Params=obj, ExpiresIn=900))
                else:
                    vault.write(FOLDER+str(count),block)
                count += 1
        transfer = dict(sha=checksum.hexdigest(),size=total,count=count)
        if job:
            transfer['job']=job
        update(token,transfer=transfer,until=timezone.now().timestamp()+1800)
        if direct:
            return JsonResponse(dict(transfer, links=links, key=key.hex()))
        return JsonResponse(transfer)


@csrf_exempt
@never_cache
@require_POST
def sync(request, action):
    if not getattr(settings,'CLOUD_BACKUP_DESKTOP_ONLY',False):
        raise Http404
    scheme,_,token=request.headers.get('Authorization','').partition(' ')
    if scheme!='Bearer' or not token:
        raise Http404
    if action=='pair':
        return exchange(token)
    now=timezone.now().timestamp()
    quiet = action == 'status' and quiet_hours()
    if quiet:
        cached = idle_status(token, now)
        if cached is not None:
            return cached
    pc=authorize(token)
    direct=request.headers.get('X-Backup-Transport')=='r2-v1'
    held=waiting(pc,direct,now)
    if pc.get('v4'):
        from .quick_setup import next_job
        job=next_job(pc,timezone.localtime())
        if action=='status':
            if pc.get('seen',0)<now-30:
                update(token,seen=now)
            verified=pc.get('verified')
            if verified:
                verified=timezone.datetime.fromtimestamp(verified,timezone.get_current_timezone()).strftime('%d %b %I:%M %p IST')
            if quiet and not job and verified:
                remember_idle(pc, verified, now)
            return JsonResponse({'job':'' if held else job,'verified':verified,'waiting':held})
        if action=='export':
            choice=request.headers.get('X-Setup-Job')
            if not choice or choice not in ('manual',job):
                raise Http404
            return prepare(token,choice,direct)
    if action=='status':
        vault=Vault()
        name=PREFIX+'desktop/signout'
        objects=vault.client.list_objects_v2(Bucket=vault.bucket,Prefix=name,MaxKeys=1)
        marker=next((o['ETag'].strip('"') for o in objects.get('Contents',[]) if o['Key']==name),None)
        update(token,seen=now)
        return JsonResponse({'request':None if held else marker})
    if action=='export':
        return prepare(token,direct=direct)
    transfer=pc.get('transfer')
    if not transfer or pc['until']<now or request.headers.get('X-Backup-SHA')!=transfer['sha']:
        raise Http404
    if action=='part' and not pc.get('direct'):
        part=request.headers.get('X-Backup-Part','')
        if not part.isascii() or not part.isdigit() or len(part)>4 or int(part)>=transfer['count']:
            raise Http404
        return HttpResponse(Vault().read(FOLDER+str(int(part))),content_type='application/octet-stream')
    if action=='complete':
        with transaction.atomic():
            fresh=authorize(token,lock=True)
            if fresh.get('transfer')!=transfer:
                raise Http404
            job=transfer.get('job','manual')
            if job.startswith('Signout-') and fresh.get('signouts') and job=='Signout-'+fresh['signouts'][0]:
                fresh['signouts'].pop(0)
            if job.startswith('Daily-'):
                fresh['daily']=job[6:16]
            fresh.update(verified=now,seen=now,transfer=None,attempts=0,retry_at=0,
                         reason=job.split('-')[0].capitalize())
            save('pc',fresh,timedelta(days=365))
        vault=Vault()
        for i in range(transfer['count']):
            vault.client.delete_object(Bucket=vault.bucket,Key=PREFIX+FOLDER+str(i))
        wake_backup()
        return JsonResponse({'verified':True})
    raise Http404
