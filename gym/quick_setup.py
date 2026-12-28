"""Owner-authorized, single-use setup on the isolated preview site."""
import hashlib
import secrets
import tempfile
from datetime import timedelta
from pathlib import Path

from django.conf import settings
from django.contrib.sessions.models import Session
from django.core.files.storage import default_storage
from django.db import transaction, IntegrityError
from django.http import FileResponse, Http404, JsonResponse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from . import desktop_sync as sync, cloud_backup
from .models import AttendanceReader
from .reader import ReaderForm
from .services import audit
from .views import allowed

INSTALLER = settings.BASE_DIR.parent/'output'/'Fat2Fit-Setup-4-Preview.exe'
CODE = 'quick-approval'
PC = 'pc' if settings.HOSTED else 'preview-backup'
INSTALLER_KEY = ''
LIFETIME = timedelta(days=365)


def due_day(now):
    # The most recent 11 PM in the gym's timezone, including across month ends.
    return (now - timedelta(hours=23)).date().isoformat()


@transaction.atomic
def queue_logout():
    pc = sync.load(PC,lock=True)
    if not pc or not pc.get('v4'):
        return False
    sync.owner_for(pc)
    pc.setdefault('signouts',[]).append(secrets.token_hex(12))
    sync.save(PC,pc,LIFETIME)
    transaction.on_commit(sync.wake_backup)
    return True


def next_job(pc, now):
    if not pc.get('verified'):
        return 'First-' + pc['id']
    if pc.get('signouts'):
        return 'Signout-' + pc['signouts'][0]
    day = due_day(now)
    if pc.get('daily','') < day:
        return 'Daily-' + day + '-' + pc['id']
    return ''


def enabled(request):
    if settings.HOSTED:
        return (getattr(settings,'CLOUD_BACKUP_DESKTOP_ONLY',False) and request.is_secure()
                and request.get_host() in ('project-6jj3x.vercel.app','fat2fit-gym-a-akhilesh-cpus-projects.vercel.app'))
    return (getattr(settings,'QUICK_PREVIEW',False) and not settings.HOSTED
            and request.META.get('REMOTE_ADDR') == '127.0.0.1'
            and request.get_host() in ('127.0.0.1:8844','testserver'))

def context(request):
    if not request.user.is_superuser or not enabled(request):
        return {}
    return dict(quick_setup=True, devices=AttendanceReader.objects.order_by('device'),
                hosted_setup=settings.HOSTED, installer_ready=bool(INSTALLER_KEY) if settings.HOSTED else INSTALLER.is_file())

@allowed(admin=True)
@never_cache
def download(request):
    if not enabled(request):
        raise Http404
    if settings.HOSTED:
        from django.http import HttpResponseRedirect
        if not INSTALLER_KEY:
            raise Http404
        url=default_storage.connection.meta.client.generate_presigned_url('get_object',
            Params={'Bucket':default_storage.bucket_name,'Key':INSTALLER_KEY},ExpiresIn=180)
        return HttpResponseRedirect(url)
    if not INSTALLER.is_file():
        raise Http404
    return FileResponse(INSTALLER.open('rb'),as_attachment=True,content_type='application/octet-stream')

@allowed(admin=True)
@never_cache
def check(request):
    if not enabled(request):
        raise Http404
    pc = sync.load(PC)
    verified = pc.get('verified')
    if verified and settings.HOSTED:
        verified=timezone.localtime(timezone.datetime.fromtimestamp(verified,timezone.get_current_timezone())).strftime('%d %b, %I:%M:%S %p IST')
    state = 'No backup PC paired'
    if pc:
        state = 'Connected' if pc.get('seen',0) > timezone.now().timestamp()-150 else 'Waiting for PC'
        if state == 'Waiting for PC' and pc.get('v4') and sync.quiet_hours():
            state = 'Reduced status checks outside gym hours'
        if verified:
            state += ' · ZIP verified · '+pc.get('reason','Backup')+' · '+verified
        pending = next_job(pc,timezone.localtime()) if pc.get('v4') else ''
        if pending:
            state += ' · '+pending.split('-')[0]+' pending'
    return JsonResponse(dict(
        reader=', '.join(f'{r.device} · {r.status_label}' for r in AttendanceReader.objects.order_by('device')),
        backup=state,
        used=request.session.get('quick_id') == pc.get('id') and bool(pc) or
             bool(request.session.get('quick_id') and sync.load('paired').get('id')==request.session['quick_id'])))

def error(text):
    return JsonResponse({'error':text},status=400)

@allowed(admin=True)
@never_cache
@require_POST
@transaction.atomic
def approve(request):
    if not enabled(request):
        raise Http404
    owner = request.user
    form = request.POST
    limit = 'setup-attempts-'+str(owner.pk)
    attempts = sync.load(limit,lock=True).get('tries',0)
    if attempts >= 5:
        return error('Try again in 5 minutes.')
    if not owner.check_password(form.get('password','')):
        sync.save(limit,{'tries':attempts+1},timedelta(minutes=5))
        return error('Check your owner password.')
    Session.objects.filter(pk=sync.slot(limit)).delete()
    backup = bool(form.get('backup'))
    device = {}
    if form.get('attendance'):
        selected = form.get('existing','')
        if selected:
            reader = AttendanceReader.objects.filter(device=selected).first()
            if not reader:
                return error('Refresh the page and choose an existing device.')
            device = dict(device=reader.device,serial=reader.serial,key=reader.key_digest)
        else:
            details = ReaderForm(form)
            if not details.is_valid():
                return error('Enter the device name and serial printed on the machine.')
            device = details.cleaned_data
            if AttendanceReader.objects.filter(serial=device['serial']).exists() or AttendanceReader.objects.filter(device=device['device']).exists():
                return error('Choose the existing machine from the list.')
    if not backup and not device:
        return error('Choose attendance, backups or both.')
    code = secrets.token_urlsafe(24)
    identifier = secrets.token_hex(12)
    sync.save(CODE,dict(owner=owner.pk,auth=owner.get_session_auth_hash(),proof=sync.digest(code),
                       device=device,backup=backup,id=identifier),timedelta(minutes=10))
    request.session['quick_id'] = identifier
    audit(owner,'setup.code_issued',owner)
    return JsonResponse({'code':code})

@transaction.atomic
def redeem(token, inspect):
    data = sync.load(CODE,lock=True)
    if not secrets.compare_digest(data.get('proof',''),sync.digest(token)):
        raise Http404
    owner = sync.owner_for(data)
    device = data['device']
    if inspect:
        return JsonResponse({'serial':device.get('serial','')})
    reply = {}
    if device:
        key = secrets.token_urlsafe(32)
        if 'key' in device:
            reader = AttendanceReader.objects.select_for_update().filter(
                device=device['device'],serial=device['serial'],key_digest=device['key']).first()
            if not reader:
                raise Http404
            reader.owner, reader.key_digest = owner, sync.digest(key)
            reader.last_connected = reader.machine_checked = reader.machine_online = None
            reader.save()
        else:
            reader = AttendanceReader.objects.create(**device,owner=owner,key_digest=sync.digest(key))
        audit(owner,'reader.paired',reader)
        reply['reader'] = key
    if data['backup']:
        reply['backup'] = secrets.token_urlsafe(32)
        Session.objects.filter(pk=sync.slot('code')).delete()
        sync.save(PC,dict(owner=owner.pk,auth=data['auth'],proof=sync.digest(reply['backup']),
                          id=data['id'],v4=True,daily=due_day(timezone.localtime())),LIFETIME)
        transaction.on_commit(sync.wake_backup)
        audit(owner,'backup.pc_paired',owner)
    if not Session.objects.filter(pk=sync.slot(CODE)).delete()[0]:
        raise Http404
    sync.save('paired',{'id':data['id']},timedelta(minutes=10))
    return JsonResponse(reply)

@csrf_exempt
@never_cache
@require_POST
def connect(request,action):
    scheme,_,token = request.headers.get('Authorization','').partition(' ')
    if not enabled(request) or scheme!='Bearer' or not token:
        raise Http404
    if action in ('inspect','pair'):
        try:
            return redeem(token,action=='inspect')
        except IntegrityError:
            return error('Machine already registered. Select the existing device.')
    if settings.HOSTED:
        raise Http404
    with transaction.atomic():
        pc = sync.load(PC,lock=True)
        if not secrets.compare_digest(pc.get('proof',''),sync.digest(token)):
            raise Http404
        sync.owner_for(pc)
        now = timezone.localtime()
        pc['seen'] = now.timestamp()
        if action=='status':
            sync.save(PC,pc,LIFETIME)
            return JsonResponse({'job':next_job(pc,now),'verified':pc.get('verified')})
        job = request.headers.get('X-Setup-Job','manual')
        if action=='verified':
            if pc.get('pending') != job:
                raise Http404
            pc.pop('pending')
            if job.startswith('Signout-') and pc.get('signouts') and job=='Signout-'+pc['signouts'][0]:
                pc['signouts'].pop(0)
            if job.startswith('Daily-'):
                pc['daily'] = job[6:16]
            pc['reason'] = job.split('-')[0].capitalize()
            pc['verified'] = now.strftime('%d %b, %I:%M:%S %p IST')
            sync.save(PC,pc,LIFETIME)
            return JsonResponse({'ok':True})
        if action!='backup' or (job!='manual' and (not job or job!=next_job(pc,now))):
            raise Http404
        fixture = cloud_backup.serialize_database('default')
        pc['pending'] = job
        sync.save(PC,pc,LIFETIME)
    with tempfile.TemporaryDirectory() as folder:
        archive = cloud_backup.write_archive(Path(folder)/'preview.zip',fixture,default_storage)
        stream = tempfile.TemporaryFile()
        with archive.open('rb') as src:
            sha = hashlib.sha256()
            while chunk := src.read(1024*1024):
                sha.update(chunk)
                stream.write(chunk)
        stream.seek(0)
    return FileResponse(stream,headers={'X-Archive-SHA':sha.hexdigest()})
