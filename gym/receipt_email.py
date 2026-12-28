from django.conf import settings
from django.core.mail import EmailMessage
from .models import Payment, GymProfile
from .receipt_pdf import receipt_pdf
from .templatetags.gym_tags import money


def _send(address, subject, body, filename, pdf):
    try:
        message = EmailMessage(subject, body, settings.DEFAULT_FROM_EMAIL, [address])
        message.attach(filename, pdf, 'application/pdf')
        if not message.send():
            return 'failed'
        if settings.EMAIL_BACKEND == 'django.core.mail.backends.filebased.EmailBackend':
            return 'preview'
        return 'sent'
    except Exception:
        # One mailbox failing must not block the other recipient.
        return 'failed'


def send_receipt_email(pk, owner_email=None):
    payment = Payment.objects.select_related('membership__member', 'created_by').get(pk=pk)
    member = payment.membership.member
    statuses = {}
    if member.email:
        statuses['receipt_email_status'] = 'failed'
    if owner_email:
        statuses['owner_receipt_status'] = 'failed'
    if settings.HOSTED and not settings.EMAIL_HOST:
        Payment.objects.filter(pk=pk).update(**dict.fromkeys(statuses, 'manual'))
        return
    try:
        gym = GymProfile.details()['name']
        subject = f'{gym} · Payment receipt {payment.receipt}'
        filename = f'{payment.receipt}.pdf'
        pdf = receipt_pdf(payment, gym)
        summary = f'{money(payment.amount_paise)} for {payment.membership.plan_name}'
        if member.email:
            body = (f'Hi {member.name},\n\nWe received {summary}.\n'
                    f'Your receipt {payment.receipt} is attached as a PDF.\n\nThank you,\n{gym}')
            statuses['receipt_email_status'] = _send(member.email, subject, body, filename, pdf)
        if owner_email:
            if member.email and member.email.casefold() == owner_email.casefold():
                statuses['owner_receipt_status'] = statuses['receipt_email_status']
            else:
                body = (f'{member.name} (#{member.member_number}) paid {summary}.\n'
                        f'Recorded by {payment.created_by.get_username()} on {payment.date:%d %b %Y}.\n'
                        f'Receipt {payment.receipt} is attached as a PDF.')
                statuses['owner_receipt_status'] = _send(owner_email, subject, body, filename, pdf)
    finally:
        Payment.objects.filter(pk=pk).update(**statuses)
