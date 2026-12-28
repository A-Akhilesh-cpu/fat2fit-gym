"""Actionable gaps in current records. Each rule returns one row per repair target."""
from django.conf import settings
from django import forms
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect
from django.core.paginator import Paginator
from django.db.models import Exists, F, OuterRef, Q, Sum, Value
from django.urls import reverse

from .models import BiometricMapping, Member, Membership
from .views import allowed, page, form_page, photo_form
from .services import audit


def rules(user):
    sections = []
    if user.has_perm('gym.view_member'):
        sections.append('normal')
    if user.has_perm('gym.view_sptvisit'):
        sections.append('spt')
    if not sections:
        return
    members = Member.objects.filter(Member.registered, archived=False, section__in=sections)
    plans = Membership.objects.filter(member_id__in=members.values('pk'))
    if 'spt' not in sections:
        plans = plans.exclude(category='spt')

    missing_date = plans.filter(due_date=None, price_paise__gt=0).annotate(
        collected=Sum('payments__amount_paise', default=0)).filter(price_paise__gt=F('collected'))
    yield 'promise', 'Important', 'Balance promised date missing', missing_date

    if user.has_perm('gym.assign_pt_trainer'):
        coached = Q(category__in=['pt','spt']) | Q(category='fitness', includes_pt=True)
        yield 'trainer', 'Pending', 'Trainer not assigned', plans.filter(coached, trainer=None)
    linked = BiometricMapping.objects.filter(member_id=OuterRef('pk'),
                                              verification_punch__isnull=False).exclude(finger='')
    if settings.CLIENT_FINGERPRINTS_FROM is not None:
        yield 'finger', 'Pending', 'Fingerprint not verified', members.filter(~Exists(linked))
    yield 'blood', 'Optional', 'Blood group missing', members.filter(blood_group='')
    yield 'photo', 'Optional', 'Profile photo missing', members.filter(photo='')


class MissingBloodGroup(forms.Form):
    blood_group = Member._meta.get_field('blood_group').formfield(required=True)


@allowed()
@transaction.atomic
def complete(request, kind, pk):
    # Recheck access and the missing value before every write, including stale tabs.
    query = next((qs for code, _, _, qs in rules(request.user)
                  if code == kind and qs.model is Member), None)
    if query is None:
        from django.http import Http404
        raise Http404
    if request.method == 'POST':
        query = query.select_for_update()
    member = get_object_or_404(query, pk=pk)
    if kind == 'photo':
        return photo_form(request, member)
    if kind == 'finger':
        from .biometric import fingerprint_form
        return fingerprint_form(request, member, from_alert=True)
    form = MissingBloodGroup(request.POST if request.method == 'POST' else None)
    if form.is_valid():
        member.blood_group = form.cleaned_data['blood_group']
        member.save(update_fields=['blood_group'])
        audit(request.user, 'member.updated', member, {'fields':['blood_group']})
        return redirect('record_alerts')
    return form_page(request, form, 'Add blood group', member=member, submit='Save blood group')


def edit_link(kind, member, target, section, user):
    if kind == 'promise':
        profile = 'spt_member' if section == 'spt' else 'member'
        return reverse(profile, args=[member]) + f'#promise-{target}'
    if kind == 'trainer':
        return reverse('pt_assign', args=[target])
    if not user.is_superuser:
        return reverse('complete_alert', args=[kind,member])
    if kind == 'blood':
        return reverse('member_edit', args=[member]) + '#id_blood_group'
    return reverse({'photo':'member_photo', 'finger':'fingerprint'}[kind], args=[member])


def get_rules(request):
    if not hasattr(request, '_record_rules'):
        request._record_rules = list(rules(request.user))
    return request._record_rules


def combined(entries):
    queries = []
    for rank, (kind, level, title, qs) in enumerate(entries):
        package = qs.model is Membership
        prefix = 'member__' if package else ''
        queries.append(qs.order_by().values(
            priority=Value(rank), kind=Value(kind), person=F(prefix+'id'),
            number=F(prefix+'member_number'), display_name=F(prefix+'name'),
            area=F(prefix+'section'), target=F('pk'),
            package_name=F('plan_name') if package else Value(''),
            begins=F('start') if package else Value(None, output_field=Membership._meta.get_field('start'))))
    return queries[0].union(*queries[1:], all=True).order_by('priority','display_name','person','target')


def count(request):
    if not hasattr(request, '_record_count'):
        entries = get_rules(request)
        request._record_count = combined(entries).count() if entries else 0
    return request._record_count


def panel(request, compact=False):
    entries = get_rules(request)
    choices = {kind:(level,title) for kind,level,title,qs in entries}
    category = request.GET.get('issue', '')
    query = request.GET.get('find', '').strip()[:100]
    filtered = []
    for kind, level, title, qs in entries:
        if category in choices and kind != category:
            continue
        if query:
            prefix = 'member__' if qs.model is Membership else ''
            match = Q(**{prefix+'name__icontains':query}) | Q(**{prefix+'phone__icontains':query})
            number = query.lstrip('#')
            if number.isdecimal() and len(number) <= 10:
                match |= Q(**{prefix+'member_number':int(number)})
            qs = qs.filter(match)
        filtered.append((kind, level, title, qs))
    pages = Paginator(combined(filtered) if filtered else [], 8 if compact else 25)
    current = pages.get_page(request.GET.get('alerts_page'))
    if not query and not category:
        request._record_count = pages.count
    for row in current:
        row['level'], row['title'] = choices[row['kind']]
        row['url'] = edit_link(row['kind'], row['person'], row['target'], row['area'], request.user)
    params = request.GET.copy()
    params.pop('alerts_page', None)
    return dict(items=current, total=count(request), choices=choices, category=category,
                query=query, params=params.urlencode(), compact=compact)


@allowed()
def alerts(request):
    return page(request, 'record_alerts.html', 'Alerts', alerts=panel(request))
