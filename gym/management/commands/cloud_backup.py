import json
from django.core.management.base import BaseCommand, CommandError
from gym.cloud_backup import export_backup, restore_new, CleanupIncomplete


class Command(BaseCommand):
    help = 'Export application records/photos, or restore into a NEW database and R2 prefix.'

    def add_arguments(self, parser):
        parser.add_argument('action', choices=['export', 'restore-new', 'verify-day', 'restore-day'])
        parser.add_argument('path', help='Destination ZIP for export, ZIP for restore-new, or YYYY-MM-DD for automatic snapshots')

    def handle(self, action, path, **options):
        try:
            if action in ('verify-day', 'restore-day'):
                from datetime import date
                from gym.automatic_backup import Vault
                from gym.cloud_backup import restore_records
                records, photos = Vault().load(date.fromisoformat(path))
                if action == 'verify-day':
                    result = {'records':len(records), 'verified_photos':sum(1 for _ in photos.items())}
                else:
                    result = restore_records(records, photos)
            else:
                result = export_backup(path) if action == 'export' else restore_new(path)
        except CleanupIncomplete as error:
            raise CommandError(str(error)) from None
        except Exception as error:
            raise CommandError('Cloud backup operation failed (' + type(error).__name__ + '). No existing database was overwritten.') from None
        self.stdout.write(str(result) if action == 'export' else json.dumps(result))
