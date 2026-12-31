from django.db import migrations
from django.db.models.functions import Lower


def lowercase_emails(apps, schema_editor):
    User = apps.get_model('auth', 'User')

    for user in User.objects.exclude(email=Lower('email')).order_by('id'):
        email = user.email.lower()
        if not User.objects.filter(email=email).exclude(pk=user.pk).exists():
            User.objects.filter(pk=user.pk).update(email=email)


class Migration(migrations.Migration):

    dependencies = [
        ('backoffice', '0098_manage_registrations_permission'),
        ('auth', '0012_alter_user_first_name_max_length'),
    ]

    operations = [
        migrations.RunPython(lowercase_emails, migrations.RunPython.noop),
    ]
