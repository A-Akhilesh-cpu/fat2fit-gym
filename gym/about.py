from io import BytesIO

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Q
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_POST
from django.views.decorators.cache import never_cache
from PIL import Image, ImageOps

from .models import AboutAsset, GymAbout, TrainingPhoto
from .services import audit
from .views import allowed, page


class GalleryInput(forms.FileInput):
    allow_multiple_selected = True


class GalleryField(forms.FileField):
    def clean(self, data, initial=None):
        files = [super(GalleryField, self).clean(item) for item in data or []]
        if len(files) > 12:
            raise forms.ValidationError('Choose up to 12 photos at a time.')
        return files


class AboutForm(forms.ModelForm):
    brochure = forms.FileField(required=False, label='PDF brochure',
                               widget=forms.FileInput(attrs={'accept': 'application/pdf'}))
    photo = GalleryField(required=False, label='Add photos',
                            widget=GalleryInput(attrs={'accept': 'image/jpeg,image/png,image/webp'}))

    class Meta:
        model = GymAbout
        fields = ['introduction', 'timings', 'facilities', 'rules']
        labels = {'rules': 'Gym rules for package confirmations and renewals'}
        help_texts = {'rules': 'Enter one rule per line. Included after payment. Leave blank to omit.'}
        widgets = {name: forms.Textarea(attrs={'rows': rows}) for name, rows in
                   [('introduction', 5), ('timings', 2), ('facilities', 4), ('rules', 5)]}

    def clean_brochure(self):
        upload = self.cleaned_data['brochure']
        if upload:
            content = upload.read()
            if len(content) > 4_000_000 or not content.startswith(b'%PDF-') or b'%%EOF' not in content[-1024:]:
                raise forms.ValidationError('Choose a PDF up to 4 MB.')
            return content

    def clean_photo(self):
        return [self.prepare_photo(upload) for upload in self.cleaned_data['photo']]

    @staticmethod
    def prepare_photo(upload):
        try:
            with Image.open(upload) as image:
                if image.format not in ('JPEG', 'PNG', 'WEBP') or image.width * image.height > 24000000:
                    raise ValueError
                photo = ImageOps.exif_transpose(image).convert('RGB')
                photo.thumbnail((1600, 1200))
                output = BytesIO()
                photo.save(output, 'JPEG', quality=86)
                return output.getvalue()
        except (ValueError, OSError, Image.DecompressionBombError):
            raise forms.ValidationError('Choose a readable JPEG, PNG or WebP up to 24 megapixels.') from None

    def clean(self):
        data = super().clean()
        if sum(upload.size for _, uploads in self.files.lists() for upload in uploads) > 4_000_000:
            raise forms.ValidationError('Upload up to 4 MB per save. You can save photos separately.')
        return data


def training_progress():
    return TrainingPhoto.objects.filter(
        Q(membership__category__in=('pt','spt')) | Q(membership__includes_pt=True),
        membership__cancelled_at__isnull=True, membership__member__deleted_at__isnull=True)


def featured_progress():
    return training_progress().filter(
        membership__member__archived=False,
        promotional_consent=True, show_in_about=True,
    ).order_by('-created_at', '-pk')


@login_required
@require_GET
@never_cache
def progress_image(request, pk):
    progress = get_object_or_404(featured_progress(), pk=pk)
    try:
        return FileResponse(progress.photo.open('rb'), content_type='image/jpeg', filename='progress.jpg')
    except (FileNotFoundError, ValueError):
        raise Http404 from None


@login_required
@require_GET
@never_cache
def brochure(request):
    pk = AboutAsset.objects.filter(kind='brochure').values_list('pk', flat=True).first()
    if pk is None:
        return HttpResponse('The gym brochure is not available yet.', content_type='text/plain')
    return render(request, 'brochure_view.html', {'pdf_url': reverse('about_asset', args=[pk])})


@allowed(admin=True)
@require_POST
@transaction.atomic
def progress_visibility(request, pk):
    progress = get_object_or_404(training_progress().select_for_update(), pk=pk)
    enabled = request.POST.get('publicity') == 'yes'
    if enabled and progress.membership.member.archived:
        raise Http404
    progress.promotional_consent = enabled
    progress.show_in_about = enabled
    progress.save(update_fields=['promotional_consent', 'show_in_about'])
    audit(request.user, 'training.publicity_changed', progress, {'show_in_about':enabled})
    messages.success(request, 'Photo added to About.' if enabled else 'Photo removed from About. Progress photo retained.')
    if request.POST.get('source') == 'about':
        return redirect('edit_about')
    return redirect('spt_member' if progress.membership.member.section=='spt' else 'member', pk=progress.membership.member_id)


def assets():
    rows = AboutAsset.objects.only('id', 'kind').order_by('pk')
    return {'photos': rows.filter(kind='photo'), 'brochure': rows.filter(kind='brochure').first(),
            'progress_photos': featured_progress().only('pk')}


@login_required
@require_GET
@never_cache
def about(request):
    template = 'about_showcase.html' if request.GET.get('show') == '1' else 'about.html'
    return render(request, template, {'title': 'About', 'info': GymAbout.objects.first(), **assets()})


@allowed(admin=True)
def edit_about(request):
    info = GymAbout.objects.filter(pk=1).first() or GymAbout(pk=1)
    form = AboutForm(request.POST if request.method == 'POST' else None, request.FILES, instance=info)
    if request.method == 'POST' and form.is_valid():
        with transaction.atomic():
            saved, _ = GymAbout.objects.update_or_create(
                pk=1, defaults={key: form.cleaned_data[key] for key in form.Meta.fields})
            removed = [value for value in request.POST.getlist('remove') if value.isdecimal()]
            AboutAsset.objects.filter(pk__in=removed).delete()
            if form.cleaned_data['brochure']:
                AboutAsset.objects.filter(kind='brochure').delete()
                AboutAsset.objects.create(kind='brochure', content=form.cleaned_data['brochure'])
            for content in form.cleaned_data['photo']:
                AboutAsset.objects.create(kind='photo', content=content)
            audit(request.user, 'gym.about_updated', saved)
        messages.success(request, 'About updated.')
        return redirect('about')
    return page(request, 'edit_about.html', 'Edit About', form=form, **assets())


@login_required
@require_GET
def about_asset(request, pk):
    asset = get_object_or_404(AboutAsset, pk=pk)
    pdf = asset.kind == 'brochure'
    response = HttpResponse(bytes(asset.content), content_type='application/pdf' if pdf else 'image/jpeg')
    if pdf:
        response['Content-Disposition'] = 'inline; filename="gym-brochure.pdf"'
    response['Cache-Control'] = 'private, no-store'
    return response
