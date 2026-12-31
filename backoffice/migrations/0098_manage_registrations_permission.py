from django.db import migrations


def give_permission_to_ride_administrators(apps, schema_editor):
    ContentType = apps.get_model('contenttypes', 'ContentType')
    Group = apps.get_model('auth', 'Group')
    Permission = apps.get_model('auth', 'Permission')

    content_type, _ = ContentType.objects.get_or_create(app_label='backoffice', model='registration')
    permission, _ = Permission.objects.get_or_create(
        content_type=content_type,
        codename='manage_registrations',
        defaults={'name': 'Can manage registrations'},
    )
    for group in Group.objects.filter(name='Ride Administrators'):
        group.permissions.add(permission)


class Migration(migrations.Migration):

    dependencies = [
        ("backoffice", "0097_ride_deleted"),
        ("auth", "0012_alter_user_first_name_max_length"),
        ("contenttypes", "0002_remove_content_type_name"),
    ]

    operations = [
        migrations.AlterModelOptions(
            name="registration",
            options={
                "permissions": [("manage_registrations", "Can manage registrations")]
            },
        ),
        migrations.RunPython(give_permission_to_ride_administrators, migrations.RunPython.noop),
    ]
