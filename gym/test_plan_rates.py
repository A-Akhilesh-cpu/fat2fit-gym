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

    def test_custom_combo_create_edit_and_purchase(self):
        page = self.client.get('/plans/new/')
        self.assertContains(page, '<option value="combo">PT + GT</option>', html=True)
        self.assertNotContains(page, 'Includes personal training')
        data = dict(name='Coaching with gym access', category='combo', days=45, price=7000)
        self.assertEqual(self.client.post('/plans/new/', data).status_code, 302)
        plan = Plan.objects.get(name=data['name'])
        self.assertEqual((plan.category, plan.includes_pt, plan.catalogue_group), ('fitness', True, 'combo'))
        sale = purchase(self.owner, self.member, self.sale(plan))
        self.assertTrue(sale.is_coached)
        self.assertEqual(sale.end, self.today + timedelta(days=44))
        url = f'/plans/{plan.pk}/edit/'
        edit = self.client.get(url).context['form']
        self.assertEqual(edit['category'].value(), 'combo')
        self.assertTrue(edit.fields['category'].disabled)
        result = self.client.post(url, dict(name=plan.name, days=45, price=7100, available='on',
                                            reason='New price', original=edit['original'].value()))
        self.assertEqual(result.status_code, 302)
        plan.refresh_from_db()
        sale.refresh_from_db()
        self.assertEqual((plan.catalogue_group, plan.price_paise, sale.price_paise), ('combo', 710000, 700000))

    def test_existing_combo_switch_to_fitness(self):
        plan = Plan.objects.get(name='Gym with PT 1M')
        url = f'/plans/{plan.pk}/edit/'
        form = self.client.get(url).context['form']
        self.assertEqual(form['category'].value(), 'combo')
        response = self.client.post(url, dict(category='fitness', name='Gym access', days=30,
                                    price=2500, reason='GT only', available='on',
                                    original=form['original'].value()))
        self.assertEqual(response.status_code, 302)
        plan.refresh_from_db()
        self.assertEqual((plan.catalogue_group, plan.includes_pt), ('gt', False))

    def test_legacy_placeholders_stay_hidden_after_grouping(self):
        for category in ('fitness', 'pt'):
            Plan.objects.create(name='Previous software · ' + category, category=category,
                                days=1, price_paise=0, available=False)
        self.assertNotContains(self.client.get('/plans/'), 'Previous software')
        self.assertEqual(Plan.objects.filter(name__startswith='Previous software').count(), 2)

    def test_section_add_uses_only_duration_and_rate(self):
        self.assertContains(self.client.get('/plans/'), '+ Add plan', count=6)
        for group, days, label, category, coached in [
            ('gt', 120, 'GT · 4 Months', 'fitness', False),
            ('combo', 45, 'GT + PT · 45 Days', 'fitness', True),
            ('pt', 60, 'PT · 2 Months', 'pt', False),
            ('strength', 15, 'Strength · 15 Days', 'fitness', False),
            ('locker', 120, 'Locker · 4 Months', 'locker', False),
            ('spt', 1, 'SPT · 40 sessions', 'spt', True),
        ]:
            with self.subTest(group=group):
                post = {group+'-price': '1500', group+'-name': 'wrong', group+'-category': 'other',
                        group+'-days': days, group+'-session_limit': 40, group+'-includes_pt': 'on'}
                url = '/plans/?add=' + group
                result = self.client.post(url, post)
                self.assertEqual(result.status_code, 302)
                saved = Plan.objects.get(name=label)
                self.assertEqual(result.url, '/plans/#plan-' + str(saved.pk))
                self.assertEqual((saved.catalogue_group, saved.days, saved.price_paise), (group, days, 150000))
                self.assertEqual((saved.category, saved.includes_pt), (category, coached))
                self.assertEqual(saved.session_limit, 40 if group == 'spt' else 0)
                duplicate = self.client.post(url, {**post, group+'-price': '1600'})
                self.assertContains(duplicate, 'This duration already exists')
                self.assertContains(duplicate, f'Edit {saved.display_name}')
                saved.refresh_from_db()
                self.assertEqual(saved.price_paise, 150000)

    def test_quick_plan_permissions_and_duration(self):
        from django.contrib.auth.models import Permission
        update_rates(self.owner)
        count = Plan.objects.count()
        result = self.client.post('/plans/?add=pt', {'pt-days': 120, 'pt-price': 4000})
        self.assertContains(result, 'Select a valid choice')
        self.assertContains(self.client.post('/plans/?add=gt', {'gt-days': 30, 'gt-price': 1}),
                            'Edit GT · 1 Month')
        self.assertEqual(self.client.post('/plans/?add=stopped', {}).status_code, 404)
        desk = get_user_model().objects.create_user('catalogue_staff')
        desk.user_permissions.add(Permission.objects.get(content_type__app_label='gym',codename='view_plan'))
        self.client.force_login(desk)
        self.assertNotContains(self.client.get('/plans/'), '+ Add plan')
        self.assertEqual(self.client.post('/plans/?add=gt', {'gt-days': 120, 'gt-price': 99}).status_code, 403)
        self.assertEqual(Plan.objects.count(), count)
