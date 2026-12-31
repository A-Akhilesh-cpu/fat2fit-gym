from copy import deepcopy
import json
import time
from django.conf import settings
from django.contrib.auth.models import User, Permission
from django.test import TestCase, override_settings, Client
from django.urls import path, include

from .models import Member, Attendance
from .nitgen_hosted import signature, ref

urlpatterns = [path('', include('gym.urls')), path('attendance/nitgen/', include('gym.nitgen_hosted'))]
templates = deepcopy(settings.TEMPLATES)
processors = templates[0]['OPTIONS']['context_processors']
processors[:] = [p for p in processors if not p.startswith('gym.nitgen')]
processors.append('gym.nitgen_hosted.context')
base = '/attendance/nitgen/'


@override_settings(ROOT_URLCONF=__name__, TEMPLATES=templates, ALLOWED_HOSTS=['testserver'])
class NitgenDesk(TestCase):
    def setUp(self):
        self.owner = User.objects.create_superuser('test_owner')
        self.client.force_login(self.owner)
        self.person = Member.objects.create(member_number=412, name='Demo', gender='other')
        self.pk = self.person.pk

    def cmd(self, op):
        return self.client.post(base+'command/', {'op':op, 'pk':self.pk})

    def pair(self):
        code = self.cmd('pair').json()
        exchange = Client(enforce_csrf_checks=True)
        key = exchange.post(base+'exchange/', code).json()['key']
        self.assertEqual(exchange.post(base+'exchange/', code).status_code, 403)
        return key

    def test_pages(self):
        for url in ['/dashboard/', '/members/', '/attendance/', f'/members/{self.pk}/']:
            page = self.client.get(url)
            self.assertContains(page, 'nitgen-desk.js')
            self.assertNotContains(page, 'nitgen-auto.js')
        self.assertContains(self.client.get('/attendance/'), 'Pair this PC')
        self.assertContains(self.client.get('/attendance/'), 'Record a visit')
        self.assertContains(self.client.get(f'/members/{self.pk}/'), 'Member fingerprint')

    def test_permissions(self):
        self.pair()
        staff = User.objects.create_user('test_staff')
        self.client.force_login(staff)
        self.assertEqual(self.cmd('status').status_code, 403)
        staff.user_permissions.add(*Permission.objects.filter(content_type__app_label='gym',
                                  codename__in=['record_attendance','view_member']))
        self.assertEqual(self.cmd('status').status_code, 200)
        for op in ['pair', 'revoke', 'enroll', 'cancel', 'replace', 'confirm', 'forget']:
            self.assertEqual(self.cmd(op).status_code, 403)
        staff.user_permissions.add(Permission.objects.get(content_type__app_label='gym', codename='change_member'))
        self.assertEqual(self.cmd('replace').status_code, 200)
        self.assertEqual(self.cmd('forget').status_code, 403)

    def test_signed_visit(self):
        key = self.pair()
        token = self.cmd('enroll').json()
        self.assertEqual(signature(key,'command',token['body']),token['sig'])
        cmd = json.loads(token['body'])
        self.assertEqual(cmd['member'], ref(self.person))
        def post(nonce, **kwargs):
            data = dict(member=cmd['member'], at=int(time.time()), nonce=nonce, tag=cmd['tag'])
            data.update(kwargs)
            body = json.dumps(data)
            return self.client.post(base+'result/', {'body':body, 'sig':signature(key,'visit',body)})
        self.assertEqual(post('a', tag='different').status_code, 403)
        self.assertEqual(post('b', at=1).status_code, 403)
        self.assertEqual(post('c', member=f'{self.pk}.0').status_code, 404)
        self.assertEqual(self.client.post(base+'result/',token).status_code, 403)
        self.assertFalse(Attendance.objects.exists())
        self.assertEqual(post('d').json()['title'],'Check-in recorded')
        self.assertTrue(post('d').json()['accepted'])
        self.assertEqual(post('e').json()['title'],'Already checked in')
        self.assertEqual(Attendance.objects.count(),1)
        self.cmd('revoke')
        self.assertEqual(post('f').status_code, 403)
        self.assertEqual(self.cmd('status').status_code,409)

    def test_unavailable(self):
        self.pair()
        Member.objects.filter(pk=self.pk).update(archived=True)
        self.assertEqual(self.cmd('confirm').status_code,404)
        self.assertNotContains(self.client.get(f'/members/{self.pk}/'), 'Member fingerprint')
