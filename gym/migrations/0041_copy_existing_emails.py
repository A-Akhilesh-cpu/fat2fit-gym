from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import migrations


def copy_member_emails(apps, schema_editor):
    members = apps.get_model("gym", "Member").objects.using(schema_editor.connection.alias)
    for member in members.filter(email="").only("pk", "legacy_data").iterator():
        value = (member.legacy_data or {}).get("email")
        if isinstance(value, str) and value.strip():
            email = value.strip()
            try:
                validate_email(email)
            except ValidationError:
                continue
            members.filter(pk=member.pk, email="").update(email=email)


class Migration(migrations.Migration):
    dependencies = [("gym", "0040_notification_channels")]
    operations = [migrations.RunPython(copy_member_emails, migrations.RunPython.noop)]
