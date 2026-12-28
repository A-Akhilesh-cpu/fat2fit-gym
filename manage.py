import os
import sys

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.production_settings' if os.environ.get('VERCEL') == '1' else 'config.settings')
from django.core.management import execute_from_command_line
execute_from_command_line(sys.argv)
