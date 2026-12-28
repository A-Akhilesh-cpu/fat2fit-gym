from datetime import timedelta

from django import forms
from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.utils import timezone

from django.db.models import Q
from .payroll import slot_at
from .models import BiometricMapping, Trainer, TrainerVisit, StaffReaderLink, StaffShift
from .services import audit


class StaffLinkForm(forms.ModelForm):
    class Meta:
        model = StaffReaderLink
        fields = ['reader', 'user', 'trainer', 'code']
        labels = {'user': 'Staff account', 'code': 'User ID on machine'}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['trainer'].queryset = Trainer.objects.filter(active=True)
        self.fields['reader'].label_from_instance = lambda reader: reader.device
        self.fields['user'].queryset = get_user_model().objects.filter(is_active=True, is_superuser=False)
        self.fields['user'].label_from_instance = lambda user: user.username

    def clean(self):
        data = super().clean()
        if bool(data.get('user')) == bool(data.get('trainer')):
            raise forms.ValidationError('Choose either a staff account or a trainer.')
        if data.get('reader') and BiometricMapping.objects.filter(
                device=data['reader'].device, employee_code=data.get('code')).exists():
            self.add_error('code', 'This machine ID belongs to a member.')
        return data


@transaction.atomic
def change_link(request, form):
    if request.POST.get('action') == 'unlink_staff':
        link = StaffReaderLink.objects.filter(pk=request.POST.get('link')).first()
        if link:
            audit(request.user, 'staff.reader_unlinked', link, {'staff': link.user_id, 'trainer': link.trainer_id})
            link.delete()
        return True
    if form.is_valid():
        try:
            with transaction.atomic():
                link = form.save()
                audit(request.user, 'staff.reader_linked', link, {'staff': link.user_id, 'trainer': link.trainer_id, 'reader': link.reader_id})
                return True
        except IntegrityError:
            form.add_error(None, 'This account or machine ID is already linked.')
    return False


def active_links(reader):
    reserved = BiometricMapping.objects.filter(device=reader.device).values('employee_code')
    return StaffReaderLink.objects.filter(
        Q(user__is_active=True, user__is_superuser=False) | Q(trainer__active=True),
        reader=reader).exclude(code__in=reserved)


def record_scan(reader, link, when):
    # The sync endpoint already locks each link and sorts punches.
    if when <= max(reader.paired_at, link.linked_at) or (link.last_scan and when <= link.last_scan):
        return 0
    stamp = timezone.localtime(when).replace(second=0, microsecond=0)
    if link.user_id:
        user = get_user_model().objects.select_for_update().filter(
            pk=link.user_id, is_active=True, is_superuser=False).first()
        if not user:
            return 0
        person = {'user': user}
    else:
        trainer = Trainer.objects.select_for_update().filter(
            pk=link.trainer_id, active=True, start__lte=stamp.date()).first()
        if not trainer:
            return 0
        person = {'trainer': trainer}
    link.last_scan = when
    link.save(update_fields=['last_scan'])
    key = dict(**person, day=stamp.date(), slot=slot_at(stamp))
    shift = StaffShift.objects.select_for_update().filter(**key).first()
    if not shift:
        shift = StaffShift.objects.create(**key, started=stamp)
        if link.trainer_id:
            TrainerVisit.objects.get_or_create(trainer=trainer, day=shift.day, batch=shift.slot,
                                               defaults={'recorded_by':reader.owner})
        action = 'staff.check_in'
    elif not shift.ended and stamp >= shift.started + timedelta(minutes=5):
        shift.ended = stamp
        shift.save(update_fields=['ended'])
        action = 'staff.check_out'
    else:
        return 0
    audit(link.user or reader.owner, action, shift, {'reader':reader.pk, 'source':'machine', 'trainer':link.trainer_id})
    return 1
