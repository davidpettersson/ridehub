from django.db import migrations, models


def hide_public_names(apps, schema_editor):
    UserProfile = apps.get_model('backoffice', 'UserProfile')
    UserProfile.objects.filter(name_visibility='pb').update(name_visibility='ou')


class Migration(migrations.Migration):

    dependencies = [
        ('backoffice', '0095_add_prospective_member_question'),
    ]

    operations = [
        migrations.AlterField(
            model_name='userprofile',
            name='name_visibility',
            field=models.CharField(
                choices=[
                    ('pb', 'Everyone'),
                    ('ou', 'Only signed-in users'),
                    ('rq', 'Only ride leaders and ride administrators'),
                ],
                default='ou',
                max_length=2,
            ),
        ),
        migrations.RunPython(hide_public_names, migrations.RunPython.noop),
    ]
