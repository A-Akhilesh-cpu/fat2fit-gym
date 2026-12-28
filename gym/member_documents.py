"""Read-only member copies shared through short-lived, document-specific links."""
from django.core import signing
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from .diet_storage import plan_days
from .models import AboutAsset, DietPlan, Payment


def document_url(request, kind, pk):
    token = signing.TimestampSigner(salt='gym.member-copy.' + kind).sign(str(pk))
    path = reverse('shared_document', args=[kind, token])
    if request is None:
        from django.conf import settings
        return settings.NOTIFICATION_SITE_URL.rstrip('/') + path
    return request.build_absolute_uri(path)


@never_cache
@require_GET
def shared_document(request, kind, token):
    if kind not in ('receipt', 'diet', 'brochure', 'meals'):
        raise Http404
    try:
        pk = signing.TimestampSigner(salt='gym.member-copy.' + kind).unsign(token, max_age=30 * 86400)
    except signing.BadSignature:
        raise Http404
    if kind == 'brochure':
        asset = get_object_or_404(AboutAsset.objects.only('id'), pk=pk, kind='brochure')
        if request.GET.get('pdf') == '1':
            response = HttpResponse(bytes(asset.content), content_type='application/pdf')
            response['Content-Disposition'] = 'inline; filename="gym-brochure.pdf"'
        else:
            response = render(request, 'brochure_view.html', {'pdf_url': request.path + '?pdf=1'})
        response['X-Content-Type-Options'] = 'nosniff'
        response['Referrer-Policy'] = 'no-referrer'
        response['X-Robots-Tag'] = 'noindex, nofollow, noarchive'
        return response
    if kind == 'meals':
        from .spt_food import FoodWeek, weekly_message
        key, revision = pk.split('-')
        week = get_object_or_404(FoodWeek, pk=key, revision=revision, confirmed=True, member__archived=False)
        context = {'meals': weekly_message(week), 'title': 'Weekly meal plan'}
    elif kind == 'receipt':
        payment = get_object_or_404(Payment.objects.select_related('membership__member'), pk=pk)
        context = {'payment': payment, 'title': 'Payment receipt'}
    else:
        plan = get_object_or_404(DietPlan, pk=pk, approved=True)
        context = {'plan': plan, 'days': plan_days(plan), 'title': 'Weekly diet plan'}
    response = render(request, 'shared_document.html', context)
    response['Referrer-Policy'] = 'no-referrer'
    response['X-Robots-Tag'] = 'noindex, nofollow, noarchive'
    return response
