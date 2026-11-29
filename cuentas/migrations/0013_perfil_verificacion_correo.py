from django.db import migrations, models


def marcar_existentes_como_verificados(apps, schema_editor):
    """Las cuentas que ya existían no tienen que verificar su correo."""
    Perfil = apps.get_model('cuentas', 'Perfil')
    Perfil.objects.update(correo_verificado=True)


class Migration(migrations.Migration):

    dependencies = [
        ('cuentas', '0012_tema_videos_reels_etiquetas_historias_notas'),
    ]

    operations = [
        migrations.AddField(model_name='perfil', name='correo_verificado', field=models.BooleanField(default=False)),
        migrations.AddField(model_name='perfil', name='codigo_hash', field=models.CharField(blank=True, max_length=128)),
        migrations.AddField(model_name='perfil', name='codigo_creado_el', field=models.DateTimeField(blank=True, null=True)),
        migrations.AddField(model_name='perfil', name='codigo_intentos', field=models.PositiveSmallIntegerField(default=0)),
        migrations.RunPython(marcar_existentes_como_verificados, migrations.RunPython.noop),
    ]
