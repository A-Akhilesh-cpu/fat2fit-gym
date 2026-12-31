from django.conf import settings
from django.urls import path, include

urlpatterns = [path('', include('gym.urls'))]

if getattr(settings, 'NITGEN_LOCAL_READER', None) and not settings.HOSTED:
    urlpatterns.append(path('attendance/nitgen/', include('gym.nitgen')))
elif getattr(settings, 'NITGEN_HOSTED', False):
    urlpatterns.append(path('attendance/nitgen/', include('gym.nitgen_hosted')))
