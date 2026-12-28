import json
from django.http import Http404, JsonResponse
from .custom_foods import custom_catalogue
from .diet_storage import MEALS, validate_state
from django.urls import reverse
from django.views.decorators.http import require_GET, require_http_methods
from .views import allowed, page
from .models import DietPlan, Member, WhatsAppWording
from django.db.models import Q
from django.core.paginator import Paginator
from django.shortcuts import get_object_or_404
from django.core.exceptions import PermissionDenied
from django.utils import timezone
from django.views.decorators.csrf import ensure_csrf_cookie


def member_roster(request, spt):
    rows = Member.objects.filter(Member.registered,archived=False)
    if spt:
        return rows.filter(section='spt')
    if not request.user.has_perm('gym.open_spt_food'):
        return rows.filter(section='normal')
    return rows


def selected_member(request, roster):
    plan = request.GET.get('plan')
    key = request.GET.get('member')
    if plan:
        if not plan.isascii() or not plan.isdigit() or len(plan) > 18:
            raise Http404
        return get_object_or_404(roster, pk=get_object_or_404(DietPlan, pk=int(plan)).member_id)
    if key:
        if not key.isascii() or not key.isdigit() or len(key) > 18:
            raise Http404
        return get_object_or_404(roster, pk=int(key))
    return None


@allowed()
@require_GET
def diet_plan(request, spt=False):
    if not request.user.has_perm('gym.open_spt_food' if spt else 'gym.view_dietplan'):
        raise PermissionDenied
    selected = None
    picker = {}
    if not spt:
        roster = member_roster(request, False)
        selected = selected_member(request, roster)
        query = request.GET.get('q', '').strip()
        section = request.GET.get('section', '')
        allow_spt = request.user.has_perm('gym.open_spt_food')
        results = None
        per_page = 50 if request.GET.get('per_page') == '50' else 25
        if not selected:
            if section in ('normal', 'spt'):
                roster = roster.filter(section=section)
            if query:
                roster = roster.filter(Q(name__icontains=query) | Q(phone__icontains=query) |
                                       Q(member_number__icontains=query))
            results = Paginator(roster.order_by('-created_at', '-pk'), per_page).get_page(request.GET.get('page'))
        picker = dict(per_page=per_page, selected=selected, results=results, query=query, section=section, allow_spt=allow_spt)
    if spt or selected:
        roster = member_roster(request, True) if spt else roster.filter(pk=selected.pk)
        picker.update(custom_foods=custom_catalogue(), diet_members=studio_members(roster), fixed_member=not spt)
    response = page(request, 'diet_plan.html', 'Food for SPT' if spt else 'Diet plan', spt=spt, **picker)
    response['Cache-Control'] = 'private, no-store'
    return response


def studio_members(roster):
    today = timezone.localdate()
    members = [{
        'name': m.name, 'initials': ''.join(p[0] for p in m.name.split()[:2]),
        'id': str(m.member_number), 'key': str(m.pk),
        'section': m.get_section_display(), 'weight': float(m.weight_kg) if m.weight_kg is not None else None,
        'sex': m.gender,
        'age': today.year - m.dob.year - ((today.month, today.day) < (m.dob.month, m.dob.day)) if m.dob else None,
    } for m in roster.order_by('name', 'pk')]
    return members


GENERAL_PLANS = {
    'diet_lean': 'Lean diet',
    'diet_bulk': 'Bulk diet',
    'diet_loss': 'Fat loss diet',
    'diet_balance': 'Balanced diet',
}


def saved_week(key):
    data = WhatsAppWording.objects.filter(kind=key.replace('diet_', 'week_')).values_list('message', flat=True).first()
    return json.loads(data) if data else {}


def general_overview(state, foods):
    units = {'kcal':'kcal', 'protein':'g', 'carbs':'g', 'fat':'g', 'fibre':'g', 'water':'L'}
    targets = [f"{key.title()} {value:g} {units[key]}" for key, value in state['targets'].items() if value]
    lines = ['Daily targets · ' + ' · '.join(targets), ''] if targets else []
    for index, day in enumerate(state['week'], 1):
        entries = [row for meal in MEALS for row in day[meal]]
        known = all(foods[row['id']]['kcal'] is not None for row in entries)
        kcal = sum((foods[row['id']]['kcal'] or 0) * row['grams'] / 100 for row in entries)
        lines.append(f"Day {index} · {kcal:.0f} kcal" if known else f"Day {index} · Energy not fully reported")
        for meal in MEALS:
            portions = [f"{foods[r['id']]['name']} ({r['grams']:g} g)" for r in day[meal]]
            lines.append(meal + ': ' + (', '.join(portions) or 'Not planned'))
        lines.append('')
    if state['notes']:
        lines.append(state['notes'])
    return '\n'.join(lines).strip()


@allowed(admin=True)
@require_GET
def general_diets(request):
    key = request.GET.get('plan', 'diet_lean')
    if key not in GENERAL_PLANS:
        raise Http404
    title = GENERAL_PLANS[key]
    saved = saved_week(key)
    previous = WhatsAppWording.objects.filter(kind=key).values_list('message', flat=True).first()
    return page(request, 'general_diets.html', 'General diet plans', overview=saved["overview"] if saved else previous,
                plans=GENERAL_PLANS.items(), selected=key, plan_title=title)


@allowed(admin=True)
@require_http_methods(['GET', 'POST'])
@ensure_csrf_cookie
def general_editor(request, key):
    if key not in GENERAL_PLANS:
        raise Http404
    overview_url = reverse('general_diets') + '?plan=' + key
    if request.method == 'POST':
        try:
            if len(request.body) > 250000:
                raise ValueError
            state, foods = validate_state(json.loads(request.body), general=True)
            if not foods:
                raise ValueError
        except (ValueError, KeyError, TypeError, OverflowError, AttributeError):
            return JsonResponse({'error': 'Check the week, targets and food portions. Choose at least one food.'}, status=400)
        payload = {'state': state, 'overview': general_overview(state, foods)}
        WhatsAppWording.objects.update_or_create(kind=key.replace('diet_', 'week_'), defaults={'message': json.dumps(payload)})
        return JsonResponse({'url':overview_url})
    saved = saved_week(key)
    previous = WhatsAppWording.objects.filter(kind=key).values_list('message', flat=True).first()
    return page(request,'diet_studio.html',GENERAL_PLANS[key],general_title=GENERAL_PLANS[key],overview_url=overview_url,
                general_data={'state':saved["state"] if saved else None,
                              'notes':previous or '', 'goal':{'diet_bulk':'Weight gain','diet_loss':'Weight loss'}.get(key,'Maintain weight')},
                custom_foods=custom_catalogue(), diet_members=[])
