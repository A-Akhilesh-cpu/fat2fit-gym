from .section_permissions import SECTION_LABELS
import uuid
from datetime import datetime, timedelta
from django.conf import settings
from django.db import models
from django.db.models import Q, Sum, Count, F
from django.utils import timezone


def photo_path(instance, filename):
    return f'{uuid.uuid4().hex}.jpg'


class StaffPortrait(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='staff_portrait')
    photo = models.ImageField(upload_to=photo_path)


class PersonFields(models.Model):
    email = models.EmailField(blank=True)
    no_whatsapp = models.BooleanField(default=False, verbose_name="No WhatsApp on this number")
    name = models.CharField(max_length=120)
    phone = models.CharField(max_length=20, blank=True)
    location = models.CharField(max_length=250)
    photo = models.ImageField(upload_to=photo_path)
    batch = models.CharField(max_length=10, choices=[('morning', 'Morning'), ('evening', 'Evening')], default='morning')
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        abstract = True

    def __str__(self):
        return self.name


class MemberSequence(models.Model):
    last_number = models.PositiveIntegerField(default=0)


class VisibleMembers(models.Manager):
    def get_queryset(self):
        return super().get_queryset().filter(deleted_at__isnull=True)


class Member(PersonFields):
    deleted_at = models.DateTimeField(null=True, editable=False)
    objects = VisibleMembers()

    registered = Q(legacy_status='') | Q(converted_at__isnull=False)
    previous_number = models.PositiveIntegerField(null=True, blank=True, editable=False)

    @classmethod
    def next_number(cls, *, allocate=False):
        # Allocate only in the same transaction as the registration or conversion.
        if allocate:
            counter, _ = MemberSequence.objects.select_for_update().get_or_create(pk=1)
            last = counter.last_number
        else:
            last = MemberSequence.objects.filter(pk=1).values_list('last_number', flat=True).first() or 0
        roster = cls._base_manager.filter(cls.registered)
        number = last + 1
        while roster.filter(member_number=number).exists():
            number += 1
        if allocate:
            counter.last_number = number
            counter.save(update_fields=['last_number'])
        return number


    converted_at = models.DateTimeField(null=True, blank=True)
    legacy_joined_on = models.DateField(null=True, blank=True)
    legacy_status = models.CharField(max_length=20, blank=True, db_index=True)
    legacy_data = models.JSONField(default=dict, blank=True)
    section = models.CharField(max_length=10,choices=[("normal","Normal gym"),("spt","SPT")],default="normal")
    member_number = models.PositiveIntegerField()
    dob = models.DateField(null=True)
    blood_group = models.CharField(max_length=3, blank=True,
        choices=[(group, group) for group in ('A+', 'A-', 'B+', 'B-', 'AB+', 'AB-', 'O+', 'O-')])
    gender = models.CharField(max_length=20, choices=[('male','Male'), ('female','Female'), ('other','Other')])
    emergency_contact = models.CharField(max_length=100)
    height_cm = models.DecimalField(max_digits=5, decimal_places=1, null=True)
    weight_kg = models.DecimalField(max_digits=5, decimal_places=1, null=True)
    health_notes = models.TextField(max_length=3000, help_text='Enter None if no known health issues or injuries were reported.')
    suggestions = models.TextField(max_length=3000, blank=True)
    archived = models.BooleanField(default=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['member_number'], name='registered_number_unique',
                                    condition=Q(legacy_status='') | Q(converted_at__isnull=False)),
            models.UniqueConstraint(fields=['member_number'], name='old_client_number_unique',
                                    condition=~Q(legacy_status='') & Q(converted_at__isnull=True)),
        ]
        permissions = [('operate_members','Register and view members'), ('operate_leads','Manage leads'), ('receive_payments','Record payments and memberships'), ('record_attendance','Record attendance'), ('view_finance','View collections and dues')] + list(SECTION_LABELS.items())

    @property
    def legacy_dates(self):
        def parse(value):
            if not value:
                return None
            for fmt in ('%Y-%m-%d', '%d-%b-%Y'):
                try:
                    return datetime.strptime(str(value).strip(), fmt).date()
                except ValueError:
                    continue
            return None

        info = self.legacy_data or {}
        reports = info.get('reports', {})
        history = [(parse(row.get('start')), parse(row.get('end')))
                   for row in info.get('history', [])]
        current = [(parse(row.get('START DATE')), parse(row.get('END DATE')))
                   for row in reports.get(self.legacy_status + ' Members', [])]
        starts = [start for start, end in history + current if start and (not end or start <= end)]
        joined = self.legacy_joined_on or min(starts, default=None)
        start = end = None
        for rows in (current, history):
            valid = [(a,b) for a,b in rows if a and b and a <= b]
            if valid:
                start, end = max(valid, key=lambda pair: (pair[1], pair[0]))
                break
        return {'joined': joined, 'start': start,
                'end': parse(info.get('legacy_end_date')) or end}

    @property
    def unassigned_status(self):
        return 'No membership' if self.converted_at else self.legacy_status or 'No membership'

    @property
    def has_active_plan(self):
        return any(plan.status == 'Active' for plan in self.memberships.all())

    @property
    def can_convert(self):
        if self.archived or self.converted_at or not self.legacy_status:
            return False
        return self.status in ('Active', 'Inactive')

    @property
    def status(self):
        if self.archived:
            return 'Archived'
        if hasattr(self, 'list_active') and hasattr(self, 'list_has_package'):
            if self.list_active:
                return 'Active'
            return 'Inactive' if self.list_has_package else self.unassigned_status
        today = timezone.localdate()
        if active_member_ids(today).filter(member_id=self.pk).exists():
            return 'Active'
        relevant=self.memberships.filter(category='spt') if self.section=='spt' else self.memberships.exclude(category='spt')
        return 'Inactive' if relevant.exists() else self.unassigned_status


class Lead(PersonFields):
    interested_plan = models.CharField(max_length=160)
    goal = models.CharField(max_length=160, blank=True)
    next_call = models.DateField(null=True, blank=True)
    notes = models.TextField(max_length=3000, blank=True)
    member = models.OneToOneField(Member, null=True, blank=True, on_delete=models.PROTECT, related_name='source_lead')


class TrainingPackage:
    @property
    def display_name(self):
        name = self.plan_name if hasattr(self, 'plan_name') else self.name
        if self.category == 'fitness':
            prefix = 'Gym with PT' if self.includes_pt else 'General'
            for months in (1, 2, 3, 6, 12):
                if name == f'{prefix} {months}M':
                    kind = 'GT + PT' if self.includes_pt else 'GT'
                    return f"{kind} · {months} Month{'s' if months > 1 else ''}"
        return name

    @property
    def is_coached(self):
        return self.category in ('pt', 'spt') or (self.category == 'fitness' and self.includes_pt)


class Plan(TrainingPackage, models.Model):
    PT_DAYS = (30, 60, 90, 180, 360)
    name = models.CharField(max_length=100, unique=True)
    category = models.CharField(max_length=10, choices=[('fitness','Fitness'), ('pt','Personal training'), ('spt','Super Personal Training'), ('locker','Locker')])
    session_limit = models.PositiveIntegerField(default=0)
    includes_pt = models.BooleanField(default=False)
    days = models.PositiveIntegerField()
    price_paise = models.PositiveBigIntegerField()
    available = models.BooleanField(default=True)

    class Meta:
        constraints = [models.CheckConstraint(condition=Q(days__gte=1, days__lte=3660), name='plan_days_valid')]

    @property
    def catalogue_group(self):
        if self.category != 'fitness':
            return self.category
        if self.includes_pt:
            return 'combo'
        return 'strength' if self.name.lower().startswith('strength') else 'gt'

    @classmethod
    def for_sale(cls):
        return cls.objects.filter(
            ~Q(category='pt') | Q(days__in=cls.PT_DAYS), available=True,
        ).order_by(
            'category', 'includes_pt', 'days', 'session_limit', 'name')

    def __str__(self):
        if self.category == 'spt':
            sessions = f'{self.session_limit} sessions'
            label = self.name if sessions in self.name else f'{self.name} · {sessions}'
            return f'{label} · No expiry'
        label = self.display_name.replace('Strength only (no treadmill/cycling)', 'Strength (No Cardio)', 1)
        return f'{label} · {self.days} days'



class CurrentSubscriptions(models.Manager):
    def get_queryset(self):
        return super().get_queryset().filter(cancelled_at__isnull=True)


class Membership(TrainingPackage, models.Model):
    trainer = models.ForeignKey('Trainer', on_delete=models.PROTECT, null=True, blank=True, related_name='packages')
    cancelled_at = models.DateTimeField(null=True,editable=False)
    objects = CurrentSubscriptions()
    history = models.Manager()

    member = models.ForeignKey(Member, on_delete=models.PROTECT, related_name='memberships')
    plan = models.ForeignKey(Plan, on_delete=models.PROTECT)
    plan_name = models.CharField(max_length=100)
    category = models.CharField(max_length=10)
    start = models.DateField()
    end = models.DateField(null=True, blank=True)
    session_limit = models.PositiveIntegerField(default=0)
    includes_pt = models.BooleanField(default=False)
    locker_number = models.CharField(max_length=30, blank=True)
    price_paise = models.PositiveBigIntegerField()
    catalogue_paise = models.PositiveBigIntegerField()
    due_date = models.DateField(null=True, blank=True)
    previous = models.OneToOneField('self', null=True, blank=True, on_delete=models.PROTECT, related_name='renewal')
    reason = models.CharField(max_length=300, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField(default=timezone.now)
    request_key = models.UUIDField(default=uuid.uuid4, unique=True)

    class Meta:
        constraints = [models.CheckConstraint(condition=Q(end__gte=models.F('start')), name='membership_dates_valid')]

    @property
    def pt_window(self):
        if self.category != 'pt' or self.cancelled_at:
            return None
        from .pt_validity import windows_for
        if not hasattr(self, '_pt_window'):
            self._pt_window = windows_for(self.member_id)[self.pk]
        return self._pt_window

    @property
    def valid_until(self):
        if hasattr(self, 'expiry_date'):
            return self.expiry_date
        return self.pt_window.end if self.pt_window else self.end

    @property
    def end_label(self):
        if self.valid_until:
            return self.valid_until.strftime('%d %b %Y')
        return 'Pending GT renewal' if self.category == 'pt' else 'No expiry'

    @property
    def sessions_remaining(self):
        if self.cancelled_at:return 0
        return max(0,self.session_limit-self.spt_visits.count())

    @property
    def paid(self):
        return self.payments.aggregate(total=Sum('amount_paise'))['total'] or 0

    @property
    def balance(self):
        return 0 if self.cancelled_at else self.price_paise - self.paid

    @property
    def status(self):
        if self.cancelled_at:
            return 'Cancelled'
        today = timezone.localdate()
        if self.category=='spt':
            return 'Upcoming' if today<self.start else ('Active' if self.sessions_remaining else 'Completed')
        if self.category == 'pt':
            return self.pt_window.status
        return 'Upcoming' if today < self.start else ('Expired' if today > self.end else 'Active')


class Payment(models.Model):
    owner_receipt_status = models.CharField(max_length=24, blank=True)
    receipt_email_status = models.CharField(max_length=24, blank=True)
    METHODS = [('cash','Cash'), ('upi','UPI'), ('card','Card'), ('bank','Bank transfer'), ('other','Other')]
    membership = models.ForeignKey(Membership, on_delete=models.PROTECT, related_name='payments')
    amount_paise = models.PositiveBigIntegerField()
    date = models.DateField(default=timezone.localdate)
    method = models.CharField(max_length=10, choices=METHODS)
    note = models.CharField(max_length=300, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField(default=timezone.now)
    request_key = models.UUIDField(unique=True, default=uuid.uuid4)

    class Meta:
        constraints = [models.CheckConstraint(condition=Q(amount_paise__gt=0), name='payment_positive')]

    @property
    def receipt(self):
        return f'F2F-{self.pk:06d}'


class Attendance(models.Model):
    member = models.ForeignKey(Member, on_delete=models.PROTECT, related_name='attendance')
    day = models.DateField(default=timezone.localdate)
    check_in = models.TimeField()
    check_out = models.TimeField(null=True, blank=True)
    pt_session = models.BooleanField(default=False, help_text='Mark only if this visit included personal training.')
    note = models.CharField(max_length=300, blank=True)
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    warnings = models.TextField(blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['member','day','check_in'], name='unique_member_checkin'), models.CheckConstraint(condition=Q(check_out__isnull=True) | Q(check_out__gte=models.F('check_in')), name='checkout_after_checkin')]


class DietPlan(models.Model):
    member = models.ForeignKey(Member, related_name='diet_plans', on_delete=models.PROTECT)
    start = models.DateField()
    state = models.JSONField()
    food_snapshot = models.JSONField(default=dict)
    member_name = models.CharField(max_length=120)
    approved = models.BooleanField(default=False)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField(default=timezone.now)
    request_key = models.UUIDField(unique=True)

    @property
    def end(self):
        return self.start + timedelta(days=6)


class Audit(models.Model):
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    action = models.CharField(max_length=80)
    object_type = models.CharField(max_length=30)
    object_id = models.PositiveBigIntegerField()
    detail = models.JSONField(default=dict)
    at = models.DateTimeField(default=timezone.now)


class AttendanceAlert(models.Model):
    attendance = models.OneToOneField(Attendance, on_delete=models.PROTECT)
    created_at = models.DateTimeField(default=timezone.now)
    reviewed_at = models.DateTimeField(null=True, blank=True)
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT)


class LoginAttempt(models.Model):
    key = models.CharField(max_length=64, unique=True)
    failures = models.PositiveIntegerField(default=0)
    blocked_until = models.DateTimeField(null=True)


class Announcement(models.Model):
    request_key = models.UUIDField(null=True, blank=True, unique=True, editable=False)
    AUDIENCES = [('all','All active members'), ('morning','Morning batch'), ('evening','Evening batch'), ('selected','Selected active members')]
    audience = models.CharField(max_length=10, choices=AUDIENCES, default='all')
    selected_members = models.ManyToManyField(Member, blank=True, related_name='announcement_drafts')
    channel = models.CharField(max_length=10, choices=[('whatsapp', 'WhatsApp'), ('sms', 'SMS')])
    message = models.TextField(max_length=3000)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField(default=timezone.now)

class WhatsAppWording(models.Model):
    kind = models.CharField(max_length=12, unique=True, choices=[('welcome','Welcome'), ('birthday','Birthday'), ('expiry','Expiry'), ('plan','Plan confirmation'), ('spt_plan','SPT package confirmation'), ('diet_lean','Lean diet'), ('diet_bulk','Bulk diet'), ('diet_loss','Fat loss diet'), ('diet_balance','Balanced diet'), ('week_lean','Lean week'), ('week_bulk','Bulk week'), ('week_loss','Fat loss week'), ('week_balance','Balanced week')])
    message = models.TextField()


class Measurement(models.Model):
    is_incorrect = models.BooleanField(default=False)
    status_version = models.PositiveIntegerField(default=0)
    member = models.ForeignKey(Member, related_name='measurements', on_delete=models.PROTECT)
    day = models.DateField(default=timezone.localdate)
    weight_kg = models.DecimalField(max_digits=5, decimal_places=1)
    height_cm = models.DecimalField(max_digits=5, decimal_places=1, null=True, blank=True)
    neck_cm = models.DecimalField(max_digits=5, decimal_places=1, null=True, blank=True)
    shoulder_cm = models.DecimalField(max_digits=5, decimal_places=1, null=True, blank=True)
    chest_expanded_cm = models.DecimalField(max_digits=5, decimal_places=1, null=True, blank=True)
    forearm_cm = models.DecimalField(max_digits=5, decimal_places=1, null=True, blank=True)
    upper_abs_cm = models.DecimalField(max_digits=5, decimal_places=1, null=True, blank=True)
    lower_abs_cm = models.DecimalField(max_digits=5, decimal_places=1, null=True, blank=True)
    calf_cm = models.DecimalField(max_digits=5, decimal_places=1, null=True, blank=True)
    waist_cm = models.DecimalField(max_digits=5, decimal_places=1, null=True, blank=True)
    chest_cm = models.DecimalField(max_digits=5, decimal_places=1, null=True, blank=True)
    hips_cm = models.DecimalField(max_digits=5, decimal_places=1, null=True, blank=True)
    arm_cm = models.DecimalField(max_digits=5, decimal_places=1, null=True, blank=True)
    thigh_cm = models.DecimalField(max_digits=5, decimal_places=1, null=True, blank=True)
    photo = models.ImageField(upload_to=photo_path, blank=True)
    notes = models.TextField(max_length=1000, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField(default=timezone.now)
    request_key = models.UUIDField(default=uuid.uuid4, unique=True)


class BackupRun(models.Model):
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    started_at = models.DateTimeField(default=timezone.now)
    finished_at = models.DateTimeField(null=True)
    status = models.CharField(max_length=10, choices=[('running','Checking'),('success','Verified'),('failed','Failed')], default='running')
    filename = models.CharField(max_length=100, blank=True)
    error = models.CharField(max_length=500, blank=True)
    request_key = models.UUIDField(default=uuid.uuid4, unique=True)


class Feedback(models.Model):
    STATUSES = [('open','Open'), ('in_progress','In progress'), ('resolved','Resolved')]
    kind = models.CharField(max_length=12, choices=[('feedback','General feedback'),('complaint','Complaint')])
    anonymous = models.BooleanField(default=False)
    member = models.ForeignKey(Member, null=True, blank=True, on_delete=models.PROTECT)
    message = models.TextField(max_length=3000)
    cleanliness = models.PositiveSmallIntegerField(null=True, blank=True)
    equipment = models.PositiveSmallIntegerField(null=True, blank=True)
    trainers = models.PositiveSmallIntegerField(null=True, blank=True)
    status = models.CharField(max_length=12, choices=STATUSES, default='open')
    version = models.PositiveIntegerField(default=0)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField(default=timezone.now)
    request_key = models.UUIDField(default=uuid.uuid4, unique=True)

    class Meta:
        constraints = [models.CheckConstraint(condition=Q(**{field+'__isnull':True}) | Q(**{field+'__gte':1,field+'__lte':5}),name='feedback_'+field+'_valid') for field in ['cleanliness','equipment','trainers']]


class SPTVisit(models.Model):
    membership = models.ForeignKey(Membership,on_delete=models.PROTECT,related_name='spt_visits')
    member = models.ForeignKey(Member,on_delete=models.PROTECT)
    day = models.DateField(default=timezone.localdate)
    batch = models.CharField(max_length=10,choices=[('morning','Morning'),('evening','Evening')])
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT)
    class Meta:
        constraints=[models.UniqueConstraint(fields=['member','day'],name='one_spt_session_daily')]

class Trainer(models.Model):
    SHIFTS = [('morning', 'Morning'), ('evening', 'Evening'), ('both', 'Both (if applicable)')]
    shift = models.CharField(max_length=10, choices=SHIFTS, default='both')
    photo = models.ImageField(upload_to=photo_path, blank=True)

    def scheduled(self, slot):
        return self.shift in ('both', slot)

    name = models.CharField(max_length=120)
    phone = models.CharField(max_length=20,blank=True)
    start = models.DateField(default=timezone.localdate)
    active = models.BooleanField(default=True)
    def __str__(self):return self.name

class TrainerVisit(models.Model):
    STATUS = [('present','Present'),('absent','Absent'),('paid_leave','Paid leave')]
    trainer = models.ForeignKey(Trainer,on_delete=models.PROTECT,related_name='visits')
    day = models.DateField(default=timezone.localdate)
    batch = models.CharField(max_length=10,choices=[('morning','Morning'),('evening','Evening')])
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT)
    status = models.CharField(max_length=12,choices=STATUS,default='present')
    reason = models.CharField(max_length=500,blank=True)
    class Meta:
        constraints=[models.UniqueConstraint(fields=['trainer','day','batch'],name='one_trainer_shift'),models.CheckConstraint(condition=Q(status__in=['present','absent','paid_leave']),name='valid_trainer_shift_status')]

class GymHoliday(models.Model):
    day = models.DateField(unique=True)
    is_working = models.BooleanField(default=False)
    title = models.CharField(max_length=150)
    announcement = models.OneToOneField(Announcement,on_delete=models.PROTECT,null=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT)

class TrainingPhoto(models.Model):
    membership = models.ForeignKey(Membership,on_delete=models.PROTECT,related_name='training_photos')
    stage = models.CharField(max_length=10,choices=[('before','Before training'),('after','After training'),('monthly','Monthly progress')])
    progress_month = models.PositiveIntegerField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['membership','progress_month'],name='one_training_photo_per_month')]

    @property
    def progress_label(self):
        if self.progress_month is None:
            return self.get_stage_display()
        return 'Joining photo' if self.progress_month == 0 else f'Month {self.progress_month}'
    photo = models.ImageField(upload_to=photo_path)
    promotional_consent = models.BooleanField(default=False)
    show_in_about = models.BooleanField(default=False)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT)
    created_at = models.DateTimeField(default=timezone.now)


def active_member_ids(day):
    live = Membership.objects.annotate(used_sessions=Count('spt_visits')).filter(
        Q(member__section='normal',category='fitness',start__lte=day,end__gte=day)|
        Q(member__section='spt',category='spt',start__lte=day,session_limit__gt=F('used_sessions'))).values('member_id')

    return Member.objects.filter(
        Q(pk__in=live) | Q(legacy_status='Active', converted_at__isnull=True, memberships__isnull=True)
    ).annotate(member_id=F('pk')).values('member_id')


class BiometricMapping(models.Model):
    device = models.CharField(max_length=100)
    employee_code = models.CharField(max_length=64)
    member = models.ForeignKey(Member, on_delete=models.PROTECT, related_name='biometric_mappings')

    finger = models.CharField(max_length=20, blank=True, default='')
    requested_at = models.DateTimeField(null=True, blank=True)
    spt_enabled_from = models.DateTimeField(default=timezone.now, db_default=models.functions.Now())
    verification_punch = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['device','employee_code'], name='unique_device_employee'),
            models.UniqueConstraint(fields=['member'], condition=~Q(finger=''), name='one_finger_per_member'),
        ]

class AttendanceReader(models.Model):
    last_connected = models.DateTimeField(null=True, blank=True)
    machine_checked = models.DateTimeField(null=True, blank=True)
    machine_online = models.BooleanField(null=True)
    last_punch_synced = models.DateTimeField(null=True, blank=True)

    @property
    def status_label(self):
        from .sync_hours import reader_open, HOURS
        if getattr(settings, 'GYM_SYNC_HOURS', False) and not reader_open(timezone.now()):
            return 'Sync paused until opening. ' + HOURS
        cutoff = timezone.now() - timedelta(minutes=3)
        if not self.last_connected:
            return "Waiting for connector"
        if self.last_connected < cutoff:
            return "Connector offline"
        if not self.machine_checked or self.machine_checked < cutoff:
            return "Connector online · Machine status unavailable"
        return "Machine online" if self.machine_online else "Machine offline · Connector online"

    device = models.CharField(max_length=100, unique=True)
    serial = models.CharField(max_length=100, unique=True)
    key_digest = models.CharField(max_length=64, unique=True)
    paired_at = models.DateTimeField(default=timezone.now)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)

class SPTDevicePunch(models.Model):
    mapping = models.ForeignKey(BiometricMapping, on_delete=models.PROTECT)
    punched_at = models.DateTimeField()
    visit = models.OneToOneField(SPTVisit, null=True, on_delete=models.PROTECT)
    reason = models.CharField(max_length=80, blank=True)
    reviewed_at = models.DateTimeField(null=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['mapping','punched_at'], name='unique_spt_device_punch')]

class FoodWeek(models.Model):
    member = models.ForeignKey(Member, on_delete=models.PROTECT, related_name='food_weeks')
    start = models.DateField()
    days = models.JSONField(default=list)
    preference = models.CharField(max_length=20, blank=True)
    allergies = models.CharField(max_length=300, blank=True)
    address = models.CharField(max_length=400, blank=True)
    contact = models.CharField(max_length=40, blank=True)
    confirmed = models.BooleanField(default=False)
    revision = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['member','start'],name='food_week_per_member')]


class FoodDrop(models.Model):
    agent_name = models.CharField(max_length=80, blank=True)
    agent_phone = models.CharField(max_length=16, blank=True)
    week = models.ForeignKey(FoodWeek,on_delete=models.CASCADE,related_name='drops')
    day = models.DateField()
    items = models.TextField()
    address = models.CharField(max_length=400)
    status = models.CharField(max_length=12,default='pending')
    reason = models.CharField(max_length=200,blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['week','day'],name='one_lunch_round_per_day')]


class GymRecipe(models.Model):
    name = models.CharField(max_length=100)
    key = models.CharField(max_length=100)
    quantity = models.FloatField()
    unit = models.CharField(max_length=12)
    kcal = models.FloatField()

    class Meta:
        constraints = [models.UniqueConstraint(fields=['key','unit'],name='gym_recipe_serving')]


class GymProfile(models.Model):
    receipt_email = models.EmailField(blank=True, help_text='Send a separate PDF copy of every new payment receipt to this inbox. Leave blank to turn off owner copies.')
    name = models.CharField(max_length=120)
    address = models.CharField(max_length=400, blank=True)
    phone = models.CharField(max_length=20, blank=True)
    whatsapp = models.CharField(max_length=20, blank=True)
    light_logo = models.TextField(blank=True)
    dark_logo = models.TextField(blank=True)

    @classmethod
    def details(cls):
        saved = cls.objects.filter(pk=1).values('name','address','phone','whatsapp').first()
        return {**settings.GYM_PROFILE, **(saved or {}), 'maps_url': cls.maps_link()}

    @staticmethod
    def maps_link():
        # The shared message footer uses the existing, PC-backup-compatible wording store.
        return WhatsAppWording.objects.filter(kind='maps_url').values_list('message', flat=True).first() or ''

class CustomDietFood(models.Model):
    data = models.JSONField()


class OwnerBackupDeadline(models.Model):
    owner = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    due = models.DateTimeField(db_index=True)


class GymAbout(models.Model):
    rules = models.TextField(blank=True, max_length=1000)
    introduction = models.TextField(blank=True, max_length=3000)
    timings = models.TextField(blank=True, max_length=500)
    facilities = models.TextField(blank=True, max_length=1500)


class AboutAsset(models.Model):
    kind = models.CharField(max_length=10, choices=[('photo', 'Photo'), ('brochure', 'Brochure')])
    content = models.BinaryField()


class StaffRate(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    daily_paise = models.PositiveBigIntegerField()


class StaffSalary(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT)
    trainer = models.ForeignKey(Trainer, null=True, on_delete=models.PROTECT)
    month = models.DateField()
    monthly_paise = models.PositiveBigIntegerField()

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(user__isnull=True) ^ Q(trainer__isnull=True), name='salary_one_person'),
            models.UniqueConstraint(fields=['user','month'], name='salary_user_month'),
            models.UniqueConstraint(fields=['trainer','month'], name='salary_trainer_month'),
        ]


class DeskContact(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    phone = models.CharField(max_length=20, blank=True)


class StaffShift(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True)
    trainer = models.ForeignKey(Trainer, on_delete=models.PROTECT, null=True)
    slot = models.CharField(max_length=10, default='legacy', choices=[('legacy','Legacy'),('morning','Morning'),('evening','Evening')])
    day = models.DateField()
    started = models.DateTimeField()
    ended = models.DateTimeField(null=True)
    daily_paise = models.PositiveBigIntegerField(null=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(user__isnull=True) ^ Q(trainer__isnull=True), name='shift_one_person'),
            models.UniqueConstraint(fields=['user','day','slot'], name='user_day_slot'),
            models.UniqueConstraint(fields=['trainer','day','slot'], name='trainer_day_slot'),
            models.CheckConstraint(condition=Q(ended__gte=F('started')), name='staff_shift_time_order'),
        ]

    @property
    def minutes(self):
        if self.ended is not None:
            return int((self.ended - self.started).total_seconds() // 60)

    @property
    def short_minutes(self):
        if self.minutes is not None:
            if self.slot != 'legacy':
                from .payroll import lost_minutes
                return sum(lost_minutes(self))
            return max(540 - self.minutes, 0)

    @property
    def deduction(self):
        if self.slot == 'legacy' and self.daily_paise is not None and self.ended is not None:
            # Round once to the nearest paisa after prorating the full shift.
            return (self.daily_paise * self.short_minutes + 270) // 540

    @property
    def payable(self):
        if self.deduction is not None:
            return self.daily_paise - self.deduction


class StaffReaderLink(models.Model):
    reader = models.ForeignKey(AttendanceReader, on_delete=models.CASCADE)
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=True, blank=True)
    trainer = models.OneToOneField(Trainer, on_delete=models.CASCADE, null=True, blank=True)
    code = models.CharField(max_length=64)
    linked_at = models.DateTimeField(default=timezone.now)
    last_scan = models.DateTimeField(null=True)

    class Meta:
        constraints = [models.CheckConstraint(condition=Q(user__isnull=True) ^ Q(trainer__isnull=True), name='reader_one_person'),
                       models.UniqueConstraint(fields=['reader', 'code'], name='unique_staff_reader_code')]

class OwnerRecovery(models.Model):
    owner = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    email = models.EmailField(blank=True)
    digest = models.CharField(max_length=64, blank=True)
    sent_at = models.DateTimeField(null=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    window_start = models.DateTimeField(null=True)
    sent_count = models.PositiveSmallIntegerField(default=0)
