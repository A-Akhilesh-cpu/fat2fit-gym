import os
from django.core.wsgi import get_wsgi_application
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.production_settings' if os.environ.get('VERCEL') == '1' else 'config.settings')
application = get_wsgi_application()
