from html import unescape
import re
from urllib.parse import parse_qs, urlsplit

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import TestCase
from django.utils import timezone

from .models import AboutAsset, Member, Membership, Plan
from .templatetags.gym_tags import social_invite_link


class SocialInviteTests(TestCase):
    def test_directory_invite_and_profile_welcome(self):
        staff = get_user_model().objects.create_user('desk')
        staff.user_permissions.add(*Permission.objects.filter(
            content_type__app_label='gym', codename__in=['view_member', 'view_sptvisit']))
        self.client.force_login(staff)
        AboutAsset.objects.create(kind='brochure', content=b'%PDF')
        today = timezone.localdate()
        for number, section in enumerate(('normal', 'spt'), 1):
            member = Member.objects.create(member_number=number, name='Ravi & Co',
                                           phone=f'900000000{number}', section=section)
            is_spt = section == 'spt'
            plan = Plan.objects.create(name=f'Test {section}', category='spt' if is_spt else 'fitness',
                                       days=1, session_limit=12 if is_spt else 0, price_paise=300000)
            Membership.objects.create(member=member, plan=plan, plan_name=plan.name, category=plan.category,
                                      start=today, end=None if is_spt else today, created_by=staff,
                                      price_paise=300000, catalogue_paise=300000, session_limit=plan.session_limit)
            prefix = '/spt' if section == 'spt' else ''
            page = self.client.get(f'{prefix}/members/{member.pk}/')
            self.assertContains(page, 'aria-label="Send welcome on WhatsApp"', count=1)
            self.assertNotContains(page, 'Share WhatsApp channel')
            self.assertNotContains(page, 'instagram.com')
            directory = self.client.get('/members/', {'status': 'active', 'section': section})
            self.assertContains(directory, 'aria-label="Share WhatsApp channel and Instagram links with Ravi &amp; Co on WhatsApp"', count=1)
            self.assertNotContains(directory, 'Send welcome on WhatsApp')
            html = directory.content.decode().split('View →</a>', 1)[1].split('</td>', 1)[0]
            self.assertIn('Brochure PDF', html)
            self.assertIn('Share PDF', html)
            href = re.search(r'class="wa-action" href="([^"]+)"', html)[1]
            url = urlsplit(unescape(href))
            self.assertEqual((url.scheme, url.netloc, url.path), ('https', 'wa.me', '/91' + member.phone))
            message, = parse_qs(url.query)['text']
            self.assertTrue(message.startswith('Hi Ravi & Co!'))
            self.assertEqual(re.findall(r'https://\S+', message), [
                'https://whatsapp.com/channel/0029VbEng9p3AzNNVVkbKk0S',
                'https://www.instagram.com/fat2fit_gymstudio?cnvx=ZGFqOTI2OHdzYmFm',
            ])
            member.no_whatsapp = True
            member.email = 'demo@example.com'
            member.save()
            opted_out = self.client.get('/members/', {'section': section})
            self.assertNotContains(opted_out, 'Share WhatsApp channel')
            self.assertContains(opted_out, 'mailto:demo@example.com')

    def test_invite_availability(self):
        for options in ({'no_whatsapp': True}, {'archived': True}, {'legacy_status': 'Active'}):
            self.assertFalse(social_invite_link(Member(phone='9000000000', **options)))
        self.assertFalse(social_invite_link(Member(phone='invalid')))
        converted = Member(phone='+91 90000 00000', legacy_status='Active', converted_at=timezone.now())
        self.assertTrue(social_invite_link(converted).startswith('https://wa.me/919000000000?'))
