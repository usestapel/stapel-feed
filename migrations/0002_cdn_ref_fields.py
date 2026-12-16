import stapel_core.django.cdn.fields
from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('feed', '0001_initial'),
    ]

    operations = [
        migrations.AlterField(
            model_name='post',
            name='attachments',
            field=stapel_core.django.cdn.fields.CdnRefListField(blank=True, help_text='Up to MAX_ATTACHMENTS opaque CDN refs (<kind>/<hash>).'),
        ),
    ]
