"""Explicit R2 configuration, independent of Django's current local storage."""
import re
from urllib.parse import urlsplit


def r2_config(values):
    required = ('R2_ENDPOINT_URL', 'R2_BUCKET_NAME', 'R2_ACCESS_KEY_ID', 'R2_SECRET_ACCESS_KEY')
    if not all(values.get(key) for key in required):
        raise ValueError('R2 configuration is incomplete.')
    endpoint = urlsplit(values['R2_ENDPOINT_URL'])
    if (endpoint.scheme != 'https' or endpoint.username or endpoint.password
            or not re.fullmatch(r'[a-f0-9]{32}\.r2\.cloudflarestorage\.com', endpoint.netloc)
            or endpoint.path not in ('', '/') or endpoint.query or endpoint.fragment):
        raise ValueError('R2 endpoint must be the HTTPS Cloudflare account endpoint.')
    return values['R2_BUCKET_NAME'], {
        'endpoint_url': values['R2_ENDPOINT_URL'].rstrip('/'),
        'region_name': 'auto',
        'aws_access_key_id': values['R2_ACCESS_KEY_ID'],
        'aws_secret_access_key': values['R2_SECRET_ACCESS_KEY'],
    }


def photo_storages(values):
    from botocore.config import Config
    bucket, client = r2_config(values)
    prefix = values.get('R2_PHOTO_PREFIX', 'photos')
    if not re.fullmatch(r'photos|restored/gym_restore_[a-f0-9]{16}', prefix):
        raise ValueError('Invalid R2 photo prefix.')
    return {
        'default': {
            'BACKEND': 'gym.photo_storage.PrivatePhotoStorage',
            'OPTIONS': {
                'bucket_name': bucket, 'endpoint_url': client['endpoint_url'],
                'access_key': client['aws_access_key_id'],
                'secret_key': client['aws_secret_access_key'], 'region_name': 'auto',
                'default_acl': None, 'file_overwrite': False,
                'custom_domain': None, 'querystring_auth': True,
                'location': prefix, 'max_memory_size': 5 * 1024 * 1024,
                'object_parameters': {'CacheControl': 'private, no-store'},
                'client_config': Config(signature_version='s3v4', connect_timeout=10,
                    read_timeout=20, retries={'max_attempts': 2}, s3={'addressing_style': 'path'}),
            },
        },
        'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
    }
