import uuid
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import transaction
from django.http import JsonResponse, Http404
from django.shortcuts import get_object_or_404, redirect
from .views import allowed, page
from .models import Feedback, Audit
from .forms import FeedbackForm, FeedbackStatusForm
from .services import audit


def private_page(request, template, title, **context):
    response = page(request, template, title, **context)
    response['Cache-Control'] = 'private, no-store'
    return response


@allowed('view_feedback')
def feedback_list(request):
    selected = request.GET.get('status','all')
    if selected not in ['all', *dict(Feedback.STATUSES)]:
        raise Http404
    rows = Feedback.objects.select_related('member','created_by').order_by('-created_at','-pk')
    if selected != 'all': rows = rows.filter(status=selected)
    return private_page(request,'feedback_list.html','Feedback & complaints', rows=Paginator(rows,30).get_page(request.GET.get('page')), selected=selected, filter_query='status='+selected)


@allowed('add_feedback')
def feedback_new(request):
    form = FeedbackForm(request.POST if request.method == 'POST' else None, initial={'request_key':uuid.uuid4()})
    if request.method == 'POST' and form.is_valid():
        data = dict(form.cleaned_data)
        key = data.pop('request_key')
        with transaction.atomic():
            item, created = Feedback.objects.get_or_create(request_key=key, defaults={**data,'created_by':request.user})
            if item.created_by_id != request.user.pk: raise PermissionDenied
            if created: audit(request.user,'feedback.recorded',item,{'kind':item.kind,'anonymous':item.anonymous})
        messages.success(request,'Feedback saved. Complaint alerts are shown in the owner’s app; no WhatsApp message has been sent.')
        return redirect('feedback_detail',pk=item.pk)
    return private_page(request,'feedback_new.html','Record feedback', form=form)


@allowed('view_feedback')
def feedback_detail(request,pk):
    item = get_object_or_404(Feedback.objects.select_related('member','created_by'),pk=pk)
    if request.method == 'POST' and not request.user.is_superuser: raise PermissionDenied
    form = FeedbackStatusForm(request.POST if request.method == 'POST' else None, initial={'status':item.status,'version':item.version})
    if request.method == 'POST' and form.is_valid():
        with transaction.atomic():
            item = Feedback.objects.select_for_update().get(pk=pk)
            if item.version != form.cleaned_data['version']:
                form.add_error(None,'This complaint has changed. Reopen it before updating.')
            else:
                before = item.status
                item.status = form.cleaned_data['status']; item.version += 1
                item.save(update_fields=['status','version'])
                audit(request.user,'feedback.status_changed',item,{'before':before,'after':item.status,'note':form.cleaned_data['note']})
                messages.success(request,'Status and notes saved. No message has been sent to the member.')
                return redirect('feedback_detail',pk=pk)
    history = Audit.objects.filter(object_type='feedback',object_id=pk,action='feedback.status_changed').select_related('actor').order_by('-at','-pk')
    return private_page(request,'feedback_detail.html',f'Feedback #{pk}', item=item, form=form, history=history)


@allowed(admin=True)
def feedback_alerts(request):
    count = Feedback.objects.filter(kind='complaint').exclude(status='resolved').count()
    response = JsonResponse({'count':count})
    response['Cache-Control'] = 'private, no-store'
    return response
