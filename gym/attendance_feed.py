from datetime import time

from django.core.paginator import Paginator
from django.db.models import DateField, F, TimeField, Value
from django.db.models.functions import TruncDate, TruncTime
from django.utils import timezone

from .models import Attendance, SPTDevicePunch, SPTVisit


def recent_visits(page_number, day=None, include_spt=False):
    gym = Attendance.objects.select_related('member')
    if not include_spt:
        gym = gym.filter(member__section='normal')
    if day:
        gym = gym.filter(day=day)
    if not include_spt:
        return Paginator(gym.order_by('-day', '-check_in', '-pk'), 80).get_page(page_number)

    punches = SPTDevicePunch.objects.select_related('mapping__member')
    manual = SPTVisit.objects.filter(sptdevicepunch__isnull=True).select_related('member')
    if day:
        punches = punches.filter(punched_at__date=day)
        manual = manual.filter(day=day)

    def index(query, date_expr, time_expr, kind):
        return query.order_by().annotate(
            visit_day=date_expr, visit_time=time_expr, visit_kind=Value(kind)
        ).values_list('visit_day', 'visit_time', 'visit_kind', 'pk')

    timeline = index(gym, F('day'), F('check_in'), 'gym').union(
        index(punches, TruncDate('punched_at'), TruncTime('punched_at'), 'punch'),
        index(manual, F('day'), Value(time.min, output_field=TimeField()), 'manual'),
        all=True
    ).order_by('-visit_day', '-visit_time', '-visit_kind', '-pk')
    page = Paginator(timeline, 80).get_page(page_number)
    keys = list(page.object_list)
    records = {}
    for kind, query in [('gym', gym), ('punch', punches), ('manual', manual)]:
        records[kind] = query.in_bulk([pk for _, _, source, pk in keys if source == kind])
    rows = []
    for date, clock, kind, pk in keys:
        obj = records[kind].get(pk)
        if obj is None:
            continue
        if kind == 'gym':
            rows.append(obj)
        elif kind == 'manual':
            rows.append(dict(spt=True, member=obj.member, day=date, batch=obj.get_batch_display(),
                             note='Manual SPT session'))
        else:
            rows.append(dict(spt=True, member=obj.mapping.member, day=date, check_in=clock,
                             note=obj.reason or 'SPT session recorded'))
    page.object_list = rows
    return page
