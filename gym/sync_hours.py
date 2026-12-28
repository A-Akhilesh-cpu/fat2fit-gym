"""Shared by the hosted endpoints and the Windows worker. No OS timezone dependency."""
from datetime import datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))
HOURS = 'Mon-Sat 6-11 AM and 6-10 PM, Sun 6-11 AM only (IST)'


def reader_open(now=None):
    local = (now or datetime.now(IST)).astimezone(IST)
    return 6 <= local.hour < 11 or (local.weekday() != 6 and 18 <= local.hour < 22)
