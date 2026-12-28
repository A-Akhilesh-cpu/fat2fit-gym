import base64
from io import BytesIO
from pathlib import Path

from django.conf import settings
from PIL import Image
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import Paragraph
from xml.sax.saxutils import escape

from .models import GymProfile
from .templatetags.gym_tags import money


FONT = 'DejaVuSans'
pdfmetrics.registerFont(TTFont(FONT, str(Path(__file__).with_name('DejaVuSans.ttf'))))
INK = '#201E1B'
MUTED = '#625D54'


def receipt_pdf(payment, gym_name):
    plan = payment.membership
    member = plan.member
    output = BytesIO()
    pdf = Canvas(output, pagesize=(480, 660))
    pdf.setTitle(f'{gym_name} | Payment receipt {payment.receipt}')
    pdf.setAuthor(gym_name)

    def text(x, y, value, size=11, color=INK, right=False):
        pdf.setFillColor(color)
        pdf.setFont(FONT, size)
        draw = pdf.drawRightString if right else pdf.drawString
        draw(x, y, value)

    def wrapped(x, top, value, width, size):
        style = ParagraphStyle('detail', fontName=FONT, fontSize=size, leading=size+4, textColor=INK)
        paragraph = Paragraph(escape(value), style)
        _, height = paragraph.wrap(width, 660)
        paragraph.drawOn(pdf, x, top-height)
        return top-height

    pdf.setFillColor('#FFB000')
    pdf.rect(0, 653, 480, 7, stroke=0, fill=1)
    logo = GymProfile.objects.filter(pk=1).values_list('light_logo', flat=True).first()
    source = BytesIO(base64.b64decode(logo)) if logo else settings.BASE_DIR/'static/brand/fat2fit-light.webp'
    with Image.open(source) as image:
        pdf.drawImage(ImageReader(image), 30, 588, 46, 46, mask='auto', preserveAspectRatio=True)
    y = min(548, wrapped(87, 624, gym_name, 361, 16)-18)
    text(32, y, 'Payment receipt', 21)
    text(448, y+2, payment.receipt, 12, right=True)
    pdf.setFillColor('#FFF3D8')
    pdf.roundRect(32, y-98, 416, 77, 10, stroke=0, fill=1)
    text(48, y-44, 'Amount received', 10, MUTED)
    text(48, y-80, money(payment.amount_paise), 23)
    y -= 131
    end = plan.end_label
    for label, value in [
        ('Member', f'{member.name} (#{member.member_number})'),
        ('Payment date', payment.date.strftime('%d %b %Y')),
        ('Payment method', payment.get_method_display()),
        ('Package', plan.plan_name),
        ('Validity', f'{plan.start:%d %b %Y} – {end}'),
    ]:
        text(32, y, label, 10, MUTED)
        y = wrapped(165, y+12, value, 283, 11)-28
    pdf.setStrokeColor('#DED9CF')
    pdf.line(32, y+7, 448, y+7)
    paid = plan.paid
    for label, amount in [('Package price', plan.price_paise), ('Total paid', paid),
                          ('Remaining balance' if not plan.cancelled_at else 'Cancelled - balance', plan.balance)]:
        y -= 28
        text(32, y, label)
        text(448, y, money(amount), 12, right=True)
    text(32, 44, 'Payment acknowledgment only. This is not a tax invoice.', 9, MUTED)
    text(32, 28, 'Balance shown at the time this receipt was issued.', 9, MUTED)
    pdf.save()
    return output.getvalue()
