from datetime import timedelta
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from .forms import MembershipForm
from .management.commands.update_plan_rates import update_rates
from .models import Member, Membership, Payment, Plan
from .services import purchase


class PlanRateTests(TestCase):
    def setUp(self):
        self.owner = get_user_model().objects.create_superuser('rate_owner')
        self.client.force_login(self.owner)
        self.member = Member.objects.create(name='Rate test', member_number=500, phone='9000000500')
        self.today = timezone.localdate()

    def sale(self, plan, **overrides):
        return dict(dict(plan=plan, price=plan.price_paise // 100, paid=0, reason='',
                         method='cash', start=self.today, due_date=self.today, request_key=uuid4()),
                    **overrides)

    def test_rates_and_history(self):
        old = Plan.objects.get(name='Gym with PT 1M')
        purchase(self.owner, self.member, self.sale(old, paid=500))
        def history():
            return (list(Membership.history.values()), list(Payment.objects.values()),
                    list(Plan.objects.filter(category='spt').values()),
                    list(Plan.objects.filter(name__startswith='Strength').values()))
        before = history()
        update_rates(self.owner)
        self.assertEqual(update_rates(self.owner), [])
        self.assertEqual(history(), before)
        rates = {
            'GT': [2500, 4000, 5000, 7000, 12000],
            'PT': [4000, 8000, 12000, 21000, 36000],
            'GT + PT': [6000, 12000, 18000, 28000, 55000],
            'Locker': [300, 500, 800, 1000, 1500],
        }
        for kind, prices in rates.items():
            durations = [1, 2, 3, 4, 6] if kind == 'Locker' else [1, 2, 3, 6, 12]
            rows = [p for p in Plan.for_sale() if p.display_name.startswith(kind + ' · ')]
            self.assertEqual([(p.days, p.price_paise) for p in rows],
                             [(m*30, r*100) for m, r in zip(durations, prices)])
        old.refresh_from_db()
        self.assertEqual(old.price_paise, 600000)
        self.assertEqual(Membership.objects.get().balance, 350000)
        self.assertContains(self.client.get('/plans/'), 'GT + PT · 2 Months')

    def test_pt_fixed_duration_and_price(self):
        update_rates(self.owner)
        gt = Plan.objects.get(name='General 2M')
        pt = Plan.objects.get(category='pt', days=180)
        with self.assertRaisesRegex(ValueError, 'Add or renew GT'):
            purchase(self.owner, self.member, self.sale(pt))
        purchase(self.owner, self.member, self.sale(gt))
        url = f'/members/{self.member.pk}/membership/'
        self.assertNotContains(self.client.get(url), 'id_months')
        data = self.sale(pt)
        data['plan'] = pt.pk
        data['catalogue'] = MembershipForm().initial['catalogue']
        self.assertContains(self.client.post(url, dict(data, months=4)), 'fixed duration')
        self.assertContains(self.client.post(url, dict(data, price=24000)), 'Record a reason')
        self.assertEqual(self.client.post(url, data).status_code, 302)
        item = Membership.objects.get(category='pt')
        self.assertEqual((item.end, item.catalogue_paise), (self.today + timedelta(days=179), 2100000))
        self.assertIsNone(item.valid_until)
        self.assertEqual(item.pt_window.remaining, 180)
        custom = Plan.objects.create(name='PT 4', category='pt', days=120, price_paise=1600000)
        self.assertNotIn(custom, Plan.for_sale())
        with self.assertRaisesRegex(ValueError, '12 month PT'):
            purchase(self.owner, self.member, self.sale(custom))

    def test_retired_locker_renewal(self):
        annual = Plan.objects.get(name='Locker 12M')
        previous = purchase(self.owner, self.member, self.sale(annual, locker_number='A1'))
        update_rates(self.owner)
        page = self.client.get(f'/members/{self.member.pk}/renew/{previous.pk}/')
        self.assertNotContains(page, 'Locker 12M')
        self.assertContains(page, 'Locker · 4 Months')
        self.assertIsNone(page.context['form'].initial['price'])
        locker = Plan.objects.get(category='locker', days=120)
        start = previous.end + timedelta(days=1)
        new = purchase(self.owner, self.member, self.sale(locker, start=start, locker_number='A1'), previous)
        self.assertEqual((new.price_paise, new.end), (100000, start + timedelta(days=119)))
