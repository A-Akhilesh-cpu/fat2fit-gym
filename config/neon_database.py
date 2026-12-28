"""Neon URL configuration; never include credentials in validation errors."""
from psycopg.conninfo import conninfo_to_dict


def database_config(url):
    try:
        if not url.startswith(('postgresql://', 'postgres://')):
            raise ValueError
        parts = conninfo_to_dict(url)
        if (not all(parts.get(key) for key in ('host', 'dbname', 'user', 'password'))
                or not parts['host'].endswith('.neon.tech')
                or '****' in parts['password']
                or parts.get('sslmode') not in ('require', 'verify-ca', 'verify-full')):
            raise ValueError
    except Exception:
        raise ValueError('DATABASE_URL must be a complete Neon PostgreSQL URL with TLS enabled.') from None
    fields = {key: parts.pop(source) for key, source in (
        ('NAME', 'dbname'), ('USER', 'user'), ('PASSWORD', 'password'), ('HOST', 'host'))}
    fields['PORT'] = parts.pop('port', '5432')
    parts.setdefault('connect_timeout', '15')
    return dict(fields, ENGINE='django.db.backends.postgresql', OPTIONS=parts,
                CONN_MAX_AGE=0, CONN_HEALTH_CHECKS=True, DISABLE_SERVER_SIDE_CURSORS=True)
