import cuentas.models
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('cuentas', '0011_mejoramigo_silenciado'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        # Configuración: tema claro / oscuro
        migrations.AddField(
            model_name='perfil',
            name='tema',
            field=models.CharField(choices=[('auto', 'Automático (como el dispositivo)'), ('claro', 'Claro'), ('oscuro', 'Oscuro')], default='auto', max_length=10),
        ),
        # Publicaciones con video, reels y etiquetas
        migrations.AlterField(
            model_name='publicacion',
            name='imagen',
            field=models.ImageField(blank=True, null=True, upload_to='publicaciones/'),
        ),
        migrations.AddField(
            model_name='publicacion',
            name='video',
            field=models.FileField(blank=True, null=True, storage=cuentas.models.almacenamiento_videos, upload_to='videos/'),
        ),
        migrations.AddField(
            model_name='publicacion',
            name='es_reel',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='publicacion',
            name='etiquetados',
            field=models.ManyToManyField(blank=True, related_name='etiquetado_en', to=settings.AUTH_USER_MODEL),
        ),
        # Historias
        migrations.CreateModel(
            name='Historia',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('imagen', models.ImageField(blank=True, null=True, upload_to='historias/')),
                ('video', models.FileField(blank=True, null=True, storage=cuentas.models.almacenamiento_videos, upload_to='historias_videos/')),
                ('texto', models.CharField(blank=True, max_length=120)),
                ('solo_mejores_amigos', models.BooleanField(default=False)),
                ('creado_el', models.DateTimeField(auto_now_add=True)),
                ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='historias', to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'ordering': ['creado_el'],
            },
        ),
        migrations.CreateModel(
            name='HistoriaVista',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('creado_el', models.DateTimeField(auto_now_add=True)),
                ('historia', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='vistas', to='cuentas.historia')),
                ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='historias_vistas', to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'constraints': [models.UniqueConstraint(fields=('historia', 'user'), name='historia_vista_unica')],
            },
        ),
        # Notas
        migrations.CreateModel(
            name='Nota',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('texto', models.CharField(max_length=60)),
                ('creado_el', models.DateTimeField(auto_now_add=True)),
                ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='notas', to=settings.AUTH_USER_MODEL)),
            ],
        ),
    ]
