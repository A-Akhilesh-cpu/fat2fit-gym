from django.db import migrations

def move_existing(apps,schema_editor):
    Member=apps.get_model('gym','Member')
    Membership=apps.get_model('gym','Membership')
    ids=Membership.objects.using(schema_editor.connection.alias).filter(category='spt').values('member_id')
    Member.objects.using(schema_editor.connection.alias).filter(pk__in=ids).update(section='spt')

class Migration(migrations.Migration):
    dependencies=[('gym','0014_member_section')]
    operations=[migrations.RunPython(move_existing,migrations.RunPython.noop)]
