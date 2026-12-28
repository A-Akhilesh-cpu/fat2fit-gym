from datetime import timedelta
from hashlib import sha256
import logging
import secrets
from smtplib import SMTPException

from django import forms
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import SetPasswordForm
from django.core.exceptions import PermissionDenied
from django.core.mail import send_mail
from django.db import transaction
from django.shortcuts import redirect, render
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods

from .models import LoginAttempt, OwnerRecovery
from .services import audit


class EmailSetup(forms.Form):
    email = forms.EmailField(max_length=254)
    password = forms.CharField(strip=False, widget=forms.PasswordInput)


def notify(address, subject, body):
    try:
        return send_mail(subject, body, None, [address]) == 1
    except (SMTPException, OSError, ValueError):
        logging.getLogger(__name__).warning('Owner recovery email delivery failed')
        return False


def digest(owner, flow, value):
    data = [owner.pk, owner.password, flow['purpose'], flow['nonce'], flow['email'], value]
    return salted_hmac('owner-recovery', repr(data), algorithm='sha256').hexdigest()


def issue(request, owner, address, purpose):
    flow = dict(purpose=purpose, nonce=secrets.token_hex(32), email=address)
    previous = request.session.get('recovery', {})
    request.session['recovery'] = flow
    if not owner:
        return False
    now = timezone.now()
    with transaction.atomic():
        record, _ = OwnerRecovery.objects.select_for_update().get_or_create(owner=owner)
        if purpose == 'reset' and (not record.email or record.email != address):
            return False
        if not record.window_start or now - record.window_start >= timedelta(hours=1):
            record.window_start, record.sent_count = now, 0
        if record.sent_count >= 5 or (record.sent_at and now - record.sent_at < timedelta(minutes=1)):
            if (previous.get('owner') == owner.pk and previous.get('purpose') == purpose
                    and previous.get('email') == address and not previous.get('grant')
                    and record.sent_at and record.sent_at.isoformat() == previous.get('issued')
                    and record.digest and record.attempts < 5
                    and now < record.sent_at + timedelta(minutes=10)):
                request.session['recovery'] = dict(previous, reused=True)
                return True
            return False
        code = f'{secrets.randbelow(1000000):06d}'
        record.digest = digest(owner, flow, code)
        record.sent_at, record.attempts = now, 0
        record.sent_count += 1
        record.save()
    action = 'verify your recovery email' if purpose == 'setup' else 'reset your owner password'
    sent = notify(address, 'Fat2Fit owner verification',
                  f'Your code to {action} is {code}. It expires in 10 minutes. '
                  'Do not share this code. If you did not request it, ignore this email.')
    # SMTP can time out after accepting the email. Verification still requires the code.
    request.session['recovery'] = dict(flow, owner=owner.pk, issued=now.isoformat(),
                                       uncertain=not sent and purpose == 'setup')
    return True


@login_required
@never_cache
@sensitive_post_parameters()
@require_http_methods(['GET','POST'])
def setup(request):
    if not request.user.is_superuser:
        raise PermissionDenied
    form = EmailSetup(request.POST if request.method == 'POST' else None)
    if form.is_valid():
        attempt, _ = LoginAttempt.objects.get_or_create(
            key=sha256(f'recovery-setup:{request.user.pk}'.encode()).hexdigest())
        if attempt.blocked_until and attempt.blocked_until > timezone.now():
            form.add_error(None, 'Too many attempts. Try again in 15 minutes.')
        elif not request.user.check_password(form.cleaned_data['password']):
            attempt.failures += 1
            if attempt.failures >= 5:
                attempt.blocked_until = timezone.now() + timedelta(minutes=15)
                attempt.failures = 0
            attempt.save()
            form.add_error('password', 'Check your current password.')
        elif issue(request, request.user, form.cleaned_data['email'], 'setup'):
            attempt.delete()
            return redirect('owner_code')
        else:
            form.add_error(None, 'Please wait before requesting another code. Limit one per minute and five per hour.')
    return render(request, 'login.html', dict(stage='setup', form=form))


@never_cache
@require_http_methods(['GET','POST'])
def forgot(request):
    if request.method == 'POST':
        name = request.POST.get('username','').strip()
        owner = get_user_model().objects.filter(username=name[:150], is_active=True,
            is_superuser=True, ownerrecovery__email__gt='').select_related('ownerrecovery').first() if 0<len(name)<=150 else None
        issue(request, owner, owner.ownerrecovery.email if owner else '', 'reset')
        return redirect('owner_code')
    return render(request, 'login.html', dict(stage='forgot'))


@never_cache
@sensitive_post_parameters()
@require_http_methods(['GET','POST'])
def verify(request):
    flow = request.session.get('recovery', {})
    setup_email = flow.get('purpose') == 'setup'
    if not flow or (setup_email and request.user.pk != flow.get('owner')):
        return redirect('owner_forgot')
    stage = 'password' if flow.get('grant') else 'code'
    context = dict(stage=stage, setup_email=setup_email,
                   reused=setup_email and flow.get('reused'), uncertain=flow.get('uncertain'))
    if request.method == 'GET':
        return render(request, 'login.html', context)
    with transaction.atomic():
        owner = get_user_model().objects.select_for_update().filter(
            pk=flow.get('owner'), is_superuser=True, is_active=True).first()
        record = OwnerRecovery.objects.select_for_update().filter(owner=owner).first() if owner else None
        valid = (record and record.sent_at and record.sent_at.isoformat() == flow.get("issued") and record.digest and record.attempts < 5
                 and timezone.now() < record.sent_at + timedelta(minutes=10)
                 and (setup_email or flow['email'] == record.email))
        value = flow.get('grant') or request.POST.get('code','')[:32]
        if not valid or not constant_time_compare(record.digest, digest(owner, flow, value)):
            if valid and stage == 'code':
                record.attempts += 1
                record.save(update_fields=['attempts'])
            context['error'] = 'Invalid or expired code. Request a new one if needed.'
            return render(request, 'login.html', context)
        if setup_email:
            old_email = record.email
            record.email, record.digest = flow['email'], ''
            record.sent_at = None
            record.save()
            request.session.pop('recovery')
            audit(owner, 'account.recovery_email_verified', owner)
            if old_email and old_email != record.email:
                transaction.on_commit(lambda: notify(old_email, 'Fat2Fit recovery email changed',
                    'Your owner recovery address changed. Contact your administrator if this was unexpected.'))
            messages.success(request, 'Recovery email verified.')
            return redirect('workspace_settings')
        if stage == 'code':
            grant = secrets.token_hex(32)
            record.digest = digest(owner, flow, grant)
            record.save(update_fields=['digest'])
            request.session.cycle_key()
            request.session['recovery'] = dict(flow, grant=grant)
            return redirect('owner_code')
        form = SetPasswordForm(owner, request.POST)
        if not form.is_valid():
            return render(request, 'login.html', dict(context, form=form))
        form.save()
        record.digest = ''
        record.save(update_fields=['digest'])
        LoginAttempt.objects.filter(key=sha256(owner.username.strip().lower().encode()).hexdigest()).delete()
        audit(owner, 'account.password_reset', owner)
    request.session.flush()
    notify(record.email, 'Fat2Fit password changed', 'Your owner password was reset. Contact your administrator immediately if this was unexpected.')
    messages.success(request, 'Password reset. Sign in with your new password.', extra_tags='desktop-copy')
    return redirect('login')
