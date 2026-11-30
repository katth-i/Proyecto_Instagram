from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('cuentas', '0014_bloqueo_conversacion_mensaje'),
    ]

    operations = [
        migrations.AddField(
            model_name='perfil',
            name='color',
            field=models.CharField(choices=[('rosa', 'Rosa'), ('clasico', 'Clásico'), ('azul', 'Azul'), ('morado', 'Morado'), ('verde', 'Verde'), ('naranja', 'Naranja')], default='rosa', max_length=10),
        ),
    ]
