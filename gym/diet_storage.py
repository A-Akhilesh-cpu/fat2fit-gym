"""Validated, immutable diet versions. Never send a message from these endpoints."""
import json
import math
import uuid
from datetime import date
from pathlib import Path
from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import transaction
from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.views.decorators.http import require_GET, require_POST
from .models import Member, DietPlan
from .services import audit
from .views import allowed, page

MEALS = ['Breakfast', 'Lunch', 'Snack', 'Dinner']


def validate_state(raw, *, general=False):
    if not isinstance(raw, dict):
        raise ValueError('Invalid plan.')
    def number(value, lower, upper):
        if isinstance(value, bool) or not isinstance(value, (float,int)) or not math.isfinite(value) or not lower <= value <= upper:
            raise ValueError('Check the weight, targets and food quantities.')
        return value
    def text(key, maximum):
        value = raw.get(key, '')
        if not isinstance(value, str) or len(value)>maximum:
            raise ValueError('A text field is too long or invalid.')
        return value
    start = date.fromisoformat(raw['start'])
    if not 1900 <= start.year <= 2100:
        raise ValueError('Choose a valid week start date.')
    state = {'start':start.isoformat(),
        'allergies':text('allergies',1000), 'notes':text('notes',3000)}
    if not general:
        state['memberKey'] = str(int(raw['memberKey']))
        state['weight'] = number(raw['weight'],30,250)
    for key, options in [('diet',['all','veg','egg','vegan']),('goal',['Weight loss','Maintain weight','Weight gain']),('activity',['Light','Moderate','High'])]:
        if raw.get(key) not in options:
            raise ValueError('Choose a valid goal, activity and food preference.')
        state[key] = raw[key]
    state['targets'] = {key:number(raw['targets'][key],0,maximum) for key,maximum in
        [('kcal',20000),('protein',2000),('carbs',5000),('fat',2000),('fibre',500),('water',30)]}
    if type(raw.get('approved',False)) is not bool:
        raise ValueError('Invalid approval status.')
    state['approved'] = raw.get('approved',False)
    catalogue = {f['id']:f for f in json.loads((Path(settings.BASE_DIR)/'static/diet-preview/foods.json').read_text(encoding='utf-8'))}
    from .custom_foods import custom_catalogue
    catalogue.update((food['id'], food) for food in custom_catalogue())
    week = raw['week']
    if not isinstance(week,list) or len(week)!=7:
        raise ValueError('A plan must contain seven days.')
    state['week'] = []
    snapshot = {}
    for day in week:
        if not isinstance(day,dict) or set(day)!=set(MEALS):
            raise ValueError('Invalid meal structure.')
        cleaned = {}
        for meal in MEALS:
            if not isinstance(day[meal],list) or len(day[meal])>100:
                raise ValueError('Too many foods in one meal.')
            rows = []
            seen = set()
            for row in day[meal]:
                food = catalogue.get(row['id'])
                if not food or food['id'] in seen:
                    raise ValueError('Unknown or repeated food. Review your meal.')
                if food.get('disabled') or food.get('status') == 'pending':
                    raise ValueError('Remove foods awaiting verification.')
                unit = row.get('unit','g')
                if unit != 'g' and unit not in food.get('units',{}):
                    raise ValueError('Invalid food serving unit.')
                rows.append({'id':food['id'],'grams':number(row['grams'],0.1,1000),'unit':unit})
                seen.add(food['id'])
                snapshot[food['id']] = food
            cleaned[meal] = rows
        if state['approved'] and not any(cleaned.values()):
            raise ValueError('Complete all seven days before approval.')
        state['week'].append(cleaned)
    if state['approved'] and not all(state['targets'].values()):
        raise ValueError('Review positive daily targets before approval.')
    state['catalogueVersion'] = 'sources-2026-11-01'
    return state, snapshot


def check_section(user, section):
    if not user.has_perm('gym.open_spt_food' if section == 'spt' else 'gym.view_dietplan'):
        raise PermissionDenied


@allowed()
@require_POST
def save_plan(request):
    if len(request.body)>250000:
        return JsonResponse({'error':'Plan is too large.'},status=400)
    try:
        payload = json.loads(request.body)
        if isinstance(payload.get('state'),dict) and payload['state'].get('approved') and not request.user.is_superuser:
            raise PermissionDenied
        key = uuid.UUID(payload['request_key'])
        state, snapshot = validate_state(payload['state'])
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
        return JsonResponse({'error':'Check the plan: valid member, dates, targets and food portions are required.'},status=400)
    if state['approved'] and not request.user.is_superuser:
        raise PermissionDenied
    member = get_object_or_404(Member,pk=int(state['memberKey']),archived=False)
    check_section(request.user, member.section)
    with transaction.atomic():
        saved, created = DietPlan.objects.get_or_create(request_key=key, defaults={
            'member':member,'start':state['start'],'state':state,'food_snapshot':snapshot,
            'member_name':member.name,'approved':state['approved'],'created_by':request.user})
        if not created and (saved.created_by_id!=request.user.pk or saved.state!=state):
            return JsonResponse({'error':'This save key was already used for a different plan. Try a new save.'},status=409)
        if created:
            audit(request.user,'diet.approved' if saved.approved else 'diet.draft_saved',saved,{'member_id':member.pk,'start':state['start']})
    result = {'id':saved.pk,'approved':saved.approved}
    if saved.approved:
        from .models import GymProfile
        from .templatetags.gym_tags import diet_whatsapp
        saved.refresh_from_db()
        result['contact'] = diet_whatsapp({'request': request, 'gym_config': GymProfile.details()}, saved)
    return JsonResponse(result,status=201 if created else 200)


@allowed()
@require_POST
def download_plan(request):
    from django.http import HttpResponse
    from .diet_pdf import weekly_pdf
    from .models import GymProfile
    if len(request.body) > 250000:
        return JsonResponse({'error': 'Plan is too large.'}, status=400)
    try:
        data = json.loads(request.body)
        if 'id' in data:
            plan = get_object_or_404(DietPlan, pk=int(data['id']))
            check_section(request.user, plan.member.section)
        else:
            state, foods = validate_state(dict(data['state'], approved=False))
            member = get_object_or_404(Member, pk=int(state['memberKey']), archived=False)
            check_section(request.user, member.section)
            plan = DietPlan(member=member, member_name=member.name, state=state, food_snapshot=foods,
                            start=date.fromisoformat(state['start']), approved=False)
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
        return JsonResponse({'error':'Check the plan and portions before downloading.'},status=400)
    response = HttpResponse(weekly_pdf(plan, GymProfile.details()['name']), content_type='application/pdf')
    response['Content-Disposition'] = f'attachment; filename="Diet-{plan.start}.pdf"'
    response['Cache-Control'] = 'private, no-store'
    return response


@allowed()
@require_GET
def saved_plan(request, pk):
    saved = get_object_or_404(DietPlan,pk=pk)
    check_section(request.user, saved.member.section)
    response = JsonResponse({'id':saved.pk,'state':saved.state})
    response['Cache-Control'] = 'private, no-store'
    return response


@allowed()
@require_GET
def plan_history(request):
    plans = DietPlan.objects.select_related('member','created_by').order_by('-created_at','-pk')
    spt_only = request.GET.get('section') == 'spt' or not request.user.has_perm('gym.view_dietplan')
    check_section(request.user, 'spt' if spt_only else 'normal')
    if not request.user.has_perm('gym.open_spt_food'):
        plans = plans.filter(member__section='normal')
    if spt_only:
        plans=plans.filter(member__section='spt')
    member = None
    if request.GET.get('member'):
        try:
            member = get_object_or_404(Member,pk=int(request.GET['member']))
        except (ValueError,OverflowError):
            return JsonResponse({'error':'Invalid member.'},status=400)
        check_section(request.user, member.section)
        plans = plans.filter(member=member)
    response = page(request,'diet_history.html','Diet plan history', member=member,spt=spt_only,
        plans=Paginator(plans,20).get_page(request.GET.get('page')))
    response['Cache-Control'] = 'private, no-store'
    return response


def plan_days(saved):
    days = []
    for index,day in enumerate(saved.state['week']):
        days.append({'number':index+1,'meals':[{'name':meal,'foods':[
            {'name':saved.food_snapshot[row['id']]['name'],'detail':saved.food_snapshot[row['id']]['detail'],'grams':row['grams']}
            for row in day[meal]]} for meal in MEALS]})
    return days


@allowed()
@require_GET
def plan_detail(request, pk):
    saved = get_object_or_404(DietPlan.objects.select_related('member','created_by'),pk=pk)
    check_section(request.user, saved.member.section)
    days = plan_days(saved)
    response = page(request,'diet_saved.html','Saved diet plan',saved=saved,days=days)
    response['Cache-Control'] = 'private, no-store'
    return response
