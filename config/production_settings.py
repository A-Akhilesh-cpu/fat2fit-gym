"""Vercel settings. All credentials come from project environment variables."""
import re
from django.core.exceptions import ImproperlyConfigured
from .settings import *
from .neon_database import database_config
from .r2 import photo_storages

DATABASES = {'default': database_config(os.environ.get('DATABASE_URL', ''))}
STORAGES = photo_storages(os.environ)
ALLOWED_HOSTS = [h.strip() for h in os.environ.get('DJANGO_ALLOWED_HOSTS', '').split(',') if h.strip()]
for key in ('VERCEL_URL', 'VERCEL_PROJECT_PRODUCTION_URL'):
    host = os.environ.get(key, '')
    if host and host not in ALLOWED_HOSTS:
        ALLOWED_HOSTS.append(host)
if not ALLOWED_HOSTS or any(not re.fullmatch(r'[a-zA-Z0-9](?:[a-zA-Z0-9.-]*[a-zA-Z0-9])?', h) for h in ALLOWED_HOSTS):
    raise ImproperlyConfigured('Configure exact deployment hostnames; wildcards and URLs are not accepted.')
CSRF_TRUSTED_ORIGINS = ['https://' + host for host in ALLOWED_HOSTS]
WSGI_APPLICATION = 'config.wsgi.application'
STATIC_ROOT = BASE_DIR / 'staticfiles'
MIDDLEWARE = [*MIDDLEWARE, 'gym.photo_storage.PhotoStorageErrorMiddleware']
SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
SECURE_SSL_REDIRECT = True
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True
SECURE_HSTS_SECONDS = 3600
SECURE_HSTS_INCLUDE_SUBDOMAINS = False
SECURE_HSTS_PRELOAD = False
CLOUD_BACKUPS = True
GYM_SYNC_HOURS = True
NITGEN_HOSTED = True
TEMPLATES[0]['OPTIONS']['context_processors'].append('gym.nitgen_hosted.context')
# Large exports run on the trusted gym computer, outside function body/time limits.
CLOUD_BACKUP_DESKTOP_ONLY = True

NOTIFICATION_SITE_URL = os.environ.get('NOTIFICATION_SITE_URL') or 'https://' + (
    os.environ.get('VERCEL_PROJECT_PRODUCTION_URL') or ALLOWED_HOSTS[0]
)
EMAIL_HOST = os.environ.get('EMAIL_HOST', '')
EMAIL_PORT = int(os.environ.get('EMAIL_PORT', '587'))
EMAIL_HOST_USER = os.environ.get('EMAIL_HOST_USER', '')
EMAIL_HOST_PASSWORD = os.environ.get('EMAIL_HOST_PASSWORD', '')
EMAIL_USE_TLS = os.environ.get('EMAIL_USE_TLS', '1') == '1'
EMAIL_TIMEOUT = 5
DEFAULT_FROM_EMAIL = os.environ.get('DEFAULT_FROM_EMAIL', EMAIL_HOST_USER)
