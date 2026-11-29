from django.contrib import admin
from .models import Perfil, Publicacion, Comentario, Notificacion, Seguimiento, Guardado, Reporte, MejorAmigo, Silenciado

# Así puedes ver y editar todo desde /admin/
admin.site.register(Perfil)
admin.site.register(Publicacion)
admin.site.register(Comentario)
admin.site.register(Notificacion)
admin.site.register(Seguimiento)
admin.site.register(Guardado)
admin.site.register(Reporte)
admin.site.register(MejorAmigo)
admin.site.register(Silenciado)
from .models import Bloqueo, Conversacion, Mensaje, Historia, Nota
admin.site.register(Bloqueo)
admin.site.register(Conversacion)
admin.site.register(Mensaje)
admin.site.register(Historia)
admin.site.register(Nota)
