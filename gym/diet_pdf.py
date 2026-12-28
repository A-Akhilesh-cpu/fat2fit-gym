from datetime import timedelta
from io import BytesIO
from xml.sax.saxutils import escape

from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import SimpleDocTemplate, Paragraph, KeepTogether, PageBreak

from .receipt_pdf import FONT, INK, MUTED
from .diet_storage import MEALS


def weekly_pdf(plan, gym):
    output = BytesIO()
    doc = SimpleDocTemplate(output, pagesize=A4, title='Weekly diet plan',
                            leftMargin=38, rightMargin=38, topMargin=58, bottomMargin=46)
    story = []

    def line(text, size=10, color=INK, **kwargs):
        style = ParagraphStyle('plan', fontName=FONT, fontSize=size, leading=size+5,
                               textColor=color, **kwargs)
        story.append(Paragraph(escape(text).replace(chr(10), '<br/>'), style))

    def frame(canvas, doc):
        canvas.setFont(FONT, 10)
        canvas.setFillColor(INK)
        canvas.drawString(38, 808, gym[:54])
        canvas.drawRightString(557, 808, 'APPROVED' if plan.approved else 'DRAFT')
        canvas.setFillColor('#EEA516')
        canvas.rect(38, 795, 519, 2, fill=1, stroke=0)
        canvas.setFillColor(MUTED)
        canvas.drawString(38, 25, f'Weekly diet plan   /   {plan.start:%d %b} – {plan.end:%d %b %Y}')
        canvas.drawRightString(557, 25, str(doc.page))

    line(plan.member_name, 19)
    line(f'{plan.start:%d %B %Y} – {plan.end:%d %B %Y}', 11, MUTED)
    targets = plan.state.get('targets') or {}
    values = [f'{k.title()} {targets[k]:g} {unit}' for k, unit in
              zip(('kcal','protein','carbs','fat','fibre','water'), ('','g','g','g','g','L'))
              if isinstance(targets.get(k), (int, float))]
    if values:
        line('Daily targets', 12, spaceBefore=10)
        line('   ·   '.join(values))
    for i, day in enumerate(plan.state['week']):
        if i == 4:
            story.append(PageBreak())
        start = len(story)
        line(f"Day {i+1}   /   {plan.start + timedelta(days=i):%A, %d %b}", 12, '#844900',
             backColor='#FFF2D6', borderPadding=5, spaceBefore=17, spaceAfter=9, keepWithNext=True)
        for meal in MEALS:
            portions = []
            for row in day[meal]:
                food = plan.food_snapshot[row['id']]
                unit = row.get('unit','g')
                grams = row['grams']
                portion = f'{grams:g} g'
                if unit != 'g' and food.get('units', {}).get(unit):
                    count = grams / food['units'][unit]
                    portion = f'{count:.3g} {unit} ({portion})'
                portions.append(f"{food['name']} — {portion}")
            line(meal + '    ' + ('   ·   '.join(portions) or 'Not planned'), spaceAfter=3)
        story[start:] = [KeepTogether(story[start:])]
    if plan.state.get('notes'):
        line('Notes', 12, spaceBefore=14, keepWithNext=True)
        line(plan.state['notes'])
    doc.build(story, onFirstPage=frame, onLaterPages=frame)
    return output.getvalue()
