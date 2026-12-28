import re

PRESETS = {
    'welcome': {
        'title':'Welcome', 'help':'For new members with a package. Members awaiting a package get the enquiry message and brochure. Choose a starting message or write your own.',
        'tokens':['Name'],
        'templates':[
            ('Warm welcome', 'Hi [Name], welcome to Fat2Fit! We are happy to have you with us. Please contact the gym desk for any help.'),
            ('Short and simple', 'Welcome, [Name]! Your fitness journey starts here. See you at the gym!'),
            ('Encouraging', 'Hi [Name], welcome to the team! Let us build a healthier, stronger you, one workout at a time.')],
    },
    'birthday': {
        'title':'Happy birthday', 'help':'For active and inactive members on their birthday, at 8:00 AM IST.',
        'tokens':['Name'],
        'templates':[
            ('Warm wishes', 'Happy birthday, [Name]! Wishing you a wonderful year of health and happiness. Best wishes from Fat2Fit.'),
            ('Short and cheerful', 'Happy birthday, [Name]! Have a fantastic day and a strong, healthy year ahead!'),
            ('Fitness wishes', 'Happy birthday, [Name]! Here is to another year of new goals, great workouts and feeling your best.')],
    },
    'expiry': {
        'title':'Membership expiry', 'help':'Daily from 5 days before expiry through the expiry date. Renewed plans are skipped. Gym and PT are identified separately.',
        'tokens':['Name','Type','Plan','Date'],
        'templates':[
            ('Friendly reminder', 'Hi [Name], your [Type] plan ([Plan]) expires on [Date]. Please contact the gym desk to renew. Thank you!'),
            ('Short reminder', 'Hi [Name], a reminder: [Type] - [Plan] ends on [Date]. Please speak to the gym desk about renewal.'),
            ('Keep going', 'Hi [Name], keep your fitness journey going! Your [Type] plan ([Plan]) expires on [Date]. Contact the gym desk to renew.')],
    },
}
PRESETS['plan'] = {
    'title':'Plan confirmation',
    'help':'A separate confirmation when a dated package is purchased or renewed. Uses the saved plan dates, including future starts for early renewals.',
    'tokens':['Name','Plan','Start','End'],
    'templates':[
        ('Plan details','Hi [Name], you are registered for [Plan] at Fat2Fit. Start: [Start]. Valid until: [End]. Thank you!'),
        ('Short confirmation','Hi [Name], your [Plan] package is confirmed. Valid from [Start] to [End].'),
        ('Friendly confirmation','Hi [Name], thank you for choosing [Plan]! Your package runs from [Start] to [End]. See you at Fat2Fit.')],
}
PRESETS['spt_plan'] = {
    'title':'SPT package confirmation',
    'help':'When an SPT session pack is purchased. Shows purchased sessions, not remaining sessions. SPT has no expiry.',
    'tokens':['Name','Plan','Sessions'],
    'templates':[
        ('Session details','Hi [Name], you are registered for [Plan] at Fat2Fit: [Sessions] sessions. No expiry date. Gym entry for your SPT sessions is included.'),
        ('Short confirmation','Hi [Name], your [Plan] package is confirmed: [Sessions] sessions, no expiry date.'),
        ('Friendly confirmation','Hi [Name], your [Sessions]-session package ([Plan]) is ready at Fat2Fit. No expiry date. We look forward to training with you!')],
}

CUSTOM_PRESETS = [
    ('Gym holiday', 'Hello everyone, the gym will be closed on ____ for ____. We will reopen on ____ at ____. Thank you for understanding.'),
    ('Change in timings', 'Hello everyone, gym timings on ____ will be ____ to ____. Our regular timings resume on ____. Thank you!'),
    ('Belongings left behind', 'An item was found at the gym on ____. If you have misplaced something, please contact the gym desk and describe it to claim it.'),
]

def render_message(message, values):
    return re.sub(r'\[([^\[\]]+)\]', lambda match: str(values.get(match.group(1), match.group(0))), message)


def with_location(text, profile):
    link = profile.get('maps_url')
    return text + '\n\nGym location: ' + link if link else text


def enquiry_message(request, lead, gym, profile=None):
    from gym.models import AboutAsset
    from gym.member_documents import document_url
    if not hasattr(request, '_brochure_url'):
        pk = AboutAsset.objects.filter(kind='brochure').values_list('pk', flat=True).first()
        request._brochure_url = document_url(request, 'brochure', pk) if pk else ''
    text = (f"Hi {lead.name}, welcome to {gym}! 👋\n\n"
            "Thanks for visiting us. If you have any questions about our plans, timings or training, "
            "just reply here. We're happy to help!\n\nSee you at the gym!")
    if request._brochure_url:
        text += '\n\nGym brochure (PDF): ' + request._brochure_url
    if profile is None:
        from .models import GymProfile
        profile = GymProfile.details()
    return with_location(text, profile), request._brochure_url


def saved_wording():
    from .models import WhatsAppWording
    saved = dict(WhatsAppWording.objects.values_list('kind', 'message'))
    return {kind: saved.get(kind, data['templates'][0][1]) for kind, data in PRESETS.items()}


def gym_rules():
    from .models import GymAbout
    return (GymAbout.objects.filter(pk=1).values_list('rules', flat=True).first() or '').strip()


def confirmation(item, wording, rules):
    spt = item.category == 'spt'
    kind = 'spt_plan' if spt else 'plan'
    title = 'SPT package confirmation' if spt else 'Plan confirmation'
    text = render_message(wording[kind], {
        'Name': item.member.name, 'Plan': item.plan_name, 'Sessions': item.session_limit,
        'Start': item.start.strftime('%d %b %Y'),
        'End': item.end_label,
    })
    if item.previous_id:
        title = 'Renewal confirmation'
    heading = 'Renewal confirmed!' if item.previous_id else 'Package confirmed!'
    if rules and item.paid > 0:
        text += '\n\nGym rules\n' + rules
    return title, heading + '\n' + text
