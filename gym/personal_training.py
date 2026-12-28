from django import forms
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Sum
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect

from .forms import trainer_field
from .models import Membership, Trainer
from .services import audit
from .pt_validity import active_pt_by_member
from .views import allowed, page, form_page


class Assignment(forms.Form):
    trainer = trainer_field()
    original = forms.IntegerField(widget=forms.HiddenInput)


@allowed('assign_pt_trainer')
@transaction.atomic
def assign(request, pk):
    item = get_object_or_404(Membership.objects.select_for_update(), pk=pk)
    if item.member.section == 'normal' and not request.user.has_perm('gym.view_member'):
        raise PermissionDenied
    if (item.category == 'spt' or item.member.section == 'spt') and not request.user.has_perm('gym.view_sptvisit'):
        raise PermissionDenied
    if not item.is_coached:
        raise Http404
    form = Assignment(request.POST if request.method == 'POST' else None,
                      initial={'trainer': item.trainer_id, 'original': item.trainer_id or 0})
    if form.is_valid():
        if form.cleaned_data['original'] != (item.trainer_id or 0):
            form.add_error(None, 'Assignment changed. Reload to see the current trainer.')
        else:
            before = item.trainer_id
            item.trainer = form.cleaned_data['trainer']
            if before != item.trainer_id:
                item.save(update_fields=['trainer'])
                audit(request.user, 'membership.trainer_changed', item,
                      {'before': {'trainer': before}, 'after': {'trainer': item.trainer_id}})
            return redirect('member', item.member_id)
    return form_page(request, form, 'Assign personal trainer', member=item.member,
                     intro=f'{item.plan_name} · Current trainer: {item.trainer or "Unassigned"}',
                     submit='Save trainer')


def overview(detail=None, *, include_spt=True):
    groups = {}
    for trainer in Trainer.objects.order_by('-active', 'name', 'id'):
        groups[str(trainer.pk)] = dict(name=trainer.name, trainer=trainer, clients={})
    groups['general'] = dict(name='General / Receptionist', clients={})
    groups['unassigned'] = dict(name='Unassigned', clients={})
    if detail and detail not in groups:
        raise Http404
    # Keep expired balances in the follow-up list. The default manager excludes cancellations.
    packages = Membership.objects.filter(category__in=('fitness', 'pt', 'spt')).annotate(
        received=Sum('payments__amount_paise', default=0))
    if not include_spt:
        packages = packages.exclude(category='spt').exclude(member__section='spt')
    if detail:
        packages = packages.select_related('member').order_by('member__name', '-start', '-pk')
    else:
        packages = packages.only('member_id', 'category', 'includes_pt', 'trainer_id', 'price_paise', 'start', 'end', 'cancelled_at')
    active_pt = active_pt_by_member(packages)
    for item in packages:
        responsible = item if item.is_coached else active_pt.get(item.member_id)
        key = str(responsible.trainer_id or 'unassigned') if responsible else 'general'
        if detail and detail != key:
            continue
        clients = groups[key]['clients']
        client = clients.setdefault(item.member_id, dict(total=0, received=0, packages=[]))
        client['total'] += item.price_paise
        client['received'] += item.received
        if detail:
            client['member'] = item.member
            item.due = item.price_paise - item.received
            client['packages'].append(item)
    pending = set()
    rows = []
    for key, row in groups.items():
        clients = row['clients']
        row.update(key=key, count=len(clients), paid=0, partial=0, unpaid=0, total=0, received=0)
        for pk, client in clients.items():
            client['due'] = client['total'] - client['received']
            status = 'paid' if not client['due'] else ('partial' if client['received'] else 'unpaid')
            client['status'] = status
            row[status] += 1
            row['total'] += client['total']
            row['received'] += client['received']
            if client['due']:
                pending.add(pk)
        row.update(due=row['total']-row['received'], pending=row['partial']+row['unpaid'])
        if detail == key:
            return row
        if clients or key == 'general' or (row.get('trainer') and row['trainer'].active):
            rows.append(row)
    return dict(rows=rows, pending=len(pending), due=sum(r['due'] for r in rows))


@allowed('view_member')
@allowed('view_membership')
def roster(request, key=None):
    data = overview(key, include_spt=request.user.has_perm('gym.view_sptvisit'))
    if not key:
        return page(request, 'pt_roster.html', 'Personal Training', training=data)
    row = data
    status = request.GET.get('status', 'all')
    options = ['all', 'pending', 'paid', 'partial', 'unpaid']
    if status not in options:
        status = 'all'
    clients = [c for c in row['clients'].values() if status in ('all', c['status'])
               or (status == 'pending' and c['due'])]
    return page(request, 'pt_roster.html', row['name'], group=row, clients=clients,
                status=status, options=options)
