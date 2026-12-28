"""Opt-in Neon + private R2 integration. Hosting/security setup remains pending."""
from .neon_settings import *
from .r2 import photo_storages

STORAGES = photo_storages(os.environ)
MIDDLEWARE = [*MIDDLEWARE, 'gym.photo_storage.PhotoStorageErrorMiddleware']
CLOUD_BACKUPS = True
