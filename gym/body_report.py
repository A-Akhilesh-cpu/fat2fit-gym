from decimal import Decimal, ROUND_CEILING
from io import BytesIO
from xml.sax.saxutils import escape

from django.http import HttpResponse
from django.utils import timezone


def formula(key, d):
    if key == 'fat':
        if d['sex'] == 'female':
            return 'Inches · 163.205 × log10(waist + hips − neck) − 97.684 × log10(height) − 78.387'
        return 'Inches · 86.010 × log10(waist − neck) − 70.041 × log10(height) + 36.76'
    if key in ('bmr','tdee'):
        offset = '+ 5' if d['sex'] == 'male' else '− 161'
        rest = f"10 × kg + 6.25 × cm − 5 × age {offset}"
        return rest if key == 'bmr' else f"({rest}) × {d['activity']}"
    if key == 'units':
        return {'cm':'cm ÷ 2.54, then 12 inches per foot','in':'inches × 2.54',
                'kg':'kg ÷ 0.45359237','lb':'lb × 0.45359237'}[d['conversion']]
    return {
        'bmi':'Weight (kg) ÷ height (m)²',
        'waist':'Waist (cm) ÷ height (cm)',
        'lean':'Weight × (1 − body fat % ÷ 100)',
        'change':'Current − previous weight. Percentage = change ÷ previous weight × 100.',
        'macros':'Daily kcal × nutrient percentage ÷ 100, then divide by 4 for protein and carbs or 9 for fat.',
        'protein':'Weight (kg) × daily protein target (g/kg)',
        'strength':'Load × (1 + reps ÷ 30) for 2–10 reps. For one rep use the load itself.',
        'heart':'220 − age in years',
        'pace':'Total seconds ÷ kilometres, converted to minutes and seconds.',
    }[key]


def report(form, age, member, result, title):
    key, d = form.key, form.cleaned_data
    inputs = []
    for k, field in form.fields.items():
        if k == 'context' or d[k] is None or (k == 'hips' and d['sex'] != 'female'):
            continue
        value = dict(field.choices)[d[k]] if hasattr(field,'choices') else d[k]
        inputs.append(f"{form[k].label} · {value}")
    if key in ('bmi','waist') and age is not None and 'age' not in form.fields:
        inputs.append(f'Age · {age} years')
    info = dict(title=title, date=timezone.localdate(), identity=f'{member.name} · #{member.member_number} · {member.phone or "Phone unavailable"}',
                inputs=inputs, formula=formula(key,d), value=result[0], note=result[1], steps=[])
    if key not in ('bmi','waist') or d.get('context') or age is None or age < 20:
        return info
    height, weight = d['height'], d['weight']
    factor = (height/100)**2
    if key == 'bmi':
        low, high = Decimal('18.5')*factor, 25*factor
        value, unit = weight, 'kg'
        info['reference'] = 'Adult BMI 18.5 to below 25 (CDC).'
    else:
        if not weight or weight >= 35*factor:
            info['note'] += ' Adult waist bands require a weight and BMI below 35.'
            return info
        low, high = Decimal('0.4')*height, height/2
        value, unit = d['waist'], 'cm'
        info['reference'] = 'Adult waist-to-height reference 0.40 to below 0.50 (NICE).'
    # Both endpoints must be inside the band at the form’s 0.1 precision.
    lower = low.quantize(Decimal('0.1'), rounding=ROUND_CEILING)
    upper = high.quantize(Decimal('0.1'), rounding=ROUND_CEILING) - Decimal('0.1')
    info['band'] = f'At {height} cm · {lower}–{upper} {unit}'
    if value < low:
        info.update(status='↓ Lower', tone='outside', gap=f'{lower-value:.1f} {unit} below the range')
    elif value >= high:
        info.update(status='↑ Higher', tone='outside', gap=f'{value-upper:.1f} {unit} above the range')
    else:
        info.update(status='✓ Normal', tone='normal', gap='Within the reference range')
    if info['tone'] == 'outside':
        info['steps'] = ['Recheck the measurements and units.',
            'Discuss the result with a clinician or dietitian before setting a personal goal.',
            'Track changes using the same measurement method.']
    return info


def download(info, member):
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.platypus import Paragraph, SimpleDocTemplate
    from .receipt_pdf import FONT, INK, MUTED
    from .models import GymProfile
    stream = BytesIO()
    doc = SimpleDocTemplate(stream, title=info['title'], leftMargin=44, rightMargin=44, topMargin=42, bottomMargin=42)
    lines = []
    def line(text, size=11, color=INK, space=5):
        style = ParagraphStyle('result', fontName=FONT, fontSize=size, leading=size+5, textColor=color, spaceBefore=space)
        lines.append(Paragraph(escape(text),style))
    line(f"{GymProfile.details()['name']}   /   {info['date']:%d %b %Y}", 11, MUTED)
    line(info['title'], 21)
    line(info['identity'], 13)
    line('Measurements & inputs', 14, space=16)
    for item in info['inputs']:
        line(item)
    line('Formula', 14, space=16)
    line(info['formula'])
    color = {'normal':'#116B40','outside':'#B42318'}.get(info.get('tone'),INK)
    line(info['value']+'   '+info.get('status',''), 18, color, 18)
    line(info['note'])
    if info.get('band'):
        line(info['reference'])
        line(info['band'])
        line(info['gap'], 12, color)
    if info['steps']:
        line('Next steps', 14, space=16)
        for i,step in enumerate(info['steps'],1):
            line(f'{i}. {step}')
    line('Fitness estimate only. Review individual circumstances before setting a target.', 10, MUTED, 18)
    doc.build(lines)
    response = HttpResponse(stream.getvalue(),content_type='application/pdf')
    response['Content-Disposition'] = f'attachment; filename="member-{member.member_number}-result.pdf"'
    response['Cache-Control'] = 'private, no-store'
    return response
