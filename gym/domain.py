from datetime import timedelta
from decimal import Decimal, InvalidOperation


def renewal_start(expiry, paid_on, attendance_dates):
    if paid_on <= expiry:
        return expiry + timedelta(days=1)
    eligible = sorted({day for day in attendance_dates if expiry < day <= paid_on})
    if not eligible:
        raise ValueError('Record the first post-expiry attendance before renewing. Payment date is not attendance evidence.')
    if (paid_on - expiry).days > 15 and len(eligible) <= 3:
        return paid_on
    return min(eligible)

def end_date(start, days):
    if not isinstance(days, int) or not 1 <= days <= 3660:
        raise ValueError('Duration must be between 1 and 3660 days.')
    return start + timedelta(days=days - 1)

def to_paise(value):
    try:
        number = Decimal(str(value))
        if not number.is_finite() or number < 0 or number > 10000000 or number * 100 != (number * 100).to_integral_value():
            raise ValueError('Use a non-negative rupee amount with at most two decimal places.')
        return int(number * 100)
    except (InvalidOperation, TypeError):
        raise ValueError('Enter a valid amount.') from None

