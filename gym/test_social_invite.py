from html import unescape
import re
from urllib.parse import parse_qs, urlsplit

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import TestCase
from django.utils import timezone

from .models import Member
from .templatetags.gym_tags import social_invite_link


class SocialInviteTests(TestCase):
    def test_profile_invite_targets_each_member(self):
        staff = get_user_model().objects.create_user('desk')
        staff.user_permissions.add(*Permission.objects.filter(
            content_type__app_label='gym', codename__in=['view_member', 'view_sptvisit']))
        self.client.force_login(staff)
        for number, section in enumerate(('normal', 'spt'), 1):
            member = Member.objects.create(member_number=number, name='Ravi & Co',
                                           phone=f'900000000{number}', section=section)
            prefix = '/spt' if section == 'spt' else ''
            page = self.client.get(f'{prefix}/members/{member.pk}/')
            self.assertContains(page, 'class="wa-action social-invite"', count=1)
            html = page.content.decode()
            self.assertLess(html.index('Created on'), html.index('wa-action social-invite'))
            href = re.search(r'class="wa-action social-invite" href="([^"]+)"', html)[1]
            url = urlsplit(unescape(href))
            self.assertEqual((url.scheme, url.netloc, url.path), ('https', 'wa.me', '/91' + member.phone))
            message, = parse_qs(url.query)['text']
            self.assertTrue(message.startswith('Hi Ravi & Co!'))
            self.assertEqual(re.findall(r'https://\S+', message), [
                'https://whatsapp.com/channel/0029VbEng9p3AzNNVVkbKk0S',
                'https://www.instagram.com/fat2fit_gymstudio?cnvx=ZGFqOTI2OHdzYmFm',
            ])

    def test_invite_availability(self):
        for options in ({'no_whatsapp': True}, {'archived': True}, {'legacy_status': 'Active'}):
            self.assertFalse(social_invite_link(Member(phone='9000000000', **options)))
        self.assertFalse(social_invite_link(Member(phone='invalid')))
        converted = Member(phone='+91 90000 00000', legacy_status='Active', converted_at=timezone.now())
        self.assertTrue(social_invite_link(converted).startswith('https://wa.me/919000000000?'))
