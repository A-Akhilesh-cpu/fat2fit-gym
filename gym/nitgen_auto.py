"""One local reader, leased to one signed-in browser session at a time."""
import threading
import time
from uuid import uuid4
from importlib import import_module

from django.conf import settings
from django.contrib.auth import get_user
from django.contrib.auth.signals import user_logged_out
from django.db import close_old_connections
from django.http import Http404, HttpRequest, JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST
from django.contrib.auth.decorators import permission_required

ACCESS = ('gym.view_member', 'gym.record_attendance')


class AutoDesk:
    def __init__(self):
        self.lock = threading.RLock()
        self.ticket = None
        self.until = 0
        self.latest = None

    def active(self):
        with self.lock:
            if self.ticket and self.until <= time.monotonic():
                self.stop()
            return self.ticket

    def start(self, key):
        with self.lock:
            current = self.active()
            if current and current[0] != key:
                raise ValueError('Another desk session is using the reader.')
            self.ticket = (key, uuid4().hex)
            self.until = time.monotonic() + 15
            self.latest = None

    def stop(self, key=None):
        with self.lock:
            if key is None or (self.ticket and self.ticket[0] == key):
                self.ticket = None
                self.latest = None

    def status(self, key, renew=False):
        with self.lock:
            ticket = self.active()
            enabled = bool(ticket and ticket[0] == key)
            if enabled and renew:
                self.until = time.monotonic() + 15
            event = None
            if self.latest and self.latest[0] == key and self.latest[1] > time.monotonic():
                event = self.latest[2]
            return {'enabled': enabled, 'event': event}

    def notify(self, ticket, title, detail, warn=True, visit=None):
        self.latest = (ticket[0], time.monotonic()+12, dict(
            id=uuid4().hex, title=title, detail=detail, warning=warn, visit=visit))

    def retry(self, ticket):
        with self.lock:
            if self.active() == ticket:
                self.notify(ticket,'Could not read finger','Lift your finger and try again.')

    def failed(self):
        with self.lock:
            ticket = self.ticket
            self.stop()
            if ticket:
                self.notify(ticket,'Auto attendance stopped','Check the USB reader and start again.')

    def result(self, ticket, hit):
        from .nitgen import record
        # Re-load the session after capture so a logout or permission change wins.
        close_old_connections()
        try:
            req = HttpRequest()
            req.session = import_module(settings.SESSION_ENGINE).SessionStore(ticket[0])
            user = get_user(req)
            with self.lock:
                if self.active() != ticket:
                    return
                if not user.has_perms(ACCESS):
                    self.stop()
                    return
                if hit is None:
                    self.notify(ticket,'Fingerprint not recognized','No visit saved. Try an enrolled finger.')
                    return
                try:
                    visit, duplicate = record(user, hit)
                except Http404:
                    self.notify(ticket,'Member unavailable','No visit saved. Check the member profile.')
                    return
                person = visit.member
                title = 'Already checked in' if duplicate else 'Check-in recorded'
                detail = f'{person.name} · #{person.member_number} · {visit.check_in:%I:%M:%S %p} IST'
                if duplicate:
                    detail += ' · No new visit saved.'
                if visit.warnings:
                    detail += ' ' + visit.warnings
                self.notify(ticket,title,detail,bool(visit.warnings),visit.pk)
                print('Auto check-in', visit.pk, 'duplicate' if duplicate else 'saved', flush=True)
        finally:
            close_old_connections()


desk = AutoDesk()


def signed_out(sender, request, **kwargs):
    if request and request.session.session_key:
        desk.stop(request.session.session_key)


user_logged_out.connect(signed_out, dispatch_uid='nitgen_local_logout')


@never_cache
@require_POST
@permission_required(ACCESS, raise_exception=True)
def control(request, command):
    if settings.HOSTED or settings.DATABASES['default']['ENGINE'] != 'django.db.backends.sqlite3':
        raise Http404
    key = request.session.session_key
    if not key:
        raise Http404
    reader = settings.NITGEN_LOCAL_READER
    if command == 'start':
        try:
            desk.start(key)
            reader.auto = desk
            reader.request('watch')
        except ValueError as exc:
            desk.stop(key)
            return JsonResponse({'error':str(exc)},status=409)
    elif command == 'pause':
        desk.stop(key)
    elif command != 'status':
        raise Http404
    return JsonResponse({**desk.status(key, renew=True), 'pending':bool(reader.pending)})
