"""Apply the approved catalogue once, without a migration or a startup write."""
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from gym.models import Plan
from gym.services import audit, edit_snapshot


RATES = {
    'GT': {1: 2500, 2: 4000, 3: 5000, 6: 7000, 12: 12000},
    'PT': {1: 4000, 2: 8000, 3: 12000, 6: 21000, 12: 36000},
    'GT + PT': {1: 6000, 2: 12000, 3: 18000, 6: 28000, 12: 55000},
    'Locker': {1: 300, 2: 500, 3: 800, 4: 1000, 6: 1500},
}


def names(kind, months):
    duration = f"{months} Month{'s' if months != 1 else ''}"
    label = f'{kind} · {duration}'
    # Legacy conversions look up the original fitness names.
    if kind == 'GT':
        return [f'General {months}M', label]
    if kind == 'GT + PT':
        return [f'Gym with PT {months}M', label, f'PT + GT · {duration}']
    if kind == 'PT' and months == 1:
        return [label, 'PT', 'PT 1M']
    return [label, f'{kind} {months}M']


@transaction.atomic
def update_rates(owner):
    existing = {p.name: p for p in Plan.objects.select_for_update().order_by('pk')}
    changes = []

    def save(plan, values):
        if plan.pk and all(getattr(plan, k) == v for k, v in values.items()):
            return
        before = edit_snapshot(plan) if plan.pk else None
        for key, value in values.items():
            setattr(plan, key, value)
        plan.save()
        audit(owner, 'plan.updated' if before else 'plan.created', plan, {
            'reason': 'Updated membership rate card', 'before': before,
            'after': edit_snapshot(plan),
        })
        changes.append(plan.name)

    for kind, prices in RATES.items():
        category = {'PT': 'pt', 'Locker': 'locker'}.get(kind, 'fitness')
        for months, rupees in prices.items():
            aliases = names(kind, months)
            matches = [existing[n] for n in aliases if n in existing]
            if len(matches) > 1:
                raise CommandError(f'Duplicate plans for {kind} {months}M. Review the catalogue.')
            plan = matches[0] if matches else Plan()
            if plan.pk and (plan.category != category or plan.days != months * 30 or
                            (category == 'fitness' and plan.includes_pt != (kind == 'GT + PT'))):
                raise CommandError(f'Unexpected plan details for {plan.name}.')
            save(plan, dict(name=aliases[0], category=category, days=months * 30,
                            includes_pt=kind == 'GT + PT', price_paise=rupees * 100,
                            available=True, session_limit=0))
    for alias in names('Locker', 12):
        if alias in existing and existing[alias].category == 'locker':
            save(existing[alias], {'available': False})
    return changes


class Command(BaseCommand):
    help = 'Preview the new GT, PT, GT + PT and Locker prices. Pass --apply to save.'

    def add_arguments(self, parser):
        parser.add_argument('--owner', required=True)
        parser.add_argument('--apply', action='store_true')

    @transaction.atomic
    def handle(self, *args, **options):
        owner = get_user_model().objects.filter(
            username=options['owner'], is_active=True, is_superuser=True,
        ).first()
        if not owner:
            raise CommandError('An active owner account is required.')
        changes = update_rates(owner)
        if not options['apply']:
            transaction.set_rollback(True)
        mode = 'Updated' if options['apply'] else 'Preview only'
        self.stdout.write(f'{mode} — {len(changes)} plans')
