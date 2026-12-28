"""Read-only CSV reports; health details and photos are deliberately excluded."""
from decimal import Decimal
from .models import Member, Membership, Payment, Attendance

REPORTS={
    'collections':('view_payment','date',['Receipt','Member number','Member','Received date','Method','Amount INR','Note']),
    'dues':('view_membership','due_date',['Member number','Member','Package','Promised date','Price INR','Paid INR','Balance INR']),
    'memberships':('view_member','created_at__date',['Member number','Member','Package','Type','Recorded date','Start','End','Status']),
    'attendance':('record_attendance','day',['Member number','Member','Day','Check in','Check out','PT','Recorded by','Warning']),
    'members':('view_member','created_at__date',['Member number','Member','Phone','Batch','Registered date','Status','Archived']),
}


def report_query(kind,data,dues):
    query={'collections':Payment.objects.select_related('membership__member'),
           'dues':dues,
           'memberships':Membership.objects.select_related('member'),
           'attendance':Attendance.objects.select_related('member','recorded_by'),
           'members':Member.objects.filter(Member.registered)}[kind]
    field=REPORTS[kind][1]
    if data.get('from_date'):query=query.filter(**{field+'__gte':data['from_date']})
    if data.get('to_date'):query=query.filter(**{field+'__lte':data['to_date']})
    return query.order_by('pk')


def money(value):return format(Decimal(value)/100,'.2f')


def report_row(kind,item):
    from django.utils import timezone
    if kind=='collections':
        return [item.receipt,item.membership.member.member_number,item.membership.member.name,item.date,item.get_method_display(),money(item.amount_paise),item.note]
    if kind=='dues':
        return [item.member.member_number,item.member.name,item.plan_name,item.due_date,money(item.price_paise),money(item.received),money(item.outstanding)]
    if kind=='memberships':
        return [item.member.member_number,item.member.name,item.plan_name,'Renewal' if item.previous_id else 'New',timezone.localdate(item.created_at),item.start,item.valid_until,item.status]
    if kind=='attendance':
        return [item.member.member_number,item.member.name,item.day,item.check_in,item.check_out,'Yes' if item.pt_session else 'No',item.recorded_by.username,item.warnings]
    return [item.member_number,item.name,item.phone,item.get_batch_display(),timezone.localdate(item.created_at),item.status,'Yes' if item.archived else 'No']


def csv_cell(value):
    text='' if value is None else str(value)
    # Spreadsheet applications must treat user-controlled content as text.
    if text.lstrip().startswith(('=','+','-','@')) or text.startswith(('\t','\r','\n')):
        return "'"+text
    return text
