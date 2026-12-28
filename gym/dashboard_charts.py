from datetime import date, timedelta
from decimal import Decimal

from django.db.models import Count, Sum
from django.db.models.functions import TruncDate

from .models import Membership, Payment


def make_chart(title, kind, days, totals):
    values = [totals.get(day, 0) for day in days]
    peak = max(values) or (100 if kind == 'bar' else 1)
    points = []
    for index, (day, value) in enumerate(zip(days, values)):
        x = 100 * (index + 0.5) / len(days)
        height = 100 * value / peak
        points.append({
            'day': day, 'x': x, 'left': x - 30 / len(days), 'y': 100 - height,
            'height': height, 'label': f'₹{Decimal(value)/100:,.2f}' if kind == 'bar' else str(value),
        })
    return {
        'title': title, 'kind': kind, 'points': points, 'width': 60 / len(days),
        'peak': f'₹{Decimal(peak)/100:,.2f}' if kind == 'bar' else peak,
        'has_values': any(values),
        'line': ' '.join(f"{p['x']:.4f},{p['y']:.4f}" for p in points),
    }


def dashboard_charts(request, today, finance):
    first = today - timedelta(days=29)
    last = today
    context = {'chart_start': request.GET.get('chart_from', first.isoformat()),
               'chart_end': request.GET.get('chart_to', last.isoformat())}
    if 'chart_from' in request.GET or 'chart_to' in request.GET:
        try:
            first = date.fromisoformat(context['chart_start'])
            last = date.fromisoformat(context['chart_end'])
            if not 0 <= (last - first).days < 366:
                raise ValueError
        except ValueError:
            return {**context, 'chart_error': 'Choose a date range of 1 to 366 days, with From on or before To.'}
    days = [first + timedelta(days=n) for n in range((last - first).days + 1)]
    charts = []
    if finance:
        totals = Payment.objects.filter(date__range=(first, last)).values('date').annotate(total=Sum('amount_paise'))
        charts.append(make_chart('Collections', 'bar', days, dict(totals.values_list('date', 'total'))))
    if request.user.has_perm('gym.view_member'):
        totals = Membership.objects.filter(member__section='normal', previous__isnull=True,
                                           created_at__date__range=(first, last)).annotate(day=TruncDate('created_at')).values('day').annotate(total=Count('pk'))
        charts.append(make_chart('New memberships', 'line', days, dict(totals.values_list('day', 'total'))))
    return {**context, 'charts': charts, 'first_day': first, 'last_day': last}
