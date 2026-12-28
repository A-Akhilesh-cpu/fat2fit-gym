"""Explicit opt-in for local Neon verification. Not production hosting settings."""
from dotenv import load_dotenv
from pathlib import Path

load_dotenv(Path(__file__).resolve().parent.parent / '.env', override=False, encoding='utf-8-sig')

from .settings import *
from .neon_database import database_config

DATABASES = {'default': database_config(os.environ.get('DATABASE_URL', ''))}
