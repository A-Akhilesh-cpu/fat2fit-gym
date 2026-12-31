from datetime import timedelta
from django.core.exceptions import PermissionDenied
from django.core import signing
from django.db import transaction
from django.db.models import Count, F
from django.utils import timezone
from .models import Audit, Membership, Payment, Attendance, Plan
from .pt_validity import windows_for
from .domain import renewal_start, end_date, to_paise


def audit(actor, action, obj, detail=None):
    if obj._meta.model_name == 'member':
        detail = {**(detail or {}), 'member_number':obj.member_number, 'member_name':obj.name,
                  'old_client':bool(obj.legacy_status and not obj.converted_at)}
    Audit.objects.create(actor=actor, action=action, object_type=obj._meta.model_name, object_id=obj.pk, detail=detail or {})


def carry_old_packages(actor, member):
    """Import dated access only. No new sale, dues, receipt or SPT session allocation."""
    from datetime import datetime
    if member.legacy_status != 'Active' or not member.converted_at or member.archived or member.section != 'normal':
        return []
    if Membership.history.filter(member=member).exclude(category='locker').exists():
        return []
    today = timezone.localdate()
    data = member.legacy_data
    rows = data.get('reports', {}).get('Active Members', [])
    if not rows:
        rows = [{'START DATE':h.get('start'), 'END DATE':h.get('end'), 'MEMBERSHIP':h.get('plan')}
                for h in data.get('history', []) if str(h.get('status')).lower() == 'active']
    added = []
    seen = set()
    for row in rows:
        try:
            start, end = [datetime.strptime(row[k], '%d-%b-%Y').date() for k in ('START DATE','END DATE')]
        except (KeyError, TypeError, ValueError):
            continue
        name = (row.get('MEMBERSHIP') or 'Previous gym package').strip()
        identity = (name.lower(), start, end)
        if not start <= today <= end or identity in seen:
            continue
        seen.add(identity)
        label = name.upper()
        category = 'pt' if label.startswith('PERSONAL TRAINING') else 'fitness'
        combined = 'G.T' in label and 'P.T' in label
        plan = None
        if combined or label.startswith('FITNESS '):
            target = ('Gym with PT ' if combined else 'General ') + label.split()[-1]
            plan = Plan.objects.filter(category=category, name__iexact=target).first()
        if not plan:
            plan, _ = Plan.objects.get_or_create(name='Previous software · ' + category,
                defaults=dict(category=category, days=1, price_paise=0, available=False))
        sub = Membership.objects.create(member=member, plan=plan, plan_name=name[:100],
            category=category, includes_pt=combined, start=start, end=end,
            price_paise=0, catalogue_paise=0, created_by=actor, reason='legacy.carry_forward')
        audit(actor, 'membership.carried_forward', sub, {'member_number':member.member_number,
            'start':start.isoformat(), 'end':end.isoformat(), 'plan':name})
        added.append(sub)
    return added


def paused_gt(member):
    """The latest expired gym package eligible to resume a paused PT balance."""
    today = timezone.localdate()
    if member.section != 'normal' or member.archived:
        return None
    last = member.memberships.filter(category='fitness').order_by('-end','-pk').first()
    if last and last.end < today and any(w.paused for w in windows_for(member.pk, today).values()):
        return last
    return None


def renewal_evidence(previous, on=None):
    if previous.category=='spt':
        raise ValueError('SPT has no expiry. Buy a new session pack after the current sessions are used.')
    on=on or timezone.localdate()
    if previous.category=='locker':return max(on,previous.end+timedelta(days=1))
    expiry = previous.end
    if previous.category == 'pt':
        window = windows_for(previous.member_id, on)[previous.pk]
        if not window.end:
            raise ValueError('Renew GT first. The remaining PT days will resume automatically.')
        expiry = window.end
    events=previous.member.attendance.filter(day__gt=expiry, day__lte=on)
    if previous.category == 'pt':
        events=events.filter(pt_session=True)
    dates = list(events.values_list('day',flat=True))
    if previous.category == 'fitness' and expiry < on and not dates:
        if any(w.paused for w in windows_for(previous.member_id, on).values()):
            return on
    return renewal_start(expiry,on,dates)


@transaction.atomic
def receive_payment(actor, membership, data):
    if not (actor.is_superuser or actor.has_perm('gym.add_payment')):
        raise PermissionDenied
    existing=Payment.objects.filter(request_key=data['request_key']).first()
    if existing:
        if existing.membership_id != membership.pk or existing.created_by_id != actor.pk:
            raise ValueError('This submission belongs to another payment. Reload the form.')
        return existing
    membership=Membership.objects.select_for_update().filter(pk=membership.pk).first()
    if not membership:raise ValueError('This subscription is no longer available.')
    amount=to_paise(data['amount'])
    if amount <= 0 or amount > membership.balance:
        raise ValueError('Amount must be positive and cannot exceed the remaining balance.')
    if data['date'] > timezone.localdate() or data['date'] < timezone.localdate(membership.created_at):
        raise ValueError('Payment date must be between the purchase date and today.')
    if not actor.is_superuser and data['date'] != timezone.localdate():
        raise ValueError('Only admin can record a different payment date.')
    payment=Payment.objects.create(membership=membership,amount_paise=amount,date=data['date'],method=data['method'],note=data.get('note',''),created_by=actor,request_key=data['request_key'])
    audit(actor,'payment.received',payment,{'amount_paise':amount,'membership':membership.pk})
    from .models import GymProfile
    owner_email = GymProfile.objects.filter(pk=1).values_list('receipt_email', flat=True).first()
    client_email = membership.member.email
    if client_email or owner_email:
        from .receipt_email import send_receipt_email
        payment.receipt_email_status = 'queued' if client_email else ''
        payment.owner_receipt_status = 'queued' if owner_email else ''
        payment.save(update_fields=['receipt_email_status', 'owner_receipt_status'])
        transaction.on_commit(lambda: send_receipt_email(payment.pk, owner_email), robust=True)
    return payment


@transaction.atomic
def purchase(actor, member, data, previous=None):
    if not (actor.is_superuser or actor.has_perm('gym.add_membership')):
        raise PermissionDenied
    existing=Membership.objects.filter(request_key=data['request_key']).first()
    if existing:
        if existing.member_id != member.pk or existing.created_by_id != actor.pk:
            raise ValueError('This submission belongs to another purchase. Reload the form.')
        return existing
    current=type(member).objects.select_for_update().filter(pk=member.pk).first()
    if not current or current.archived or current.section!=member.section:
        raise ValueError('This member changed or is no longer available. Refresh before adding a membership.')
    if data.get('blood_group') and not current.blood_group:
        current.blood_group = data['blood_group']
        current.save(update_fields=['blood_group'])
    plan=Plan.objects.select_for_update().get(pk=data['plan'].pk)
    if member.section=='spt' and plan.category in ('fitness','pt'):
        raise ValueError('This member is in SPT. Normal gym packages cannot be added here.')
    if not plan.available:
        raise ValueError('This plan is no longer available. Reload and choose an available plan.')
    if any(getattr(plan,key)!=getattr(data['plan'],key) for key in ('name','days','category','price_paise','session_limit','includes_pt')):
        raise ValueError('This plan changed. Reload and review its current details before saving.')
    price=to_paise(data['price']); paid=to_paise(data['paid'])
    if paid > price:
        raise ValueError('Received amount cannot exceed the agreed price.')
    if plan.category == 'pt' and (plan.days not in Plan.PT_DAYS or data.get('months', 1) != 1):
        raise ValueError('Choose a 1, 2, 3, 6 or 12 month PT plan.')
    catalogue = plan.price_paise
    if price != catalogue:
        if not data['reason'].strip():
            raise ValueError('Record a reason for changing the price.')
    if paid < price and not data['due_date']:
        raise ValueError('A promised date is required for the remaining balance.')
    resume = paused_gt(current) if plan.category == 'fitness' else None
    if resume and previous is None:
        previous = resume
    if previous:
        if not member.memberships.filter(pk=previous.pk).exists():raise ValueError('This subscription is no longer available.')
        if previous.member_id != member.pk or Membership.objects.filter(previous=previous).exists():
            raise ValueError('This plan has already been renewed. Open its latest membership.')
        if previous.category != plan.category:
            raise ValueError('Renewal must stay in the same plan category. Add a separate plan instead.')
        start=renewal_evidence(previous)
        if resume and previous.pk == resume.pk:
            if not previous.end < data['start'] <= timezone.localdate():
                raise ValueError('Choose a GT start date after the last GT expiry and no later than today.')
            if data['start'] != start and not actor.has_perm('gym.backdate_membership'):
                raise ValueError('Ask the owner to enable Allow backdated memberships in Staff access.')
            start = data['start']
        elif data['start'] != start:
            raise ValueError('Attendance changed the renewal start. Reload and review the calculated date.')
    else:
        if plan.category!='spt' and member.memberships.filter(category=plan.category).exists():
            raise ValueError('This member already has a plan in this category. Use Renew plan on the latest membership so attendance determines the start date.')
        start=data['start']
        if start > timezone.localdate():
            if plan.category == 'spt':
                raise ValueError('SPT start date cannot be in the future. Choose today or the date the member started SPT. This session pack has no expiry date.')
            raise ValueError('Add the first membership when the member starts their workout.')
        if start < timezone.localdate() and not actor.has_perm('gym.backdate_membership'):
            raise ValueError('Ask the owner to enable Allow backdated memberships in Staff access.')
    if plan.category=='spt' and (plan.session_limit<=0 or member.memberships.filter(category='spt').annotate(used=Count('spt_visits')).filter(session_limit__gt=F('used')).exists()):
        raise ValueError('Use the remaining SPT sessions before buying another session pack.')
    end=None if plan.category=='spt' else end_date(start,plan.days)
    if plan.category == 'pt' and not member.memberships.filter(category='fitness',start__lte=start,end__gte=start).exists():
        raise ValueError('Add or renew GT to cover the first PT day.')
    if end and member.memberships.filter(category=plan.category,start__lte=end,end__gte=start).exists():
        raise ValueError('This period overlaps an existing plan in the same category.')
    locker=data.get('locker_number','').strip() if plan.category=='locker' else ''
    if plan.category=='locker':
        if not locker:raise ValueError('Enter the locker number.')
        if Membership.objects.filter(category='locker',locker_number__iexact=locker,start__lte=end,end__gte=start).exists():
            raise ValueError('This locker is already assigned during those dates.')
    trainer = data.get('trainer') if plan.is_coached else None
    if trainer and not actor.has_perm('gym.assign_pt_trainer'):
        raise PermissionDenied
    if trainer and not type(trainer).objects.filter(pk=trainer.pk, active=True).exists():
        raise ValueError('Choose an active trainer.')
    label = plan.display_name
    membership=Membership.objects.create(trainer=trainer,created_at=timezone.now(),locker_number=locker,session_limit=plan.session_limit,includes_pt=plan.includes_pt,member=member,plan=plan,plan_name=label,category=plan.category,start=start,end=end,price_paise=price,catalogue_paise=catalogue,due_date=data['due_date'],previous=previous,reason=data['reason'],created_by=actor,request_key=data['request_key'])
    if plan.category=='spt' and member.section!='spt':
        member.section='spt';member.save(update_fields=['section'])
        audit(actor,'member.converted_to_spt',member,{'previous_section':'normal','history_preserved':True})
    audit(actor,'membership.created',membership,{'start':str(start),'end':str(end),'price_paise':price,'catalogue_paise':catalogue,'reason':data['reason'],'trainer':membership.trainer_id,'previous':previous.pk if previous else None})
    if paid:
        receive_payment(actor,membership,{'amount':data['paid'],'date':timezone.localdate(),'method':data['method'],'note':'Initial payment','request_key':data['request_key']})
    return membership


def edit_snapshot(obj):
    if isinstance(obj,Payment):
        due_date=Membership.objects.values_list('due_date',flat=True).get(pk=obj.membership_id)
        data={'id':obj.pk,'amount_paise':obj.amount_paise,'date':obj.date.isoformat(),'method':obj.method,'note':obj.note,'membership_due_date':str(due_date) if due_date else None}
    else:
        data={'id':obj.pk,'name':obj.name,'category':obj.category,'days':obj.days,'price_paise':obj.price_paise,'available':obj.available,'session_limit':obj.session_limit,'includes_pt':obj.includes_pt}
    data['revision']=Audit.objects.filter(object_type=obj._meta.model_name,object_id=obj.pk).order_by('-pk').values_list('pk',flat=True).first()
    return data


def check_original(token,obj):
    try:original=signing.loads(token,salt=obj._meta.model_name+'-edit',max_age=86400)
    except signing.BadSignature:raise ValueError('This form expired or is invalid. Reload before saving.') from None
    if original!=edit_snapshot(obj):raise ValueError('This record changed since you opened it. Reload and review the latest values.')


@transaction.atomic
def correct_payment(actor,payment,data):
    if not actor.is_superuser:raise PermissionDenied
    membership=Membership.objects.select_for_update().filter(pk=payment.membership_id).first()
    if not membership:raise ValueError('This subscription is no longer available.')
    payment=Payment.objects.select_for_update().get(pk=payment.pk)
    check_original(data['original'],payment)
    reason=data['reason'].strip()
    if not reason:raise ValueError('A correction reason is required.')
    amount=to_paise(data['amount'])
    other_paid=membership.paid-payment.amount_paise
    if amount<=0 or amount+other_paid>membership.price_paise:
        raise ValueError('Correct amount must be positive and total paid cannot exceed the agreed price.')
    if not timezone.localdate(membership.created_at)<=data['date']<=timezone.localdate():
        raise ValueError('Received date must be between the purchase date and today.')
    due_date=data.get('due_date') or membership.due_date
    if amount+other_paid<membership.price_paise and not due_date:
        raise ValueError('Set a promised date for the remaining balance.')
    before=edit_snapshot(payment);previous_due=membership.due_date
    payment.amount_paise=amount;payment.date=data['date'];payment.method=data['method'];payment.note=data.get('note','')
    payment.save(update_fields=['amount_paise','date','method','note'])
    membership.due_date=due_date;membership.save(update_fields=['due_date'])
    audit(actor,'payment.corrected',payment,{'before':before,'after':edit_snapshot(payment),'reason':reason,'previous_due_date':str(previous_due) if previous_due else None,'due_date':str(due_date) if due_date else None})
    return payment


@transaction.atomic
def edit_plan(actor,plan,data):
    if not actor.is_superuser:raise PermissionDenied
    plan=Plan.objects.select_for_update().get(pk=plan.pk)
    check_original(data['original'],plan)
    if plan.membership_set.exists() and data['category']!=plan.category:
        raise ValueError('A used plan cannot change category. Create a separate plan instead.')
    if data['category']=='pt' and data.get('available') and not data['price']:
        raise ValueError('Set a positive PT price before enabling sales.')
    if data['category']=='pt' and data.get('available') and data['days'] not in Plan.PT_DAYS:
        raise ValueError('Choose 30, 60, 90, 180 or 360 days for PT.')
    before=edit_snapshot(plan)
    for field in ('name','category','days','available','session_limit','includes_pt'):setattr(plan,field,data.get(field,getattr(plan,field)))
    plan.price_paise=to_paise(data['price']);plan.save()
    audit(actor,'plan.updated',plan,{'before':before,'after':edit_snapshot(plan),'reason':data['reason']})
    return plan


def attendance_warnings(member, day):
    warnings=[]
    plans=member.memberships.exclude(category='locker')
    if not plans.exists():
        warnings.append('No membership assigned.')
    if plans.filter(category='spt').exists() and not any(p.sessions_remaining for p in plans.filter(category='spt',start__lte=day)):
        warnings.append('SPT sessions completed. Entry allowed; review a new session pack.')
    pt = windows_for(member.pk, day) if plans.filter(category='pt').exists() else {}
    for category,label in [('fitness','Fitness'),('pt','Personal training')]:
        previous=plans.filter(category=category,end__lt=day).order_by('-end').first()
        active=plans.filter(category=category,start__lte=day,end__gte=day).exists()
        if category=='fitness':active=active or any(p.sessions_remaining for p in plans.filter(category='spt',start__lte=day))
        if category=='pt':
            paused = sum(w.remaining for w in pt.values() if w.paused)
            if paused:
                warnings.append(f'PT paused. Renew GT to resume {paused} remaining PT days.')
            elif not any(w.status == 'Active' for w in pt.values()) and not plans.filter(
                    category='fitness',includes_pt=True,start__lte=day,end__gte=day).exists():
                expired = [w.end for w in pt.values() if w.status == 'Expired']
                if expired:
                    warnings.append(f'Personal training expired on {max(expired):%d %b %Y}. Entry allowed.')
            continue
        if previous and not active:
            warnings.append(f'{label} expired on {previous.end:%d %b %Y}. Entry allowed.')
    for membership in plans.filter(due_date__lt=day):
        if membership.balance > 0:
            warnings.append(f'Pending payment for {membership.plan_name}. Entry allowed.')
    return ' '.join(warnings)

