import base64
from io import BytesIO

from django import forms
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.http import Http404, HttpResponse
from django.shortcuts import redirect
from django.templatetags.static import static
from PIL import Image, ImageOps

from .models import GymProfile, WhatsAppWording
from .services import audit
from .views import page


def gym_context(request):
    from django.conf import settings
    return {'gym_config': GymProfile.details(), 'local_owner_backup': settings.DATABASES['default']['ENGINE'].endswith('sqlite3')}


class AccountForm(forms.ModelForm):
    class Meta:
        model = get_user_model()
        fields = ['first_name','last_name','username']
        labels = {'first_name':'First name','last_name':'Last name','username':'Login username'}


class LogoField(forms.FileField):
    def clean(self, data, initial=None):
        upload = super().clean(data, initial)
        if not upload:
            return ''
        if upload.size > 5 * 1024 * 1024:
            raise forms.ValidationError('Choose a logo smaller than 5 MB.')
        try:
            with Image.open(upload) as image:
                if image.format not in ('PNG','JPEG','WEBP') or image.width * image.height > 16000000:
                    raise ValueError
                image = ImageOps.exif_transpose(image).convert('RGBA')
                image.thumbnail((320,320), Image.Resampling.LANCZOS)
                output = BytesIO()
                image.save(output,format='PNG',optimize=True)
            return base64.b64encode(output.getvalue()).decode('ascii')
        except (OSError, ValueError, Image.DecompressionBombError):
            raise forms.ValidationError('Use a readable PNG, JPEG or WebP logo up to 16 megapixels.') from None


class GymDetailsForm(forms.ModelForm):
    maps_url = forms.URLField(label='Gym location (Google Maps link)', required=False,
                              max_length=2048, assume_scheme='https',
                              widget=forms.URLInput(attrs={'placeholder':'https://maps.app.goo.gl/…'}))

    def clean_maps_url(self):
        from urllib.parse import urlsplit
        value = self.cleaned_data['maps_url']
        if not value:
            return ''
        url = urlsplit(value)
        domain = url.netloc.lower()
        google = {'google.com', 'google.co.in', 'www.google.com', 'www.google.co.in'}
        if url.scheme != 'https' or not (
            domain in {'maps.app.goo.gl','maps.google.com','maps.google.co.in','share.google'}
            or (domain in google | {'goo.gl'} and url.path.split('/')[1:2] == ['maps'])
        ):
            raise forms.ValidationError('Paste the HTTPS link from Share in Google Maps.')
        return value

    logo_light = LogoField(required=False,label='Light mode logo')
    logo_dark = LogoField(required=False,label='Dark mode logo')
    class Meta:
        model = GymProfile
        fields = ['name','address','phone','whatsapp','receipt_email']
        labels = {'name':'Gym name','address':'Gym address','phone':'Gym phone number','whatsapp':'Gym WhatsApp number'}
        widgets = {'address':forms.Textarea(attrs={'rows':2})}

    def clean(self):
        data = super().clean()
        for field in ('phone','whatsapp'):
            if data.get(field):
                digits = ''.join(data[field].split()).removeprefix('+')
                if not digits.isascii() or not digits.isdigit() or not 8 <= len(digits) <= 15:
                    self.add_error(field,'Enter 8 to 15 digits, optionally starting with + and the country code.')
        return data


@login_required
def workspace_settings(request):
    user = request.user
    action = request.POST.get('action') if request.method=='POST' else None
    if action and action not in ('account','gym'):
        return HttpResponse(status=400)
    if action=='gym' and not user.is_superuser:
        raise PermissionDenied
    account = AccountForm(request.POST if action=='account' else None,instance=user)
    for name in ('first_name','last_name'):
        account.fields[name].widget.attrs['placeholder'] = 'Not set'
    gym = None
    if user.is_superuser:
        profile = GymProfile.objects.filter(pk=1).defer('light_logo','dark_logo').first()
        if profile is None:
            defaults = GymProfile.details()
            profile = GymProfile(pk=1, **{field:defaults.get(field,'') for field in GymDetailsForm.Meta.fields})
        gym = GymDetailsForm(request.POST if action=='gym' else None,request.FILES or None,instance=profile, initial={"maps_url": GymProfile.maps_link()})
        for name in ('address','phone','whatsapp'):
            gym.fields[name].widget.attrs['placeholder'] = 'Not set'
        if action=='gym' and gym.is_valid():
            values = {key:gym.cleaned_data[key] for key in gym.Meta.fields}
            if 'receipt_email' not in request.POST:
                values.pop('receipt_email')
            for mode in ('light','dark'):
                logo = gym.cleaned_data['logo_'+mode]
                if logo:
                    values[mode+'_logo'] = logo
            with transaction.atomic():
                obj,_ = GymProfile.objects.update_or_create(pk=1, defaults=values)
                if 'maps_url' in request.POST:
                    WhatsAppWording.objects.update_or_create(kind='maps_url', defaults={'message':gym.cleaned_data['maps_url']})
                audit(user,'gym.settings_updated',obj)
            messages.success(request,'Gym details saved.')
            return redirect('workspace_settings')
    if action=='account' and account.is_valid():
        try:
            with transaction.atomic():
                user.save(update_fields=account.Meta.fields)
                audit(user,'account.details_updated',user)
        except IntegrityError:
            account.add_error('username','This username is already in use.')
        else:
            messages.success(request,'Account details saved.')
            return redirect('workspace_settings')
    return page(request,'workspace_settings.html','Settings',settings_page=True,account_form=account,gym_form=gym)


def brand_logo(request,mode):
    if mode not in ('light','dark'):
        raise Http404
    encoded = GymProfile.objects.filter(pk=1).values_list(mode+'_logo',flat=True).first()
    if encoded:
        response = HttpResponse(base64.b64decode(encoded),content_type='image/png')
    else:
        response = redirect(static(f'brand/fat2fit-{mode}.webp'))
    response['Cache-Control']='no-cache'
    return response
