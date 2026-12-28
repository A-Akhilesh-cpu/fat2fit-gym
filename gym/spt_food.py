from datetime import date, timedelta
import json
import math
import re
from urllib.parse import quote
from .member_documents import document_url
from .templatetags.gym_tags import whatsapp_draft
from urllib.parse import urlencode

from django.conf import settings
from django.core.paginator import Paginator
from django.db.models import Q
from django.db import transaction
from django.http import HttpResponseBadRequest, JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST, require_http_methods

from .diet_views import diet_plan
from .models import GymProfile
from .models import DietPlan, FoodDrop, FoodWeek, GymRecipe, Member
from .services import audit
from .views import allowed, page


MEALS = ('Breakfast','Lunch','Snacks','Dinner')
UNITS = ('g','ml','piece','cup','serving','tbsp','tsp')
PREFERENCES = ('Not specified','Vegetarian','Non-vegetarian','Vegan')
STATUS = {'pending':'Confirmed','started':'Started','ongoing':'Out for delivery','delivered':'Delivered','skipped':'Skipped'}


def blank_days():
    return [dict(preference='', meals={m:dict(items=[], deliver=False) for m in MEALS}) for _ in range(7)]


def short(value, limit):
    if not isinstance(value,str) or len(value.strip()) > limit:
        raise ValueError('A text field exceeds the allowed length.')
    return value.strip()


def number(value, maximum):
    if isinstance(value,bool):
        raise ValueError('Check the portion and calories.')
    value = float(value)
    if not math.isfinite(value) or not 0 <= value <= maximum:
        raise ValueError('Check the portion and calories.')
    return value


def clean_days(raw):
    if not isinstance(raw,list) or len(raw)!=7:
        raise ValueError('Choose a seven-day plan.')
    result = blank_days()
    recipes = []
    for day, source in zip(result, raw):
        day['preference'] = short(source['preference'],100)
        for meal in MEALS:
            block = source['meals'][meal]
            items = block['items']
            if not isinstance(items,list) or len(items)>20 or not isinstance(block['deliver'],bool):
                raise ValueError('Check the items in each meal.')
            for row in items:
                name = short(row['name'],100)
                unit = row['unit']
                qty = number(row['qty'],100000)
                if not name or unit not in UNITS or qty <= 0:
                    raise ValueError(f'Enter a dish name and positive portion for {meal}.')
                kcal = None if row['kcal'] in (None,'') else number(row['kcal'],100000)
                item = dict(name=name, qty=qty, unit=unit, kcal=kcal)
                day['meals'][meal]['items'].append(item)
                if row.get('recipe') is True:
                    if kcal is None:
                        raise ValueError('Enter calories before saving a gym recipe.')
                    recipes.append(item)
            if block['deliver'] and not items:
                raise ValueError(f'Add at least one item to the {meal} delivery.')
            day['meals'][meal]['deliver'] = block['deliver']
    return result,recipes


def meal_line(name, meal):
    return name + ': ' + ', '.join(f"{i['name']} ({i['qty']:g} {i['unit']})" for i in meal['items'])


def weekly_message(week):
    lines = [f"Hi {week.member.name}, here is your weekly meal plan."]
    for offset,day in enumerate(week.days):
        meals = [meal_line(m,block) + (' · Gym delivers' if block['deliver'] else '')
                 for m,block in day['meals'].items() if block['items']]
        if meals:
            lines += ['', (week.start+timedelta(days=offset)).strftime('%a, %d %b'), *meals]
    lines += ['', 'For meal or delivery changes, contact the gym owner' + (f' at {week.contact}.' if week.contact else '.')]
    return '\n'.join(lines)


def share_options(request, week, drop=None):
    member = week.member
    plan = weekly_message(week)
    subject = 'Weekly meal plan'
    intro = ''
    if drop:
        if drop.status == 'skipped':
            return {}
        subject = STATUS[drop.status]
        intro = f"Hi {member.name}, your meal delivery for {drop.day:%d %b} "
        if drop.status == 'delivered':
            intro += "is complete. Thank you for receiving your meals!"
        else:
            intro += {'pending':'is confirmed.', 'started':'has started.', 'ongoing':'is on its way.'}[drop.status]
            if drop.agent_phone:
                intro += (f"\nDelivery agent: {drop.agent_name}\nCall +{drop.agent_phone} for an update"
                          f" or WhatsApp https://wa.me/{drop.agent_phone}")
            intro += '\n\n' + drop.items
        if drop.status != 'started':
            plan = ''
    message = '\n\n'.join(filter(None, (intro, plan)))
    if len(quote(message)) > 1550:
        url = document_url(request, 'meals', f'{week.pk}-{week.revision}')
        message = (intro.split('\n\n')[0] or f'Hi {member.name},') + '\nWeekly meal plan: ' + url
    return dict(wa='' if member.no_whatsapp else whatsapp_draft(member.phone, message),
                email=('mailto:' + quote(member.email, safe='@') + '?' +
                       urlencode(dict(subject=subject,body=message),quote_via=quote)) if member.email else '',
                message=message)


@allowed('open_spt_food')
@require_GET
def home(request):
    if request.GET.get('member') and not request.GET.get('plan'):
        return redirect(reverse('food_week') + '?' + request.GET.urlencode())
    if request.GET.get('plan'):
        return diet_plan(request,spt=True)
    try:
        day = date.fromisoformat(request.GET.get('day') or timezone.localdate().isoformat())
    except ValueError:
        return HttpResponseBadRequest('Invalid delivery date.')
    drops=list(FoodDrop.objects.filter(day=day).select_related('week__member').order_by('week__member__name','pk'))
    totals=[(label,sum(d.status==key for d in drops)) for key,label in STATUS.items()]
    for d in drops:
        d.label=STATUS[d.status]
        d.share = share_options(request, d.week, d)
    return page(request,'spt_food_home.html','Food for SPT',day=day,drops=drops,totals=totals,
                weeks=FoodWeek.objects.select_related('member').order_by('-start','member__name')[:40])


@allowed('open_spt_food')
@require_POST
def update_drop(request,pk):
    with transaction.atomic():
        drop=get_object_or_404(FoodDrop.objects.select_for_update(),pk=pk)
        target=request.POST.get('status')
        if target!=drop.status:
            if target not in {'pending':('started','skipped'),'started':('ongoing',),'ongoing':('delivered',)}.get(drop.status,()):
                return HttpResponseBadRequest('Delivery status changed. Refresh the delivery list.')
            if target=='started':
                name=' '.join(request.POST.get('agent_name','').split())
                number=re.sub(r'[ ()-]', '', request.POST.get('agent_phone',''))
                if not 0<len(name)<=80 or not re.fullmatch(r'(?:\+?91)?[6-9][0-9]{9}',number):
                    return HttpResponseBadRequest('Enter the delivery agent name and valid Indian mobile number.')
                drop.agent_name=name
                drop.agent_phone='91'+number[-10:]
            if target=='skipped':
                drop.reason=request.POST.get('reason','').strip()
                if not 0<len(drop.reason)<=200:
                    return HttpResponseBadRequest('Enter a skip reason (up to 200 characters).')
            drop.status=target
            drop.save()
            audit(request.user,'food.delivery_'+target,drop)
    return redirect(reverse('spt_food')+'?'+urlencode({'day':drop.day})+f'#drop-{drop.pk}')


@allowed('open_spt_food')
@require_http_methods(['GET','POST'])
def planner(request):
    roster=Member.objects.filter(Member.registered,section='spt',archived=False)
    today=timezone.localdate()
    try:
        selected=date.fromisoformat(request.GET.get('week') or today.isoformat())
        start=selected-timedelta(days=selected.weekday())
        end=start+timedelta(days=6)
    except (ValueError,OverflowError):
        return HttpResponseBadRequest('Invalid week.')
    member=get_object_or_404(roster,pk=request.GET['member']) if request.GET.get('member','').isdigit() else None
    if request.method=='POST':
        if not member:
            return JsonResponse({'error':'Select an SPT member.'},status=400)
        try:
            if len(request.body)>400000:
                raise ValueError('Plan is too large.')
            body=json.loads(request.body)
            days,recipes=clean_days(body['days'])
            pref=body['preference']
            if pref not in PREFERENCES or body['action'] not in ('draft','confirm'):
                raise ValueError('Choose a preference and save action.')
            confirm=body['action']=='confirm'
            address,allergies,contact=[short(body[k],n) for k,n in [('address',400),('allergies',300),('contact',40)]]
            if confirm and not 7 <= sum(c.isdigit() for c in contact) <= 15:
                raise ValueError('Enter the gym owner’s contact number for meal changes.')
            if confirm and not any(b['items'] for d in days for b in d['meals'].values()):
                raise ValueError('Add a meal before confirming.')
            if confirm and not address and any(b['deliver'] for d in days for b in d['meals'].values()):
                raise ValueError('Enter the delivery address before confirming.')
            with transaction.atomic():
                member=get_object_or_404(roster.select_for_update(),pk=member.pk)
                week,_=FoodWeek.objects.get_or_create(member=member,start=start)
                if body['revision']!=week.revision:
                    return JsonResponse({'error':'This plan was updated elsewhere. Reload before saving.'},status=409)
                if week.confirmed and not confirm:
                    raise ValueError('Use Confirm changes for a confirmed plan.')
                existing={d.day:d for d in week.drops.select_for_update()}
                for offset,day in enumerate(days):
                    date_key=start+timedelta(days=offset)
                    drop=existing.get(date_key)
                    lines='\n'.join(meal_line(m,b) for m,b in day['meals'].items() if b['deliver'])
                    if drop and (drop.status!='pending' or date_key<today):
                        if lines!=drop.items:
                            raise ValueError(f'Delivery for {date_key} is already locked.')
                        continue
                    if confirm and lines and date_key>=today:
                        FoodDrop.objects.update_or_create(week=week,day=date_key,defaults=dict(items=lines,address=address))
                    elif drop:
                        drop.delete()
                week.days,week.preference,week.address,week.allergies,week.contact=days,pref,address,allergies,contact
                week.confirmed=confirm
                week.revision+=1
                week.save()
                for r in recipes:
                    GymRecipe.objects.update_or_create(key=r['name'].lower(),unit=r['unit'],defaults=dict(
                        name=r['name'],quantity=r['qty'],kcal=r['kcal']))
                audit(request.user,'food.week_confirmed' if confirm else 'food.week_saved',week)
            return JsonResponse({'revision':week.revision,'confirmed':confirm,'preview':weekly_message(week) if confirm else '',
                                 'share':share_options(request,week) if confirm else {}})
        except (KeyError,TypeError,ValueError,OverflowError) as exc:
            return JsonResponse({'error':str(exc) if isinstance(exc,ValueError) else 'Check the meal details.'},status=400)
    if member is None:
        query = request.GET.get('q', '').strip()
        if query:
            matches = Q(name__icontains=query) | Q(phone__icontains=query)
            number = query.lstrip('#')
            if number.isascii() and number.isdigit() and len(number) <= 10:
                matches |= Q(member_number=int(number))
            roster = roster.filter(matches)
        results = Paginator(roster.order_by('name', 'pk'), 12).get_page(request.GET.get('page'))
        return page(request, 'spt_food_planner.html', 'Assign weekly plan',
                    results=results, query=query, start=start)
    week=FoodWeek.objects.filter(member=member,start=start).first()
    previous=FoodWeek.objects.filter(member=member,start=start-timedelta(days=7)).first() if member and start.toordinal()>7 else None
    last=week or (FoodWeek.objects.filter(member=member,start__lt=start).order_by('-start').first() if member else None)
    prior_state = {}
    if member and not last:
        saved = DietPlan.objects.filter(member=member,approved=True).order_by('-created_at').first()
        prior_state = saved.state if saved else {}
    preference = last.preference if last else {'veg':'Vegetarian','vegan':'Vegan'}.get(prior_state.get('diet'),'Not specified')
    allergies = last.allergies if last else prior_state.get('allergies','')
    return page(request,'spt_food_planner.html','Weekly meal plan',member=member,
        start=start,end=end,week=week,preferences=PREFERENCES,preference=preference,allergies=allergies,
        address=last.address if last else member.location if member else '',
        contact=last.contact if last else GymProfile.details().get('whatsapp',''),
        share=share_options(request,week) if week and week.confirmed else {},
        initial=week.days if week else blank_days(),previous=previous.days if previous else None,
        recipes=list(GymRecipe.objects.values('name','quantity','unit','kcal')),preview=weekly_message(week) if week and week.confirmed else '')
