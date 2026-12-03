from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('cuentas', '0015_perfil_color'),
    ]

    operations = [
        migrations.AddField(
            model_name='publicacion',
            name='envio_id',
            field=models.CharField(blank=True, db_index=True, max_length=40),
        ),
    ]
