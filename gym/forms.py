import base64
import uuid
from io import BytesIO
from decimal import Decimal
from PIL import Image, ImageOps
from django import forms
from django.core import signing
from django.core.files.base import ContentFile
from django.contrib.auth.forms import UserCreationForm
from django.contrib.auth import get_user_model
from django.utils import timezone
from .models import Member, Lead, Plan, Payment, Measurement, Announcement, active_member_ids


DATE = {'type':'date'}


class BackupForm(forms.Form):
    request_key = forms.UUIDField(widget=forms.HiddenInput)


class AnnouncementMemberField(forms.ModelMultipleChoiceField):
    def label_from_instance(self, member):
        return f'{member.name} · #{member.member_number} · {member.phone} · {member.get_batch_display()}'


class AnnouncementForm(forms.Form):
    request_key = forms.UUIDField(widget=forms.HiddenInput, initial=uuid.uuid4)
    channel = forms.ChoiceField(choices=[('whatsapp', 'WhatsApp')])
    audience = forms.ChoiceField(choices=Announcement.AUDIENCES, initial='all', label='Who should receive this?')
    selected_members = AnnouncementMemberField(queryset=Member.objects.none(), required=False, widget=forms.CheckboxSelectMultiple,
                                               label='Choose members', help_text='Used only for Selected active members. Names, member numbers and phone numbers help identify the right person.')
    message = forms.CharField(max_length=3000, widget=forms.Textarea(attrs={'rows':5, 'placeholder':'Example: The gym is closed today. We will reopen tomorrow at the usual time.'}))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from django.db.models import Q
        today = timezone.localdate()
        active = Member.objects.filter(archived=False,pk__in=active_member_ids(today)).values('pk')
        self.active_members = Member.objects.filter(pk__in=active).order_by('name','pk')
        self.fields['selected_members'].queryset = Member.objects.filter(Q(pk__in=active) | Q(pk__in=self.initial.get('selected_members', []))).order_by('name','pk')

    def clean(self):
        data = super().clean()
        if data.get('audience') == 'selected':
            selected = data.get('selected_members')
            if selected is not None and not selected.exists():
                self.add_error('selected_members', 'Choose at least one active member.')
            elif selected is not None and selected.exclude(pk__in=self.active_members).exists():
                self.add_error('selected_members', 'Some selected members are no longer active. Uncheck them before saving.')
        else:
            data['selected_members'] = Member.objects.none()
        return data


class PhotoUploadMixin:
    @property
    def retry_photo(self):
        # Only return the resized JPEG from this submission, never a stored photo.
        photo = getattr(self, 'cleaned_data', {}).get('photo')
        if self.files.get('photo') and isinstance(photo, ContentFile):
            return base64.b64encode(photo.file.getvalue()).decode('ascii')

    def clean_photo(self):
        photo = self.cleaned_data.get('photo')
        if not photo or not hasattr(photo, 'content_type'):
            return photo
        if photo.size > 5 * 1024 * 1024:
            raise forms.ValidationError('Choose a photo smaller than 5 MB.')
        try:
            with Image.open(photo) as im:
                if im.width * im.height > 20000000:
                    raise ValueError()
                im = ImageOps.exif_transpose(im).convert('RGB')
                im.thumbnail((self.photo_dimension,self.photo_dimension))
                while True:
                    for quality in (85, 75, 65, 55):
                        output = BytesIO()
                        im.save(output, 'JPEG', quality=quality, optimize=True)
                        if not self.photo_max_bytes or output.tell() <= self.photo_max_bytes:
                            break
                    if not self.photo_max_bytes or output.tell() <= self.photo_max_bytes:
                        break
                    im = im.resize((max(1, im.width * 4 // 5), max(1, im.height * 4 // 5)), Image.Resampling.LANCZOS)
            return ContentFile(output.getvalue(), name=f'{uuid.uuid4().hex}.jpg')
        except Exception:
            raise forms.ValidationError('Use a readable JPEG, PNG or WebP image up to 20 megapixels.') from None


class PhotoForm(PhotoUploadMixin, forms.ModelForm):
    photo_dimension = 1200
    photo_max_bytes = None
    def clean_phone(self):
        phone = self.cleaned_data['phone'].strip()
        if getattr(self.instance,'legacy_status','') and not self.fields['phone'].required and phone == self.instance.phone:
            return phone
        if not phone and not self.fields['phone'].required:
            return phone
        if not phone.replace('+','',1).replace(' ','').isdigit() or not 8 <= len(phone) <= 20:
            raise forms.ValidationError('Enter a valid phone number.')
        return phone

class MemberForm(PhotoForm):
    photo_dimension = 600
    photo_max_bytes = 100000
    class Meta:
        model = Member
        fields = ['name','phone','email','no_whatsapp','photo','location','batch','member_number','dob','gender','blood_group','height_cm','weight_kg','health_notes','suggestions']
        widgets = {'dob':forms.DateInput(attrs=DATE), 'suggestions':forms.Textarea(attrs={'rows':3}), 'health_notes':forms.Textarea(attrs={'rows':3}), 'photo':forms.FileInput(attrs={'accept':'image/jpeg,image/png,image/webp','capture':'user'})}
        labels = {'location':'Address / area', 'dob':'Date of birth', 'height_cm':'Height (cm)', 'weight_kg':'Weight (kg)', 'health_notes':'Health / injury information'}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if 'phone' in self.fields:
            self.fields['phone'].required = True
        if self.instance.legacy_status or self.instance.legacy_data.get('promised_date'):
            self.add_promise_field()
        if 'member_number' in self.fields:
            self.fields['member_number'].disabled = True
            if self.instance.legacy_status and not self.instance.converted_at:
                self.fields['member_number'].label = 'Old client ID'
        if self.instance.legacy_status:
            for name, field in self.fields.items():
                if not self.instance.converted_at and name not in ('name', 'member_number'):
                    field.required = False
            if 'member_number' in self.fields:
                dates = self.instance.legacy_dates
                for key, label, initial in (
                    ('legacy_joined_on', 'Original joining date', dates['joined']),
                    ('legacy_plan_start', 'Previous software package start date', dates['start']),
                    ('legacy_end_date', 'Previous software package end date', dates['end']),
                ):
                    self.fields[key] = forms.DateField(
                        label=label, required=False, initial=initial, disabled=key=='legacy_plan_start',
                        widget=forms.DateInput(format='%Y-%m-%d', attrs=DATE))
                    if self.is_bound and self.add_prefix(key) not in self.data:
                        self.fields[key].disabled=True
                if dates['joined'] and not self.instance.legacy_joined_on:
                    self.fields['legacy_joined_on'].help_text='First recorded package start. Adjust if the member joined earlier.'
                for key, label in [('anniversary','Anniversary'), ('remark','Previous software remark')]:
                    self.fields[key] = forms.CharField(label=label, required=False,
                        initial=self.instance.legacy_data.get(key, ''), max_length=500)

    def add_promise_field(self):
        self.fields['promised_date'] = forms.DateField(
            label='Promised payment date', required=False,
            initial=self.instance.legacy_data.get('promised_date'),
            widget=forms.DateInput(format='%Y-%m-%d', attrs=DATE),
            help_text='Optional. Records a payment promise without creating a charge.')

    def clean(self):
        values = super().clean()
        start = values.get('legacy_plan_start')
        end = values.get('legacy_end_date')
        joined = values.get('legacy_joined_on')
        if end and start and end < start:
            self.add_error('legacy_end_date', 'End date cannot be before the package start date.')
        elif end and joined and end < joined:
            self.add_error('legacy_end_date', 'End date cannot be before the joining date.')
        return values

    def save(self, commit=True):
        if 'promised_date' in self.cleaned_data and self.add_prefix('promised_date') in self.data:
            promise = self.cleaned_data['promised_date']
            if promise:
                self.instance.legacy_data['promised_date'] = promise.isoformat()
            else:
                self.instance.legacy_data.pop('promised_date', None)
        if self.instance.legacy_status and 'legacy_joined_on' in self.cleaned_data:
            self.instance.legacy_joined_on = self.cleaned_data['legacy_joined_on']
            end = self.cleaned_data.get('legacy_end_date')
            if end:
                self.instance.legacy_data['legacy_end_date'] = end.isoformat()
            else:
                self.instance.legacy_data.pop('legacy_end_date', None)
            self.instance.legacy_data = {**self.instance.legacy_data,
                **{key:self.cleaned_data[key] for key in ('email','anniversary','remark')}}
        return super().save(commit=commit)

    def clean_dob(self):
        value = self.cleaned_data['dob']
        if value and (value.year < 1900 or value > timezone.localdate()):
            raise forms.ValidationError('Enter a valid birth date.')
        return value

    def clean_height_cm(self):
        value=self.cleaned_data['height_cm']
        if value is not None and not 30 <= value <= 300:
            raise forms.ValidationError('Enter height between 30 and 300 cm.')
        return value

    def clean_weight_kg(self):
        value=self.cleaned_data['weight_kg']
        if value is not None and not 1 <= value <= 600:
            raise forms.ValidationError('Enter weight between 1 and 600 kg.')
        return value


class LeadForm(PhotoForm):
    photo_dimension = 600
    photo_max_bytes = 100000

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['phone'].required = True
        if self.instance._state.adding:
            self.instance.batch = ''
            for key in ('email','no_whatsapp','goal','next_call','notes'):
                self.fields.pop(key)

    class Meta:
        model=Lead
        fields=['name','phone','photo','interested_plan','email','no_whatsapp','goal','next_call','notes']
        widgets={'next_call':forms.DateInput(attrs=DATE),'notes':forms.Textarea(attrs={'rows':3}), 'photo':forms.FileInput(attrs={'accept':'image/jpeg,image/png,image/webp','capture':'user'})}


class StaffMemberDetailsForm(MemberForm):
    class Meta(MemberForm.Meta):
        fields = ('name', 'phone', 'email', 'no_whatsapp', 'location', 'batch',
                  'dob', 'gender', 'blood_group', 'height_cm', 'weight_kg')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # MemberForm adds legacy fields dynamically. Keep imported records intact.
        for key in list(self.fields):
            if key not in self.Meta.fields:
                self.fields.pop(key)
            elif not self.initial.get(key) and key not in ('name', 'phone'):
                self.fields[key].required = False


class MemberPhotoForm(MemberForm):
    class Meta(MemberForm.Meta):
        fields = ['photo']
        help_texts = {'photo':'Take or upload a clear face photo. Saved as JPEG, up to 600 pixels and 100 KB. Member ID and history stay unchanged.'}

    def clean_photo(self):
        if not self.files.get('photo'):
            raise forms.ValidationError('Take or choose a new photo before saving.')
        return super().clean_photo()


class MeasurementForm(PhotoForm):
    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs)
        extra=['neck','shoulder','chest_expanded','forearm','upper_abs','lower_abs','calf']
        if not self.instance.member_id or self.instance.member.section!='spt':
            for name in extra:self.fields.pop(name+'_cm',None)
        else:
            self.fields['chest_cm'].label='Chest normal (cm)'
            self.fields['arm_cm'].label='Upper arm (cm)'

    request_key = forms.UUIDField(widget=forms.HiddenInput)

    class Meta:
        model = Measurement
        fields = ['day','weight_kg','height_cm','waist_cm','chest_cm','hips_cm','arm_cm','thigh_cm','neck_cm','shoulder_cm','chest_expanded_cm','forearm_cm','upper_abs_cm','lower_abs_cm','calf_cm','photo','notes']
        labels = {'day':'Measurement date', 'weight_kg':'Weight (kg)', 'height_cm':'Height (cm)',
                  'waist_cm':'Waist (cm)', 'chest_cm':'Chest (cm)', 'hips_cm':'Hips (cm)',
                  'arm_cm':'Arm (cm)', 'thigh_cm':'Thigh (cm)', 'photo':'Progress photo (optional)'}
        widgets = {'day':forms.DateInput(attrs=DATE), 'notes':forms.Textarea(attrs={'rows':3}),
                   'photo':forms.FileInput(attrs={'accept':'image/jpeg,image/png,image/webp'})}

    def clean_day(self):
        day = self.cleaned_data['day']
        if day > timezone.localdate():
            raise forms.ValidationError('Measurement date cannot be in the future.')
        if self.instance.member_id and day < self.instance.member.dob:
            raise forms.ValidationError('Measurement date cannot be before the member’s birth date.')
        return day

    def clean(self):
        data = super().clean()
        for field, lower, upper in [('weight_kg',1,600), ('height_cm',30,300),
                                    *[(name,1,300) for name in ['waist_cm','chest_cm','hips_cm','arm_cm','thigh_cm','neck_cm','shoulder_cm','chest_expanded_cm','forearm_cm','upper_abs_cm','lower_abs_cm','calf_cm']]]:
            value = data.get(field)
            if value is not None and not lower <= value <= upper:
                self.add_error(field, f'Enter a value between {lower} and {upper}.')
        return data


class MeasurementStatusForm(forms.Form):
    action = forms.ChoiceField(choices=[('incorrect','Mark as incorrect'), ('restore','Restore')], widget=forms.HiddenInput)
    version = forms.IntegerField(min_value=0, widget=forms.HiddenInput)
    reason = forms.CharField(max_length=500, widget=forms.Textarea(attrs={'rows':3}), label='Reason for this change')


class PlanForm(forms.Form):
    field_order = ['name', 'category', 'days', 'session_limit', 'price']
    session_limit=forms.IntegerField(min_value=0,initial=0,required=False,label='SPT sessions')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.initial.get('category') == 'fitness' and self.initial.get('includes_pt'):
            self.initial = {**self.initial, 'category': 'combo'}

    def clean(self):
        data=super().clean()
        # A combo grants gym access and coaching for the same membership period.
        category = data.get('category')
        data['includes_pt'] = category in ('combo', 'spt')
        if category == 'combo':
            data['category'] = 'fitness'
        data['session_limit']=(data.get('session_limit') or 0) if data.get('category')=='spt' else 0
        if data.get('category') == 'pt' and data.get('price') == 0 and data.get('available', True):
            self.add_error('price', 'Set a positive PT price before enabling sales.')
        if data.get('category') == 'pt' and data.get('days') and data['days'] not in Plan.PT_DAYS and data.get('available', True):
            self.add_error('days', 'Choose 30, 60, 90, 180 or 360 days for PT.')
        if data.get('category')=='spt' and not data['session_limit']:
            self.add_error('session_limit','Enter the number of SPT sessions.')
        if data.get('category')=='spt':data['days']=1
        elif not data.get('days'):self.add_error('days','Enter the approved number of days.')
        return data

    name=forms.CharField(max_length=100)
    category=forms.ChoiceField(choices=[
        ('fitness', 'Fitness'), ('pt', 'Personal training'), ('combo', 'PT + GT'),
        ('spt', 'Super Personal Training'), ('locker', 'Locker'),
    ])
    days=forms.IntegerField(min_value=1,max_value=3660,required=False,help_text='One month = 30 days. Enter the approved duration for other plans.')
    price=forms.DecimalField(min_value=0,max_value=10000000,decimal_places=2,label='Catalogue price (₹)')


class QuickPlanForm(forms.Form):
    # Only duration and price come from the desk. The section determines the rest.
    modes = {
        'gt': ('GT', 'fitness', False),
        'pt': ('PT', 'pt', False),
        'combo': ('GT + PT', 'fitness', True),
        'strength': ('Strength', 'fitness', False),
        'spt': ('SPT', 'spt', True),
        'locker': ('Locker', 'locker', False),
    }
    days = forms.IntegerField(min_value=1, max_value=3660, label='Days')
    price = forms.DecimalField(min_value=0, max_value=10000000, decimal_places=2, label='Rate (₹)')

    def __init__(self, group, data=None):
        super().__init__(data, prefix=group)
        self.group = group
        self.existing = None
        if group == 'spt':
            del self.fields['days']
            self.fields['session_limit'] = forms.IntegerField(min_value=1, max_value=2147483647, label='Sessions')
            self.order_fields(['session_limit', 'price'])
        elif group == 'pt':
            self.fields['days'] = forms.TypedChoiceField(
                label='Days', coerce=int,
                choices=[('', 'Choose duration')] + [
                    (days, f"{days} days · {days // 30} month{'s' if days > 30 else ''}")
                    for days in Plan.PT_DAYS
                ],
            )

    def clean(self):
        data = super().clean()
        label, category, coached = self.modes[self.group]
        if category == 'pt' and data.get('price') == 0:
            self.add_error('price', 'Set a positive PT price before enabling sales.')
        field = 'session_limit' if category == 'spt' else 'days'
        duration = data.get(field)
        if not duration:
            return data
        matches = Plan.objects.filter(category=category, **{field: duration}).exclude(
            name='Previous software · ' + category, available=False)
        self.existing = next((p for p in matches if p.catalogue_group == self.group), None)
        if self.existing:
            self.add_error(field, 'This duration already exists. Edit the existing plan to change its rate.')
            return data
        if category == 'spt':
            term = f'{duration} sessions'
        elif duration % 30 == 0:
            term = f"{duration // 30} Month{'s' if duration > 30 else ''}"
        else:
            term = f"{duration} Day{'s' if duration > 1 else ''}"
        data.update(name=f'{label} · {term}', category=category, includes_pt=coached,
                    days=data.get('days', 1), session_limit=data.get('session_limit', 0))
        return data


class PlanEditForm(PlanForm):
    available=forms.BooleanField(required=False,label='Available for new purchases and renewals')
    reason=forms.CharField(max_length=300,label='Reason for this change')
    original=forms.CharField(widget=forms.HiddenInput)


class TrainerChoice(forms.ModelChoiceField):
    def label_from_instance(self, obj):
        return f'{obj.name} · #{obj.pk}'


def trainer_field():
    from .models import Trainer
    return TrainerChoice(queryset=Trainer.objects.filter(active=True).order_by('name','pk'),
                         required=False, label='Assign personal trainer', empty_label='Unassigned')


class MembershipForm(forms.Form):
    locker_number=forms.CharField(max_length=30,required=False,label="Locker number (locker packages only)")
    plan=forms.ModelChoiceField(queryset=Plan.for_sale())
    trainer=trainer_field()
    start=forms.DateField(widget=forms.DateInput(attrs=DATE),help_text='Initial purchase: confirmed first workout date. Renewals: calculated from attendance.')
    price=forms.DecimalField(min_value=0,max_value=10000000,decimal_places=2,label='Agreed price (₹)',help_text='Enter a reason if the agreed price differs from the catalogue.')
    paid=forms.DecimalField(min_value=0,max_value=10000000,decimal_places=2,label='Received now (₹)',initial=0)
    method=forms.ChoiceField(choices=Payment.METHODS)
    due_date=forms.DateField(required=False,widget=forms.DateInput(attrs=DATE),label='Balance promised by')
    reason=forms.CharField(required=False,max_length=300,label='Reason for price change')
    request_key=forms.UUIDField(widget=forms.HiddenInput)
    catalogue=forms.CharField(widget=forms.HiddenInput)

    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs)
        from .services import edit_snapshot
        self.initial.setdefault('catalogue',signing.dumps({str(plan.pk):edit_snapshot(plan) for plan in self.fields['plan'].queryset},salt='purchase-catalogue'))

    def clean(self):
        data=super().clean()
        plan = data.get('plan')
        if plan and plan.category == 'pt' and self.add_prefix('months') in self.data:
            raise forms.ValidationError('PT plans changed. Reload and choose a fixed duration.')
        if plan and data.get('price') is not None and data['price'] * 100 != plan.price_paise:
            self.fields['reason'].required = True
            if 'reason' in data and not data['reason']:
                self.add_error('reason', 'Record a reason for changing the price.')
        if data.get('plan') and data.get('catalogue'):
            from .services import edit_snapshot
            try:snapshot=signing.loads(data['catalogue'],salt='purchase-catalogue',max_age=86400)
            except signing.BadSignature:raise forms.ValidationError('The plan selection expired. Reload and review available packages.') from None
            if snapshot.get(str(data['plan'].pk))!=edit_snapshot(data['plan']):
                raise forms.ValidationError('This package changed since the form was opened. Reload and review its current price and duration.')
        return data


class PaymentForm(forms.Form):
    amount=forms.DecimalField(min_value=Decimal('0.01'),max_value=10000000,decimal_places=2,label='Amount received (₹)')
    date=forms.DateField(widget=forms.DateInput(attrs=DATE),initial=timezone.localdate)
    method=forms.ChoiceField(choices=Payment.METHODS)
    note=forms.CharField(required=False,max_length=300)
    request_key=forms.UUIDField(widget=forms.HiddenInput)


class PaymentCorrectionForm(forms.Form):
    amount=forms.DecimalField(min_value=Decimal('0.01'),max_value=10000000,decimal_places=2,label='Correct amount received (₹)')
    date=forms.DateField(widget=forms.DateInput(attrs=DATE),label='Actual received date')
    method=forms.ChoiceField(choices=Payment.METHODS)
    note=forms.CharField(required=False,max_length=300)
    due_date=forms.DateField(required=False,widget=forms.DateInput(attrs=DATE),label='Balance promised by',help_text='Required if this correction reopens a balance and no promised date exists.')
    reason=forms.CharField(max_length=300,label='Why is this entry being corrected?')
    original=forms.CharField(widget=forms.HiddenInput)


class ReportForm(forms.Form):
    kind=forms.ChoiceField(choices=[('collections','Collections'),('dues','Pending balances'),('memberships','Memberships'),('attendance','Attendance'),('members','Members')],label='Report')
    from_date=forms.DateField(required=False,widget=forms.DateInput(attrs=DATE))
    to_date=forms.DateField(required=False,widget=forms.DateInput(attrs=DATE))

    def clean(self):
        data=super().clean()
        if data.get('from_date') and data.get('to_date') and data['from_date']>data['to_date']:
            raise forms.ValidationError('From date must be on or before To date.')
        return data


class AttendanceForm(forms.Form):
    member=forms.ModelChoiceField(queryset=Member.objects.filter(Member.registered,section='normal',archived=False).order_by('name'))
    day=forms.DateField(widget=forms.DateInput(attrs=DATE),initial=timezone.localdate)
    check_in=forms.TimeField(widget=forms.TimeInput(attrs={'type':'time'}))
    pt_session=forms.BooleanField(required=False,label='This visit includes personal training',help_text='Needed as attendance evidence for PT renewal.')
    note=forms.CharField(required=False,max_length=300,label='Manual entry / correction reason')


class StaffPhotoMixin(PhotoUploadMixin):
    photo_dimension = 400
    photo_max_bytes = 80000


class AccountForm(UserCreationForm):
    class Meta:
        model=get_user_model()
        fields=['username','first_name','password1','password2']


class StaffAccountForm(StaffPhotoMixin, AccountForm):
    photo = forms.ImageField(label="Staff photo")


class WhatsAppWordingForm(forms.Form):
    kind = forms.ChoiceField(choices=[('welcome','Welcome'), ('birthday','Birthday'), ('expiry','Expiry'), ('plan','Plan confirmation'), ('spt_plan','SPT package confirmation')])
    message = forms.CharField(max_length=3000)

    def clean(self):
        import re
        from .message_templates import PRESETS
        data = super().clean()
        if data.get('kind') and data.get('message'):
            unknown = set(re.findall(r'\[([^\[\]]+)\]', data['message'])) - set(PRESETS[data['kind']]['tokens'])
            if unknown:
                self.add_error('message', 'Unknown automatic field: ' + ', '.join(sorted(unknown)))
        return data

class FeedbackForm(forms.Form):
    kind = forms.ChoiceField(choices=[('feedback','General feedback'),('complaint','Complaint')])
    anonymous = forms.BooleanField(required=False, label='Keep the member anonymous', help_text='No member link will be saved. Do not include their name, phone or identifying details in the message. The staff account recording this will still be logged.')
    member = forms.ModelChoiceField(queryset=Member.objects.filter(Member.registered).order_by('name','member_number'), required=False)
    message = forms.CharField(max_length=3000, widget=forms.Textarea(attrs={'rows':5}), label='Feedback / complaint details')
    cleanliness = forms.TypedChoiceField(coerce=int, empty_value=None, required=False, choices=[('','Not rated')]+[(i,str(i)) for i in range(1,6)], label='Cleanliness (1–5)')
    equipment = forms.TypedChoiceField(coerce=int, empty_value=None, required=False, choices=[('','Not rated')]+[(i,str(i)) for i in range(1,6)], label='Equipment (1–5)')
    trainers = forms.TypedChoiceField(coerce=int, empty_value=None, required=False, choices=[('','Not rated')]+[(i,str(i)) for i in range(1,6)], label='Trainers (1–5)')
    request_key = forms.UUIDField(widget=forms.HiddenInput)

    def clean(self):
        data = super().clean()
        if data.get('anonymous'):
            data['member'] = None
        elif not data.get('member'):
            self.add_error('member','Choose a member or select anonymous.')
        return data


class FeedbackStatusForm(forms.Form):
    status = forms.ChoiceField(choices=[('open','Open'),('in_progress','In progress'),('resolved','Resolved')])
    note = forms.CharField(max_length=1000, widget=forms.Textarea(attrs={'rows':3}), label='Action taken / reason for this update')
    version = forms.IntegerField(min_value=0, widget=forms.HiddenInput)
