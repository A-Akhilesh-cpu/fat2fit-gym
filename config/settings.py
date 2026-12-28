import os
import secrets
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get('GYM_DATA_DIR', BASE_DIR / 'data'))
BACKUP_DIR = BASE_DIR / 'backups'
# Hosted processes must never create a local secret or SQLite data directory.
HOSTED = os.environ.get('VERCEL') == '1' or os.environ.get('DJANGO_SETTINGS_MODULE') == 'config.production_settings'
if HOSTED:
    from django.core.exceptions import ImproperlyConfigured
    SECRET_KEY = os.environ.get('DJANGO_SECRET_KEY', '')
    if len(SECRET_KEY) < 50:
        raise ImproperlyConfigured('Set a unique DJANGO_SECRET_KEY of at least 50 characters.')
else:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    keyfile = DATA_DIR / '.secret-key'
    if not keyfile.exists():
        try:
            with keyfile.open('x', encoding='utf-8') as f:
                f.write(secrets.token_urlsafe(64))
        except FileExistsError:
            pass
    SECRET_KEY = keyfile.read_text(encoding='utf-8').strip()
DEBUG = False
# None pauses client scans. On resumption set an aware UTC cutoff to prevent replay.
CLIENT_FINGERPRINTS_FROM = None
ALLOWED_HOSTS = ['localhost', '127.0.0.1', '[::1]', 'testserver']
INSTALLED_APPS = ['django.contrib.auth', 'django.contrib.contenttypes', 'django.contrib.sessions', 'django.contrib.messages', 'django.contrib.staticfiles', 'gym']
MIDDLEWARE = ['django.middleware.security.SecurityMiddleware', 'django.contrib.sessions.middleware.SessionMiddleware', 'django.middleware.common.CommonMiddleware', 'django.middleware.csrf.CsrfViewMiddleware', 'django.contrib.auth.middleware.AuthenticationMiddleware', 'django.contrib.messages.middleware.MessageMiddleware', 'django.middleware.clickjacking.XFrameOptionsMiddleware']
ROOT_URLCONF = 'config.urls'
TEMPLATES = [{'BACKEND': 'django.template.backends.django.DjangoTemplates', 'DIRS': [BASE_DIR / 'templates'], 'APP_DIRS': True, 'OPTIONS': {'context_processors': ['django.template.context_processors.request','gym.workspace_settings.gym_context', 'django.contrib.auth.context_processors.auth', 'django.contrib.messages.context_processors.messages']}}]
DATABASES = {'default': {'ENGINE': 'django.db.backends.sqlite3', 'NAME': DATA_DIR / 'gym.sqlite3', 'OPTIONS': {'timeout': 20, 'transaction_mode': 'IMMEDIATE'}}}
AUTH_PASSWORD_VALIDATORS = [{'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'}, {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator', 'OPTIONS': {'min_length': 12}}, {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'}, {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'}]
LANGUAGE_CODE = 'en-in'
TIME_ZONE = 'Asia/Kolkata'
USE_TZ = True
STATIC_URL = '/static/'
STATICFILES_DIRS = [BASE_DIR / 'static']
MEDIA_ROOT = DATA_DIR / 'photos'
DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'
LOGIN_URL = '/login/'
LOGIN_REDIRECT_URL = '/'
LOGOUT_REDIRECT_URL = '/login/'
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = 'Strict'
CSRF_COOKIE_SAMESITE = 'Strict'
SESSION_COOKIE_AGE = 8 * 60 * 60
SESSION_EXPIRE_AT_BROWSER_CLOSE = True
X_FRAME_OPTIONS = 'DENY'
SECURE_CONTENT_TYPE_NOSNIFF = True
DATA_UPLOAD_MAX_MEMORY_SIZE = 8 * 1024 * 1024
FILE_UPLOAD_MAX_MEMORY_SIZE = 5 * 1024 * 1024

GYM_PROFILE = {
    'name': os.environ.get('GYM_NAME', 'Fat2Fit'),
    'address': os.environ.get('GYM_ADDRESS', ''),
    'phone': os.environ.get('GYM_PHONE', ''),
    'whatsapp': os.environ.get('GYM_WHATSAPP', ''),
    'language': 'English', 'message_time': '08:00 AM IST',
    'device_serial': os.environ.get('GYM_DEVICE_SERIAL', ''),
}

AUTHENTICATION_BACKENDS = ['django.contrib.auth.backends.ModelBackend', 'gym.staff_permissions.StaffBackend']

# Local receipt tests write messages to disk without contacting a mail provider.
NOTIFICATION_SITE_URL = os.environ.get('NOTIFICATION_SITE_URL', 'http://127.0.0.1:8820')
if not HOSTED:
    EMAIL_BACKEND = 'django.core.mail.backends.filebased.EmailBackend'
    EMAIL_FILE_PATH = DATA_DIR / 'email-outbox'
