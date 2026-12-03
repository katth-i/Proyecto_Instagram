from django.db import models
from django.contrib.auth.models import User

from django.conf import settings
from django.core.files.storage import default_storage
from django.utils import timezone
from datetime import timedelta


def almacenamiento_videos():
    """Los videos necesitan un almacenamiento especial en Cloudinary (tipo 'video')."""
    if getattr(settings, 'USAR_CLOUDINARY', False):
        from cloudinary_storage.storage import VideoMediaCloudinaryStorage
        return VideoMediaCloudinaryStorage()
    return default_storage


EXTENSIONES_CONOCIDAS = ('mp4', 'webm', 'mov', 'm4v', 'jpg', 'jpeg', 'png')


def _sin_extension(url):
    """Quita la extensión solo si de verdad es una extensión de video/imagen.
    (Un nombre como 'Video at 2.57.20 PM' tiene puntos que NO son extensión.)"""
    base, _, ext = url.rpartition('.')
    if base and ext.lower() in EXTENSIONES_CONOCIDAS and '/' not in ext:
        return base
    return url


def _url_video(campo):
    """URL del video; en Cloudinary se pide en .mp4 para que se vea en todos los navegadores."""
    url = campo.url
    if 'res.cloudinary.com' in url:
        url = _sin_extension(url) + '.mp4'
    return url


def _miniatura_video(campo):
    """En Cloudinary, cambiar la extensión del video a .jpg da una imagen de portada."""
    url = campo.url
    if 'res.cloudinary.com' in url:
        return _sin_extension(url) + '.jpg'
    return ''


HORAS_TEMPORALES = 24   # historias y notas duran 24 horas

class Perfil(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE)
    # null=True para que las cuentas creadas con createsuperuser también puedan tener perfil
    # (el formulario de registro los sigue pidiendo como obligatorios)
    telefono = models.CharField(max_length=15, unique=True, null=True, blank=True, verbose_name="Número de teléfono")
    fecha_nacimiento = models.DateField(null=True, blank=True, verbose_name="Fecha de nacimiento")
    # Campos nuevos para la página de perfil (opcionales, para no afectar a los usuarios ya creados)
    foto = models.ImageField(upload_to='perfiles/', blank=True, null=True, verbose_name="Foto de perfil")
    bio = models.TextField(max_length=150, blank=True, verbose_name="Biografía")
    # Última vez que cambió su nombre de usuario (solo se permite cada 7 días)
    username_cambiado_el = models.DateTimeField(null=True, blank=True)
    # Apariencia elegida en Configuración
    TEMAS = [('auto', 'Automático (como el dispositivo)'), ('claro', 'Claro'), ('oscuro', 'Oscuro')]
    tema = models.CharField(max_length=10, choices=TEMAS, default='auto')
    # Color principal de la app (los circulitos de Configuración)
    COLORES = [('rosa', 'Rosa'), ('clasico', 'Clásico'), ('azul', 'Azul'), ('morado', 'Morado'),
               ('verde', 'Verde'), ('naranja', 'Naranja')]
    color = models.CharField(max_length=10, choices=COLORES, default='rosa')
    # Verificación del correo con un código de 6 dígitos
    correo_verificado = models.BooleanField(default=False)
    codigo_hash = models.CharField(max_length=128, blank=True)
    codigo_creado_el = models.DateTimeField(null=True, blank=True)
    codigo_intentos = models.PositiveSmallIntegerField(default=0)

    def __str__(self):
        return self.user.username
    
class Publicacion(models.Model):
    # Relaciona la foto con el usuario que la subió
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    
    # Campo para subir la imagen (se guardará en una carpeta llamada 'publicaciones/')
    imagen = models.ImageField(upload_to='publicaciones/', blank=True, null=True)

    # O un video (en lugar de imagen). Si es_reel, también aparece en la sección Reels
    video = models.FileField(upload_to='videos/', storage=almacenamiento_videos, blank=True, null=True)
    es_reel = models.BooleanField(default=False)

    # Personas etiquetadas en la publicación
    etiquetados = models.ManyToManyField(settings.AUTH_USER_MODEL, blank=True, related_name='etiquetado_en')
    
    # Descripción o pie de foto opcional
    descripcion = models.TextField(blank=True, null=True)
    
    # Fecha y hora automática de cuándo se creó
    creado_el = models.DateTimeField(auto_now_add=True)

    # Oculta por moderación (o automáticamente al recibir varios reportes)
    oculta = models.BooleanField(default=False)

    # Código único que manda el navegador al publicar: si se corta la conexión y el
    # navegador vuelve a enviar la misma publicación, no se guarda dos veces
    envio_id = models.CharField(max_length=40, blank=True, db_index=True)

    def __str__(self):
        return f"{self.user.username} - {self.creado_el.strftime('%d/%m/%Y')}" 

    likes = models.ManyToManyField(settings.AUTH_USER_MODEL, blank=True, related_name='likes_publicaciones')

    @property
    def es_video(self):
        return bool(self.video)

    @property
    def video_url(self):
        return _url_video(self.video) if self.video else ''

    @property
    def miniatura_url(self):
        """Imagen para mostrar en cuadrículas y miniaturas (la portada si es video)."""
        if self.imagen:
            return self.imagen.url
        if self.video:
            return _miniatura_video(self.video)
        return ''

    def borrar_archivos(self):
        if self.imagen:
            self.imagen.delete(save=False)
        if self.video:
            self.video.delete(save=False)

    def total_likes(self):
        return self.likes.count()
    
class Comentario(models.Model):
    publicacion = models.ForeignKey(Publicacion, on_delete=models.CASCADE, related_name='comentarios')
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    texto = models.TextField()
    creado_el = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.user.username}: {self.texto[:20]}"

class Notificacion(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='notificaciones')
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='acciones_realizadas')
    tipo = models.CharField(max_length=20)  # Ejemplo: 'like'
    publicacion = models.ForeignKey(Publicacion, on_delete=models.CASCADE, null=True, blank=True)
    leida = models.BooleanField(default=False)
    creado_el = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.actor.username} interactuó con tu publicación"


class Seguimiento(models.Model):
    """'seguidor' sigue a 'seguido'. Si los dos se siguen, son amigos (seguimiento mutuo)."""
    seguidor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='siguiendo')
    seguido = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='seguidores')
    creado_el = models.DateTimeField(auto_now_add=True)

    class Meta:
        # No se puede seguir dos veces a la misma persona
        constraints = [models.UniqueConstraint(fields=['seguidor', 'seguido'], name='seguimiento_unico')]

    def __str__(self):
        return f"{self.seguidor.username} sigue a {self.seguido.username}"



class Guardado(models.Model):
    """Publicación que un usuario guardó (🔖). Solo la ve ese usuario."""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='guardados')
    publicacion = models.ForeignKey(Publicacion, on_delete=models.CASCADE, related_name='guardada_por')
    creado_el = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['user', 'publicacion'], name='guardado_unico')]

    def __str__(self):
        return f"{self.user.username} guardó la publicación {self.publicacion_id}"


class Reporte(models.Model):
    """Reporte de una publicación. Lo revisan los moderadores."""
    MOTIVOS = [
        ('spam', 'Spam o publicidad'),
        ('inapropiado', 'Desnudos o contenido inapropiado'),
        ('acoso', 'Acoso o bullying'),
        ('violencia', 'Violencia u odio'),
        ('falso', 'Información falsa'),
        ('otro', 'Otro motivo'),
    ]
    ESTADOS = [
        ('pendiente', 'Pendiente'),
        ('resuelto', 'Resuelto (se tomó acción)'),
        ('descartado', 'Descartado (no había problema)'),
    ]
    publicacion = models.ForeignKey(Publicacion, on_delete=models.CASCADE, related_name='reportes')
    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='reportes_hechos')
    motivo = models.CharField(max_length=20, choices=MOTIVOS)
    detalle = models.CharField(max_length=300, blank=True)
    estado = models.CharField(max_length=20, choices=ESTADOS, default='pendiente')
    creado_el = models.DateTimeField(auto_now_add=True)

    class Meta:
        # Cada persona puede reportar una misma publicación una sola vez
        constraints = [models.UniqueConstraint(fields=['publicacion', 'usuario'], name='reporte_unico')]

    def __str__(self):
        return f"Reporte de {self.usuario.username} a la publicación {self.publicacion_id} ({self.get_motivo_display()})"



class MejorAmigo(models.Model):
    """'user' tiene a 'amigo' en su lista de mejores amigos ⭐ (solo 'user' ve su lista)."""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='mejores_amigos')
    amigo = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='mejor_amigo_de')
    creado_el = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['user', 'amigo'], name='mejor_amigo_unico')]

    def __str__(self):
        return f"{self.amigo.username} es mejor amigo de {self.user.username}"


class Silenciado(models.Model):
    """'user' silenció a 'silenciado': sus publicaciones no aparecen en el feed de 'user'."""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='silencios')
    silenciado = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='silenciado_por')
    creado_el = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['user', 'silenciado'], name='silenciado_unico')]

    def __str__(self):
        return f"{self.user.username} silenció a {self.silenciado.username}"



# ======================= HISTORIAS (24 horas) =======================

class HistoriaQuerySet(models.QuerySet):
    def activas(self):
        return self.filter(creado_el__gte=timezone.now() - timedelta(hours=HORAS_TEMPORALES))

    def visibles_para(self, usuario):
        """Las de 'solo mejores amigos' solo las ve el autor y quienes están en su lista."""
        return self.filter(
            models.Q(solo_mejores_amigos=False)
            | models.Q(user=usuario)
            | models.Q(user__mejores_amigos__amigo=usuario)
        ).distinct()


class Historia(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='historias')
    imagen = models.ImageField(upload_to='historias/', blank=True, null=True)
    video = models.FileField(upload_to='historias_videos/', storage=almacenamiento_videos, blank=True, null=True)
    texto = models.CharField(max_length=120, blank=True)
    solo_mejores_amigos = models.BooleanField(default=False)
    creado_el = models.DateTimeField(auto_now_add=True)

    objects = HistoriaQuerySet.as_manager()

    class Meta:
        ordering = ['creado_el']

    @property
    def es_video(self):
        return bool(self.video)

    @property
    def video_url(self):
        return _url_video(self.video) if self.video else ''

    @property
    def expira_el(self):
        return self.creado_el + timedelta(hours=HORAS_TEMPORALES)

    def borrar_archivos(self):
        if self.imagen:
            self.imagen.delete(save=False)
        if self.video:
            self.video.delete(save=False)

    def __str__(self):
        return f"Historia de {self.user.username} ({self.creado_el:%d/%m %H:%M})"


class HistoriaVista(models.Model):
    """Quién vio cada historia (para el anillo gris y la lista de vistas)."""
    historia = models.ForeignKey(Historia, on_delete=models.CASCADE, related_name='vistas')
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='historias_vistas')
    creado_el = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['historia', 'user'], name='historia_vista_unica')]


# ======================= NOTAS (texto de 24 horas) =======================

class NotaQuerySet(models.QuerySet):
    def activas(self):
        return self.filter(creado_el__gte=timezone.now() - timedelta(hours=HORAS_TEMPORALES))


class Nota(models.Model):
    """Mensaje corto público que dura 24 horas (como las notas de Instagram)."""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='notas')
    texto = models.CharField(max_length=60)
    creado_el = models.DateTimeField(auto_now_add=True)

    objects = NotaQuerySet.as_manager()

    def __str__(self):
        return f"{self.user.username}: {self.texto}"



# ======================= BLOQUEOS =======================

class Bloqueo(models.Model):
    """'bloqueador' bloqueó a 'bloqueado'. Ninguno de los dos ve el contenido del otro."""
    bloqueador = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='bloqueos_hechos')
    bloqueado = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='bloqueos_recibidos')
    creado_el = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['bloqueador', 'bloqueado'], name='bloqueo_unico')]

    def __str__(self):
        return f"{self.bloqueador.username} bloqueó a {self.bloqueado.username}"


def ids_bloqueados(usuario):
    """Ids de las personas con las que hay bloqueo, en cualquier sentido (yo las bloqueé o ellas a mí)."""
    if not getattr(usuario, 'is_authenticated', False):
        return set()
    hechos = Bloqueo.objects.filter(bloqueador=usuario).values_list('bloqueado_id', flat=True)
    recibidos = Bloqueo.objects.filter(bloqueado=usuario).values_list('bloqueador_id', flat=True)
    return set(hechos) | set(recibidos)


def hay_bloqueo(a, b):
    return Bloqueo.objects.filter(
        models.Q(bloqueador=a, bloqueado=b) | models.Q(bloqueador=b, bloqueado=a)
    ).exists()


# ======================= MENSAJES DIRECTOS =======================

class Conversacion(models.Model):
    """Chat entre dos personas. usuario1 siempre es el de id menor (así hay una sola por pareja)."""
    usuario1 = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='conversaciones_1')
    usuario2 = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='conversaciones_2')
    actualizado_el = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['usuario1', 'usuario2'], name='conversacion_unica')]

    @classmethod
    def entre(cls, a, b, crear=True):
        u1, u2 = (a, b) if a.id < b.id else (b, a)
        if crear:
            return cls.objects.get_or_create(usuario1=u1, usuario2=u2)[0]
        return cls.objects.filter(usuario1=u1, usuario2=u2).first()

    def otro(self, usuario):
        return self.usuario2 if self.usuario1_id == usuario.id else self.usuario1

    def __str__(self):
        return f"Chat {self.usuario1.username} ↔ {self.usuario2.username}"


class Mensaje(models.Model):
    conversacion = models.ForeignKey(Conversacion, on_delete=models.CASCADE, related_name='mensajes')
    autor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='mensajes_enviados')
    texto = models.TextField(max_length=1000, blank=True)
    # Publicación compartida por mensaje (botón "Enviar" de una publicación)
    publicacion = models.ForeignKey(Publicacion, on_delete=models.SET_NULL, null=True, blank=True, related_name='compartida_en')
    leido = models.BooleanField(default=False)
    creado_el = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['creado_el']

    def __str__(self):
        return f"{self.autor.username}: {self.texto[:30]}"
