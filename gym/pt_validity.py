"""PT is sold in calendar days. Only dates covered by gym access spend those days."""
from dataclasses import dataclass
from datetime import date, timedelta
from itertools import groupby

from django.db.models import Case, DateField, F, Value, When
from django.utils import timezone

from .models import Membership

DAY = timedelta(days=1)


@dataclass(frozen=True)
class PTWindow:
    status: str
    remaining: int
    end: date | None
    periods: tuple

    @property
    def paused(self):
        return self.status == 'Paused'

    @property
    def covered_until(self):
        return self.periods[-1][1] if self.periods else None


def schedule(rows, today):
    # Keep purchase dates immutable, including when GT is renewed early or backdated.
    # Merge coverage so overlapping legacy entries cannot spend a day twice.
    gt = []
    for row in rows:
        if row.category != 'fitness' or not row.end:
            continue
        if gt and row.start <= gt[-1][1] + DAY:
            gt[-1] = (gt[-1][0], max(gt[-1][1], row.end))
        else:
            gt.append((row.start, row.end))
    windows = {}
    cursor = None
    for row in rows:
        if row.category != 'pt':
            continue
        length = (row.end - row.start).days + 1
        left = length
        periods = []
        # Pre-booked renewals wait behind any remaining days of the earlier PT.
        for first, last in gt:
            first = max(first, row.start, cursor or row.start)
            if first > last:
                continue
            used = min(left, (last - first).days + 1)
            periods.append((first, first + (used - 1) * DAY))
            cursor = first + used * DAY
            left -= used
            if not left:
                break
        end = None if left else periods[-1][1]
        spent = sum(max(0, (min(today, last + DAY) - first).days) for first, last in periods)
        if end and today > end:
            status = 'Expired'
        elif today < row.start:
            status = 'Upcoming'
        elif any(a <= today <= b for a, b in periods):
            status = 'Active'
        elif any(a <= today <= b for a, b in gt):
            status = 'Upcoming'
        else:
            status = 'Paused'
        windows[row.pk] = PTWindow(status, length - spent, end, tuple(periods))
    return windows


def active_pt_by_member(packages):
    """Resolve GT follow-up from today's PT coverage without changing any sale."""
    today = timezone.localdate()
    by_member = {}
    for item in packages:
        if item.category in ('fitness', 'pt'):
            by_member.setdefault(item.member_id, []).append(item)
    active = {}
    for member_id, rows in by_member.items():
        if not any(item.category == 'pt' for item in rows):
            continue
        rows.sort(key=lambda item: (item.start, item.pk))
        windows = schedule(rows, today)
        for item in rows:
            if item.category == 'pt':
                item._pt_window = windows[item.pk]
                if item.pt_window.status == 'Active':
                    active[member_id] = item
    return active


def windows_for(member_id, day=None):
    rows = Membership.objects.filter(member_id=member_id, category__in=['fitness','pt']).only(
        'start','end','category').order_by('start','pk')
    return schedule(list(rows), day or timezone.localdate())


def expiry_dates():
    # One batched lookup for the dashboard, shared by all expiry cards.
    pt_members = Membership.objects.filter(category='pt').values('member_id')
    rows = Membership.objects.filter(member_id__in=pt_members, category__in=['fitness','pt']).only(
        'member_id','start','end','category').order_by('member_id','start','pk')
    dates = {}
    today = timezone.localdate()
    for _, group in groupby(rows, key=lambda r: r.member_id):
        dates.update({pk: w.end for pk, w in schedule(list(group), today).items()})
    return dates


def expiring(rows, start, end, dates=None):
    if dates is None:
        dates = expiry_dates()
    inside = [When(pk=pk, then=Value(date)) for pk,date in dates.items() if date and start <= date <= end]
    expiry = Case(*inside, When(category='pt', then=Value(None)), default=F('end'), output_field=DateField())
    return rows.annotate(expiry_date=expiry).filter(expiry_date__range=(start,end)).order_by('expiry_date','pk')
