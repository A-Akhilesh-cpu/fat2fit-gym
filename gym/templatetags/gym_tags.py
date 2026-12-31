from decimal import Decimal
from django import template
register = template.Library()


@register.simple_tag
def record_alert_count(request):
    from gym.record_alerts import count
    return count(request)


@register.filter
def money(value):
    return f"₹{Decimal(value or 0) / 100:,.2f}"

@register.simple_tag
def deployment_label():
    from django.conf import settings
    return "Hosted workspace" if settings.HOSTED else "Local workspace"


@register.simple_tag
def reader_statuses(user):
    from gym.models import AttendanceReader
    if not user.has_perm('gym.open_connections'):
        return []
    return [(reader.device, reader.status_label) for reader in AttendanceReader.objects.order_by('device')]


def phone(value):
    import re

    digits = re.sub(r'[ ()-]', '', value or '')
    if re.fullmatch(r'[0-9]{10}', digits):
        return '91' + digits
    return digits.lstrip('+') if re.fullmatch(r'\+?[1-9][0-9]{7,14}', digits) else ''

def whatsapp_draft(number, message):
    from urllib.parse import urlencode

    recipient = phone(number)
    if not recipient:
        return ''
    return f"https://wa.me/{recipient}?{urlencode({'text': message})}"


def social_invite_link(member):
    if member.no_whatsapp or member.archived or (member.legacy_status and not member.converted_at):
        return ''
    message = (
        f"Hi {member.name}! 👋\n\n"
        "Please join our Fat2Fit WhatsApp channel for the latest gym updates and announcements.\n"
        "https://whatsapp.com/channel/0029VbEng9p3AzNNVVkbKk0S\n\n"
        "Please follow us on Instagram for workout tips and highlights from the gym.\n"
        "https://www.instagram.com/fat2fit_gymstudio?cnvx=ZGFqOTI2OHdzYmFm"
    )
    return whatsapp_draft(member.phone, message)


@register.simple_tag
def whatsapp_enabled(template=None):
    return False

def notification_link(person, message, subject):
    from urllib.parse import urlencode, quote
    draft = whatsapp_draft(person.phone, message) if not person.no_whatsapp else ''
    if draft or not person.email:
        return draft
    return 'mailto:' + quote(person.email, safe='@') + '?' + urlencode({'subject':subject,'body':message}, quote_via=quote)


def wording_for(context):
    from gym.message_templates import saved_wording
    request = context['request']
    if not hasattr(request, '_message_wording'):
        request._message_wording = saved_wording()
    return request._message_wording


@register.simple_tag(takes_context=True)
def welcome_link(context, member):
    from gym.message_templates import render_message
    text = render_message(wording_for(context)['welcome'], {'Name': member.name})
    from gym.message_templates import with_location
    return notification_link(member, with_location(text, context['gym_config']), 'Welcome to ' + context['gym_config']['name'])


@register.simple_tag(takes_context=True)
def confirmation_link(context, item):
    from gym.message_templates import confirmation, gym_rules
    request = context['request']
    if not hasattr(request, '_gym_rules'):
        request._gym_rules = gym_rules()
    title, text = confirmation(item, wording_for(context), request._gym_rules)
    return notification_link(item.member, text, title)


@register.simple_tag
def balance_link(item, balance, gym_name):
    if balance <= 0:
        return ''
    text = (f'Hi {item.member.name}, a reminder from {gym_name}. '
            f'The outstanding balance for {item.plan_name} is {money(balance)}.')
    if item.due_date:
        text += f' Promised payment date: {item.due_date:%d %b %Y}.'
    return notification_link(item.member, text + ' Please contact the gym desk if you have already paid. Thank you!', 'Payment reminder')


@register.simple_tag
def preview_link(item):
    return notification_link(item['member'], item['text'], item['kind'])


@register.simple_tag
def birthday_whatsapp_url(member, gym_name):
    message = f"Happy birthday, {member.name}! Wishing you a wonderful year ahead. Best wishes from everyone at {gym_name}."
    return notification_link(member, message, 'Happy birthday')


@register.simple_tag
def expiry_whatsapp_url(membership, today, gym_name):
    days = (membership.valid_until - today).days
    if not 0 <= days <= 5:
        return ''
    when = 'today' if days == 0 else f"in {days} day{'s' if days != 1 else ''}"
    message = (f"Hi {membership.member.name}, your {membership.plan_name} membership at "
               f"{gym_name} expires {when} ({membership.valid_until:%d %b %Y}). "
               "Please contact the gym if you would like to renew.")
    return notification_link(membership.member, message, 'Membership expiry reminder')

@register.simple_tag(takes_context=True)
def receipt_whatsapp(context, payment):
    from gym.member_documents import document_url
    member = payment.membership.member
    link = document_url(context['request'], 'receipt', payment.pk)
    return whatsapp_draft(member.phone if not member.no_whatsapp else None, f"Hi {member.name}, {context['gym_config']['name']} received {money(payment.amount_paise)} for {payment.membership.plan_name}. Receipt {payment.receipt}: {link}")


@register.simple_tag(takes_context=True)
def diet_whatsapp(context, plan):
    from gym.member_documents import document_url
    if not plan.approved:
        return ''
    link = document_url(context['request'], 'diet', plan.pk)
    return notification_link(plan.member, f"Hi {plan.member_name}, your diet plan from {context['gym_config']['name']} for {plan.start:%d %b} to {plan.end:%d %b %Y} is ready: {link}", "Weekly diet plan")


@register.inclusion_tag('lead_contact.html', takes_context=True)
def lead_contact(context, lead, show_button=False):
    from gym.message_templates import enquiry_message
    gym = context['gym_config']['name']
    text, brochure = enquiry_message(context['request'], lead, gym, context['gym_config'])
    if getattr(lead, 'list_has_package', False):
        url = social_invite_link(lead)
        if not url and lead.email and (lead.no_whatsapp or not phone(lead.phone)):
            url = welcome_link(context, lead)
        return {'url': url, 'brochure_url': brochure, 'name': lead.name,
                'registered': True}
    return {'url': notification_link(lead, text, 'Welcome to ' + gym), 'show_button':show_button,
            'brochure_url': brochure, 'name': lead.name}


@register.simple_tag
def meal_whatsapp(member, message):
    return notification_link(member, message, 'Meal delivery update')


@register.simple_tag(takes_context=True)
def receipt_email_draft(context, payment):
    from urllib.parse import quote, urlencode
    from gym.member_documents import document_url
    member = payment.membership.member
    link = document_url(context['request'], 'receipt', payment.pk)
    body = f'Hi {member.name}, your payment receipt for {money(payment.amount_paise)} is available here: {link}'
    return 'mailto:' + quote(member.email, safe='@') + '?' + urlencode(
        {'subject': f'Payment receipt {payment.receipt}', 'body': body}, quote_via=quote)


@register.filter
def duration_hm(minutes):
    hours, remainder = divmod(minutes, 60)
    return f'{hours}h {remainder:02d}m'
