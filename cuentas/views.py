import os
from django import forms
from django.shortcuts import get_object_or_404, render, redirect
from django.http import JsonResponse, FileResponse, Http404
from django.urls import reverse
from django.views.decorators.http import require_POST
from django.contrib.auth import login, authenticate, update_session_auth_hash
from django.contrib.auth import views as auth_views
from django.urls import reverse_lazy
from django.contrib.auth.models import User
from django.contrib.auth.decorators import login_required
from django.views.decorators.cache import never_cache
from django.utils.http import url_has_allowed_host_and_scheme
from django.contrib import messages
from datetime import timedelta
from django.db.models import Count, Q
from django.utils import timezone
from .forms import RegistroForm, PublicacionForm, UsuarioEditForm, PerfilEditForm
from .imagenes import procesar_imagen, es_video, validar_video
from . import correo
from .models import (Publicacion, Comentario, Notificacion, Perfil, Seguimiento, Guardado, Reporte, MejorAmigo, Silenciado, Historia, HistoriaVista, Nota,
                     Bloqueo, Conversacion, Mensaje, ids_bloqueados, hay_bloqueo)


def _es_ajax(request):
    """True si la petición la hizo el JavaScript de la página (fetch), no un clic normal."""
    return request.headers.get('X-Requested-With') == 'fetch'


def _puede_borrar_comentario(c, usuario):
    """Puede borrar: quien lo escribió, el dueño de la publicación o un moderador."""
    return bool(usuario) and (c.user_id == usuario.id or c.publicacion.user_id == usuario.id or usuario.is_staff)


def _comentario_json(c, usuario=None):
    from django.utils.timesince import timesince
    return {
        'puede_borrar': _puede_borrar_comentario(c, usuario),
        'url_borrar': reverse('eliminar_comentario', args=[c.id]),
        'id': c.id,
        'usuario': c.user.username,
        'texto': c.texto,
        'hace': timesince(c.creado_el).split(',')[0],
        'perfil': reverse('perfil', args=[c.user.username]),
    }


def _notificar_menciones(texto, actor, publicacion, ya_notificados=()):
    """Avisa a las personas mencionadas con @usuario en una descripción o comentario."""
    import re
    nombres = {n.lower() for n in re.findall(r'@([A-Za-z0-9._]+)', texto or '')}
    for nombre in nombres:
        usuario = User.objects.filter(username__iexact=nombre).first()
        if usuario and usuario != actor and usuario not in ya_notificados and not hay_bloqueo(usuario, actor):
            Notificacion.objects.create(user=usuario, actor=actor, tipo='mencion', publicacion=publicacion)


def _volver(request, por_defecto):
    """Redirige a ?next=... (si es una dirección de Fotitos) o a la página por defecto."""
    siguiente = request.POST.get('next') or request.GET.get('next')
    if siguiente and url_has_allowed_host_and_scheme(siguiente, allowed_hosts={request.get_host()}):
        return redirect(siguiente)
    return redirect(por_defecto)


@never_cache
def registro_view(request):
    # Si ya inició sesión, no tiene sentido registrarse otra vez
    if request.user.is_authenticated:
        return redirect('inicio')
    if request.method == 'POST':
        form = RegistroForm(request.POST)
        if form.is_valid():
            usuario = form.save()
            # Entra de una vez, pero tiene que verificar su correo antes de usar Fotitos
            login(request, usuario, backend='django.contrib.auth.backends.ModelBackend')
            correo.generar_y_enviar_codigo(usuario)
            return redirect('verificar_correo')
    else:
        form = RegistroForm()
    
    return render(request, 'cuentas/registro.html', {'form': form})


@never_cache
def login_view(request):
    # Si ya hay una sesión abierta, no se puede entrar con otra cuenta encima:
    # primero hay que cerrar sesión (evita que se cambie de cuenta sin querer)
    if request.user.is_authenticated:
        return redirect('inicio')

    if request.method == 'POST':
        identificador = request.POST.get('username', '').strip()  # Puede ser usuario, email o teléfono
        password = request.POST.get('password')

        # Buscar la cuenta por usuario, correo o teléfono (sin importar mayúsculas)
        user_obj = (
            User.objects.filter(username__iexact=identificador).first()
            or User.objects.filter(email__iexact=identificador).first()
        )
        if user_obj is None:
            perfil_obj = Perfil.objects.filter(telefono=identificador).first()
            user_obj = perfil_obj.user if perfil_obj else None

        user = None
        if user_obj is not None:
            user = authenticate(request, username=user_obj.username, password=password)

        if user is not None:
            login(request, user)
            # Si venía de una página protegida (?next=...), lo devolvemos ahí
            siguiente = request.POST.get('next') or request.GET.get('next')
            if siguiente and url_has_allowed_host_and_scheme(siguiente, allowed_hosts={request.get_host()}):
                return redirect(siguiente)
            return redirect('inicio')
        else:
            messages.error(request, 'Credenciales incorrectas. Verifica tus datos e intenta de nuevo.')

    return render(request, 'cuentas/login.html', {'next': request.GET.get('next', '')})


@never_cache
@login_required
def inicio(request):
    # Obtenemos todas las publicaciones de la base de datos (ordenadas de la más nueva a la más vieja)
    # Las publicaciones ocultas por moderación no aparecen en el feed
    # Las publicaciones ocultas por moderación y las de cuentas silenciadas no aparecen en el feed
    publicaciones = (Publicacion.objects.filter(oculta=False)
                     .exclude(user__silenciado_por__user=request.user)
                     .exclude(user_id__in=ids_bloqueados(request.user))
                     .order_by('-id'))
    return render(request, 'cuentas/inicio.html', {
        'barra': _barra_historias(request.user),
        'mi_nota': Nota.objects.activas().filter(user=request.user).first(),
        'publicaciones': publicaciones,
        'mis_guardados': set(request.user.guardados.values_list('publicacion_id', flat=True)),
    })


@never_cache
@login_required
def crear_publicacion(request):
    if request.method == 'POST':
        envio_id = (request.POST.get('envio_id') or '')[:40]
        # Si el navegador reenvía una publicación que ya se guardó (se cortó la conexión), no duplicarla
        if envio_id:
            ya = Publicacion.objects.filter(user=request.user, envio_id=envio_id).first()
            if ya:
                destino = reverse('reels' if ya.es_reel else 'inicio')
                return JsonResponse({'ok': True, 'url': destino}) if _es_ajax(request) else redirect(destino)
        form = PublicacionForm(request.POST, request.FILES, autor=request.user)
        if form.is_valid():
            publicacion = form.save(commit=False)
            publicacion.user = request.user
            publicacion.envio_id = envio_id
            publicacion.save()
            etiquetados = form.cleaned_data.get('etiquetar', [])
            publicacion.etiquetados.set(etiquetados)
            # Avisar a los etiquetados y a los mencionados con @ en la descripción
            for persona in etiquetados:
                Notificacion.objects.create(user=persona, actor=request.user, tipo='etiqueta', publicacion=publicacion)
            _notificar_menciones(publicacion.descripcion, request.user, publicacion, ya_notificados=etiquetados)
            destino = reverse('reels' if publicacion.es_reel else 'inicio')
            if _es_ajax(request):
                return JsonResponse({'ok': True, 'url': destino})
            return redirect(destino)
        if _es_ajax(request):
            errores = ' '.join(e for lista in form.errors.values() for e in lista)
            return JsonResponse({'ok': False, 'error': errores or 'Revisa los datos.'}, status=400)
    else:
        form = PublicacionForm(autor=request.user)
    sugerencias = (User.objects.filter(seguidores__seguidor=request.user)
                   .values_list('username', flat=True).order_by('username')[:100])
    return render(request, 'cuentas/crear.html', {'form': form, 'sugerencias': sugerencias})


@never_cache
@login_required
def agregar_comentario(request, publicacion_id):
    publicacion = get_object_or_404(Publicacion, id=publicacion_id)
    if hay_bloqueo(request.user, publicacion.user):
        raise Http404
    if request.method == 'POST':
        texto = (request.POST.get('texto') or '').strip()[:500]
        if texto:
            comentario = Comentario.objects.create(
                publicacion=publicacion,
                user=request.user,
                texto=texto
            )
            # Crear notificación si no es su propia publicación
            if request.user != publicacion.user:
                Notificacion.objects.create(
                    user=publicacion.user,
                    actor=request.user,
                    tipo='comentario',
                    publicacion=publicacion
                )
            _notificar_menciones(texto, request.user, publicacion, ya_notificados=[publicacion.user])
            if _es_ajax(request):
                return JsonResponse({
                    'ok': True,
                    'comentario': _comentario_json(comentario, request.user),
                    'num_comentarios': publicacion.comentarios.count(),
                })
    if _es_ajax(request):
        return JsonResponse({'ok': False, 'error': 'Escribe un comentario.'}, status=400)
    return _volver(request, reverse('inicio') + f'#pub-{publicacion.id}')


@never_cache
@login_required
def dar_like(request, publicacion_id):
    publicacion = get_object_or_404(Publicacion, id=publicacion_id)
    if hay_bloqueo(request.user, publicacion.user):
        raise Http404
    
    if request.user in publicacion.likes.all():
        publicacion.likes.remove(request.user)
        # Si quita el like, eliminamos la notificación correspondiente
        Notificacion.objects.filter(user=publicacion.user, actor=request.user, publicacion=publicacion, tipo='like').delete()
    else:
        publicacion.likes.add(request.user)
        # Si le da like y no es su propia publicación, creamos la notificación
        if request.user != publicacion.user:
            Notificacion.objects.create(
                user=publicacion.user,
                actor=request.user,
                tipo='like',
                publicacion=publicacion
            )

    if _es_ajax(request):
        return JsonResponse({
            'likes': publicacion.likes.count(),
            'le_di_like': publicacion.likes.filter(pk=request.user.pk).exists(),
        })
    return _volver(request, reverse('inicio') + f'#pub-{publicacion.id}')


@never_cache
@login_required
def ver_notificaciones(request):
    notificaciones = list(
        Notificacion.objects.filter(user=request.user)
        .exclude(actor_id__in=ids_bloqueados(request.user))
        .select_related('actor', 'actor__perfil', 'publicacion')
        .order_by('-creado_el')[:100]
    )
    Notificacion.objects.filter(user=request.user, leida=False).update(leida=True)  # marcar como leídas
    return render(request, 'cuentas/notificaciones.html', {
        'notificaciones': notificaciones,
        # para saber a quién ya sigo (y mostrar "Seguir también" o "Siguiendo")
        'mis_seguidos': set(request.user.siguiendo.values_list('seguido_id', flat=True)),
    })


@never_cache
@login_required
def ver_perfil(request, username):
    # Busca al usuario por su nombre; si no existe muestra error 404
    usuario = get_object_or_404(User, username=username)
    perfil = Perfil.objects.filter(user=usuario).first()  # puede ser None (ej. el superusuario)

    # Bloqueos: si yo lo bloqueé, veo la opción de desbloquear; si él me bloqueó, "no disponible"
    if usuario != request.user:
        yo_lo_bloquee = Bloqueo.objects.filter(bloqueador=request.user, bloqueado=usuario).exists()
        me_bloqueo = Bloqueo.objects.filter(bloqueador=usuario, bloqueado=request.user).exists()
        if yo_lo_bloquee or me_bloqueo:
            return render(request, 'cuentas/perfil_bloqueado.html', {
                'usuario_perfil': usuario, 'perfil': perfil, 'yo_lo_bloquee': yo_lo_bloquee,
            }, status=200 if yo_lo_bloquee else 404)

    # Publicaciones del usuario con sus contadores (para mostrarlos al pasar el mouse)
    publicaciones = (
        Publicacion.objects.filter(user=usuario)
        .annotate(num_likes=Count('likes', distinct=True),
                  num_comentarios=Count('comentarios', distinct=True))
        .order_by('-creado_el')
    )
    # Las publicaciones ocultas por moderación solo las ve su autor
    if request.user != usuario:
        publicaciones = publicaciones.filter(oculta=False)
    num_publicaciones = publicaciones.count()

    # Pestañas: publicaciones / reels / etiquetadas
    pestana = request.GET.get('tab', 'publicaciones')
    if pestana == 'reels':
        publicaciones = publicaciones.filter(es_reel=True)
    elif pestana == 'etiquetadas':
        publicaciones = (Publicacion.objects.filter(etiquetados=usuario, oculta=False)
                         .annotate(num_likes=Count('likes', distinct=True),
                                   num_comentarios=Count('comentarios', distinct=True))
                         .order_by('-creado_el'))
    else:
        pestana = 'publicaciones'

    contexto = {
        'usuario_perfil': usuario,
        'perfil': perfil,
        'publicaciones': publicaciones,
        'es_mi_perfil': request.user == usuario,
        'pestana': pestana,
        'num_publicaciones': num_publicaciones,
        'num_seguidores': usuario.seguidores.count(),
        'num_seguidos': usuario.siguiendo.count(),
        # ¿Yo lo sigo? ¿Él me sigue? (si ambos: son amigos)
        'lo_sigo': Seguimiento.objects.filter(seguidor=request.user, seguido=usuario).exists(),
        'me_sigue': Seguimiento.objects.filter(seguidor=usuario, seguido=request.user).exists(),
        'es_mejor_amigo': MejorAmigo.objects.filter(user=request.user, amigo=usuario).exists(),
        'esta_silenciado': Silenciado.objects.filter(user=request.user, silenciado=usuario).exists(),
        'num_mejores_amigos': request.user.mejores_amigos.count() if request.user == usuario else 0,
        'tiene_historia': Historia.objects.activas().visibles_para(request.user).filter(user=usuario).exists(),
        'nota': Nota.objects.activas().filter(user=usuario).order_by('-creado_el').first(),
    }
    return render(request, 'cuentas/perfil.html', contexto)


@never_cache
@login_required
def editar_perfil(request):
    # Si la cuenta no tiene perfil (ej. creada con createsuperuser), se le crea uno vacío
    perfil, _ = Perfil.objects.get_or_create(user=request.user)

    # Desde cuándo puede volver a cambiar su nombre de usuario (None = ya puede)
    DIAS_ENTRE_CAMBIOS = 7
    proximo_cambio = None
    if perfil.username_cambiado_el:
        fecha_permitida = perfil.username_cambiado_el + timedelta(days=DIAS_ENTRE_CAMBIOS)
        if timezone.now() < fecha_permitida:
            proximo_cambio = fecha_permitida

    # Se edita una copia del usuario para que, si hay errores, el menú no muestre un alias sin guardar
    usuario = User.objects.get(pk=request.user.pk)

    if request.method == 'POST':
        form_usuario = UsuarioEditForm(request.POST, instance=usuario)
        form_perfil = PerfilEditForm(request.POST, request.FILES, instance=perfil)
        if form_usuario.is_valid() and form_perfil.is_valid():
            cambio_alias = usuario.username != request.user.username
            if cambio_alias and proximo_cambio:
                form_usuario.add_error(
                    'username',
                    f"Solo puedes cambiar tu nombre de usuario cada {DIAS_ENTRE_CAMBIOS} días. "
                    f"Podrás hacerlo de nuevo el {timezone.localtime(proximo_cambio).strftime('%d/%m/%Y a las %H:%M')}."
                )
            else:
                form_usuario.save()
                if cambio_alias:
                    perfil.username_cambiado_el = timezone.now()
                form_perfil.save()  # guarda también username_cambiado_el
                messages.success(request, '¡Perfil actualizado!')
                return redirect('perfil', username=usuario.username)
    else:
        form_usuario = UsuarioEditForm(instance=usuario)
        form_perfil = PerfilEditForm(instance=perfil)

    return render(request, 'cuentas/editar_perfil.html', {
        'form_usuario': form_usuario,
        'form_perfil': form_perfil,
        'perfil': perfil,
        'proximo_cambio': proximo_cambio,
    })

@never_cache
@login_required
def seguir_usuario(request, username):
    """Seguir / dejar de seguir (funciona como el botón de like)."""
    usuario = get_object_or_404(User, username=username)
    if request.method == 'POST' and usuario != request.user and not hay_bloqueo(request.user, usuario):
        seguimiento = Seguimiento.objects.filter(seguidor=request.user, seguido=usuario)
        if seguimiento.exists():
            seguimiento.delete()
            Notificacion.objects.filter(user=usuario, actor=request.user, tipo='seguir').delete()
        else:
            Seguimiento.objects.create(seguidor=request.user, seguido=usuario)
            Notificacion.objects.create(user=usuario, actor=request.user, tipo='seguir')
    # Volver a la página desde donde se pulsó el botón (búsqueda, lista de seguidores...)
    siguiente = request.POST.get('next')
    if siguiente and url_has_allowed_host_and_scheme(siguiente, allowed_hosts={request.get_host()}):
        return redirect(siguiente)
    return redirect('perfil', username=usuario.username)


@never_cache
@login_required
def buscar(request):
    """Buscar usuarios por nombre de usuario, nombre o apellido."""
    consulta = request.GET.get('q', '').strip().lstrip('@')
    if consulta:
        personas = User.objects.filter(
            Q(username__icontains=consulta) | Q(first_name__icontains=consulta) | Q(last_name__icontains=consulta)
        ).exclude(pk=request.user.pk).exclude(pk__in=ids_bloqueados(request.user))
        # Primero los que empiezan con lo escrito
        personas = sorted(personas.select_related('perfil')[:50],
                          key=lambda u: (not u.username.lower().startswith(consulta.lower()), u.username.lower()))
        sugerencias = False
    else:
        # Sin búsqueda: sugerir gente que todavía no sigo
        personas = (User.objects.exclude(pk=request.user.pk)
                    .exclude(seguidores__seguidor=request.user)
                    .exclude(pk__in=ids_bloqueados(request.user))
                    .select_related('perfil')
                    .annotate(total_seguidores=Count('seguidores'))
                    .order_by('-total_seguidores', '-date_joined')[:15])
        sugerencias = True
    mis_seguidos = set(request.user.siguiendo.values_list('seguido_id', flat=True))
    me_siguen = set(request.user.seguidores.values_list('seguidor_id', flat=True))
    return render(request, 'cuentas/buscar.html', {
        'consulta': consulta,
        'personas': personas,
        'sugerencias': sugerencias,
        'mis_seguidos': mis_seguidos,
        'me_siguen': me_siguen,
    })


@never_cache
@login_required
def lista_seguimiento(request, username, tipo):
    """Lista de seguidores o de seguidos de un usuario."""
    usuario = get_object_or_404(User, username=username)
    if tipo == 'seguidores':
        personas = User.objects.filter(siguiendo__seguido=usuario)
        titulo = 'Seguidores'
    else:
        personas = User.objects.filter(seguidores__seguidor=usuario)
        titulo = 'Seguidos'
    if hay_bloqueo(request.user, usuario):
        raise Http404
    personas = personas.exclude(pk__in=ids_bloqueados(request.user)).select_related('perfil').order_by('username')
    mis_seguidos = set(request.user.siguiendo.values_list('seguido_id', flat=True))
    return render(request, 'cuentas/lista_seguimiento.html', {
        'usuario_perfil': usuario,
        'personas': personas,
        'titulo': titulo,
        'mis_seguidos': mis_seguidos,
    })


@never_cache
@login_required
def ver_publicacion(request, publicacion_id):
    """Página de una publicación: foto, likes y todos sus comentarios."""
    publicacion = get_object_or_404(
        Publicacion.objects.select_related('user', 'user__perfil'), id=publicacion_id
    )
    if publicacion.oculta and publicacion.user != request.user and not request.user.is_staff:
        messages.error(request, 'Esta publicación no está disponible.')
        return redirect('inicio')
    bloqueados = ids_bloqueados(request.user)
    if publicacion.user_id in bloqueados:
        messages.error(request, 'Esta publicación no está disponible.')
        return redirect('inicio')
    comentarios = (publicacion.comentarios.exclude(user_id__in=bloqueados)
                   .select_related('user', 'user__perfil').order_by('creado_el'))
    return render(request, 'cuentas/publicacion.html', {
        'publicacion': publicacion,
        'comentarios': comentarios,
        'le_di_like': publicacion.likes.filter(pk=request.user.pk).exists(),
        'es_mia': publicacion.user == request.user,
        'mis_guardados': set(request.user.guardados.filter(publicacion=publicacion).values_list('publicacion_id', flat=True)),
        'ya_reporte': publicacion.reportes.filter(usuario=request.user).exists(),
    })


@login_required
@require_POST
def eliminar_publicacion(request, publicacion_id):
    """Solo el dueño puede eliminar su publicación."""
    publicacion = get_object_or_404(Publicacion, id=publicacion_id, user=request.user)
    publicacion.borrar_archivos()  # borra también la imagen o el video (local o Cloudinary)
    publicacion.delete()
    messages.success(request, 'Publicación eliminada.')
    return redirect('perfil', username=request.user.username)


@login_required
def estado_notificaciones(request):
    """
    La consulta el navegador cada pocos segundos (sin recargar la página).
    Devuelve cuántas notificaciones sin leer hay y las nuevas desde la última revisada.
    """
    no_leidas = (Notificacion.objects.filter(user=request.user, leida=False)
                 .exclude(actor_id__in=ids_bloqueados(request.user)))
    try:
        desde = int(request.GET.get('desde', 0))
    except ValueError:
        desde = 0
    textos = {
        'like': 'le dio me gusta a tu publicación ❤️',
        'comentario': 'comentó en tu publicación 💬',
        'seguir': 'comenzó a seguirte 👤',
        'etiqueta': 'te etiquetó en una publicación 🏷️',
        'mencion': 'te mencionó en una publicación 💬',
    }
    nuevas = []
    if desde:  # la primera vez solo se toma el último id, sin mostrar avisos viejos
        for n in no_leidas.filter(id__gt=desde).select_related('actor', 'actor__perfil').order_by('id')[:5]:
            perfil = getattr(n.actor, 'perfil', None)
            if n.publicacion_id:
                enlace = reverse('publicacion', args=[n.publicacion_id])
            else:
                enlace = reverse('perfil', args=[n.actor.username])
            nuevas.append({
                'id': n.id,
                'tipo': n.tipo,
                'actor': n.actor.username,
                'texto': textos.get(n.tipo, 'interactuó contigo'),
                'foto': perfil.foto.url if perfil and perfil.foto else '',
                'enlace': enlace,
            })
    ultimo = Notificacion.objects.filter(user=request.user).order_by('-id').values_list('id', flat=True).first() or 0
    # Cuántas sin leer hay de cada tipo (para la burbuja ❤️ 2  👤 1  💬 3)
    por_tipo = {'like': 0, 'comentario': 0, 'seguir': 0}
    for fila in no_leidas.values('tipo').annotate(total=Count('id')):
        por_tipo[fila['tipo']] = fila['total']
    return JsonResponse({'no_leidas': no_leidas.count(), 'por_tipo': por_tipo, 'nuevas': nuevas, 'ultimo_id': ultimo,
                         'mensajes_no_leidos': _mensajes_no_leidos(request.user)})


@login_required
def estado_publicaciones(request):
    """
    El navegador la consulta cada pocos segundos con los ids de las publicaciones que
    tiene en pantalla, y recibe likes y comentarios actualizados (sin recargar).
    """
    try:
        ids = [int(x) for x in request.GET.get('ids', '').split(',') if x][:30]
    except ValueError:
        return JsonResponse({'publicaciones': {}})
    datos = {}
    publicaciones = Publicacion.objects.filter(id__in=ids).annotate(
        num_likes=Count('likes', distinct=True), num_comentarios=Count('comentarios', distinct=True)
    )
    mis_likes = set(request.user.likes_publicaciones.filter(id__in=ids).values_list('id', flat=True))
    bloqueados = ids_bloqueados(request.user)
    for p in publicaciones:
        if p.user_id in bloqueados:
            continue
        ultimos = list(p.comentarios.exclude(user_id__in=bloqueados)
                       .select_related('user').order_by('-creado_el')[:50])[::-1]
        datos[p.id] = {
            'likes': p.num_likes,
            'le_di_like': p.id in mis_likes,
            'num_comentarios': p.num_comentarios,
            'comentarios': [_comentario_json(c, request.user) for c in ultimos],
        }
    return JsonResponse({'publicaciones': datos})


# ======================= GUARDAR PUBLICACIONES =======================

@login_required
@require_POST
def guardar_publicacion(request, publicacion_id):
    """Guardar / quitar de guardados (🔖). Responde JSON si lo pide el JavaScript."""
    publicacion = get_object_or_404(Publicacion, id=publicacion_id)
    guardado = Guardado.objects.filter(user=request.user, publicacion=publicacion)
    if guardado.exists():
        guardado.delete()
        esta_guardada = False
    else:
        Guardado.objects.create(user=request.user, publicacion=publicacion)
        esta_guardada = True
    if _es_ajax(request):
        return JsonResponse({'guardada': esta_guardada})
    return _volver(request, reverse('inicio') + f'#pub-{publicacion.id}')


@never_cache
@login_required
def ver_guardados(request):
    """Colección privada de publicaciones guardadas."""
    guardados = (Guardado.objects.filter(user=request.user, publicacion__oculta=False)
                 .select_related('publicacion')
                 .annotate(num_likes=Count('publicacion__likes', distinct=True),
                           num_comentarios=Count('publicacion__comentarios', distinct=True))
                 .order_by('-creado_el'))
    return render(request, 'cuentas/guardados.html', {'guardados': guardados})


# ======================= REPORTAR PUBLICACIONES =======================

REPORTES_PARA_OCULTAR = 3   # con 3 reportes de personas distintas se oculta sola


@login_required
@require_POST
def reportar_publicacion(request, publicacion_id):
    publicacion = get_object_or_404(Publicacion, id=publicacion_id)
    motivo = request.POST.get('motivo', '')
    motivos_validos = dict(Reporte.MOTIVOS)

    if publicacion.user == request.user:
        respuesta, estado = {'ok': False, 'mensaje': 'No puedes reportar tu propia publicación.'}, 400
    elif motivo not in motivos_validos:
        respuesta, estado = {'ok': False, 'mensaje': 'Elige un motivo.'}, 400
    elif Reporte.objects.filter(publicacion=publicacion, usuario=request.user).exists():
        respuesta, estado = {'ok': True, 'mensaje': 'Ya habías reportado esta publicación. Los moderadores la revisarán.'}, 200
    else:
        Reporte.objects.create(
            publicacion=publicacion, usuario=request.user, motivo=motivo,
            detalle=(request.POST.get('detalle') or '').strip()[:300],
        )
        pendientes = publicacion.reportes.filter(estado='pendiente').count()
        if pendientes >= REPORTES_PARA_OCULTAR and not publicacion.oculta:
            publicacion.oculta = True
            publicacion.save(update_fields=['oculta'])
        respuesta, estado = {'ok': True, 'mensaje': 'Gracias por avisarnos. Los moderadores revisarán la publicación.'}, 200

    if _es_ajax(request):
        return JsonResponse(respuesta, status=estado)
    (messages.success if respuesta['ok'] else messages.error)(request, respuesta['mensaje'])
    return _volver(request, reverse('inicio'))


# ======================= MODERACIÓN (solo moderadores) =======================

def _solo_moderadores(vista):
    def envoltura(request, *args, **kwargs):
        if not request.user.is_staff:
            messages.error(request, 'Solo los moderadores pueden entrar a esa página.')
            return redirect('inicio')
        return vista(request, *args, **kwargs)
    return envoltura


@never_cache
@login_required
@_solo_moderadores
def moderacion(request):
    """Publicaciones con reportes pendientes, la más reportada primero."""
    publicaciones = (Publicacion.objects.filter(reportes__estado='pendiente')
                     .select_related('user')
                     .annotate(num_reportes=Count('reportes', filter=Q(reportes__estado='pendiente'), distinct=True))
                     .order_by('-num_reportes', '-id').distinct())
    casos = []
    for p in publicaciones:
        reportes = p.reportes.filter(estado='pendiente').select_related('usuario').order_by('creado_el')
        motivos = {}
        for r in reportes:
            motivos[r.get_motivo_display()] = motivos.get(r.get_motivo_display(), 0) + 1
        casos.append({'publicacion': p, 'reportes': reportes, 'motivos': motivos})
    return render(request, 'cuentas/moderacion.html', {'casos': casos})


@login_required
@require_POST
@_solo_moderadores
def moderar_publicacion(request, publicacion_id):
    publicacion = get_object_or_404(Publicacion, id=publicacion_id)
    accion = request.POST.get('accion')
    pendientes = publicacion.reportes.filter(estado='pendiente')
    if accion == 'eliminar':
        publicacion.borrar_archivos()
        publicacion.delete()   # sus reportes se borran con ella
        messages.success(request, 'Publicación eliminada.')
    elif accion == 'ocultar':
        publicacion.oculta = True
        publicacion.save(update_fields=['oculta'])
        pendientes.update(estado='resuelto')
        messages.success(request, 'Publicación ocultada. Solo su autor y los moderadores pueden verla.')
    elif accion == 'descartar':
        publicacion.oculta = False   # si se había ocultado sola, vuelve a mostrarse
        publicacion.save(update_fields=['oculta'])
        pendientes.update(estado='descartado')
        messages.success(request, 'Reportes descartados. La publicación sigue visible.')
    return redirect('moderacion')



# ======================= MEJORES AMIGOS Y SILENCIAR =======================

@login_required
@require_POST
def alternar_mejor_amigo(request, username):
    """Añadir / quitar de mi lista de mejores amigos ⭐."""
    usuario = get_object_or_404(User, username=username)
    if usuario == request.user:
        return JsonResponse({'ok': False}, status=400)
    relacion = MejorAmigo.objects.filter(user=request.user, amigo=usuario)
    if relacion.exists():
        relacion.delete()
        es_mejor = False
    else:
        MejorAmigo.objects.create(user=request.user, amigo=usuario)
        es_mejor = True
    if _es_ajax(request):
        return JsonResponse({'ok': True, 'mejor_amigo': es_mejor})
    return _volver(request, reverse('perfil', args=[usuario.username]))


@login_required
@require_POST
def alternar_silenciar(request, username):
    """Silenciar / dejar de silenciar: sus publicaciones no salen en mi feed (no se entera)."""
    usuario = get_object_or_404(User, username=username)
    if usuario == request.user:
        return JsonResponse({'ok': False}, status=400)
    relacion = Silenciado.objects.filter(user=request.user, silenciado=usuario)
    if relacion.exists():
        relacion.delete()
        silenciado = False
    else:
        Silenciado.objects.create(user=request.user, silenciado=usuario)
        silenciado = True
    if _es_ajax(request):
        return JsonResponse({'ok': True, 'silenciado': silenciado})
    return _volver(request, reverse('perfil', args=[usuario.username]))


@never_cache
@login_required
def mejores_amigos(request):
    """Mi lista de mejores amigos (privada) + sugerencias de gente que sigo."""
    lista = (User.objects.filter(mejor_amigo_de__user=request.user)
             .select_related('perfil').order_by('username'))
    sugerencias = (User.objects.filter(seguidores__seguidor=request.user)
                   .exclude(mejor_amigo_de__user=request.user)
                   .select_related('perfil').order_by('username')[:30])
    return render(request, 'cuentas/mejores_amigos.html', {'lista': lista, 'sugerencias': sugerencias})



# ======================= DESCARGAR =======================

@login_required
def descargar_publicacion(request, publicacion_id):
    """Descarga la imagen o el video de una publicación."""
    publicacion = get_object_or_404(Publicacion, id=publicacion_id)
    if publicacion.oculta and publicacion.user != request.user and not request.user.is_staff:
        raise Http404
    archivo = publicacion.video or publicacion.imagen
    if not archivo:
        raise Http404
    url = archivo.url
    if 'res.cloudinary.com' in url and '/upload/' in url:
        # Cloudinary entrega el archivo como descarga si se agrega fl_attachment
        return redirect(url.replace('/upload/', '/upload/fl_attachment/', 1))
    nombre = f"fotitos_{publicacion.user.username}_{publicacion.id}.{archivo.name.rsplit('.', 1)[-1]}"
    return FileResponse(archivo.open('rb'), as_attachment=True, filename=nombre)


# ======================= TU ACTIVIDAD (historial) =======================

@never_cache
@login_required
def actividad(request, seccion='likes'):
    """Historial de mis 'me gusta' y mis comentarios."""
    if seccion == 'comentarios':
        comentarios = (Comentario.objects.filter(user=request.user)
                       .select_related('publicacion', 'publicacion__user')
                       .order_by('-creado_el')[:200])
        return render(request, 'cuentas/actividad.html', {'seccion': 'comentarios', 'comentarios': comentarios})
    publicaciones = (request.user.likes_publicaciones.filter(oculta=False)
                     .select_related('user').order_by('-id')[:200])
    return render(request, 'cuentas/actividad.html', {'seccion': 'likes', 'publicaciones': publicaciones})


@login_required
@require_POST
def eliminar_comentario(request, comentario_id):
    """Borra un comentario: lo puede hacer quien lo escribió, el dueño de la publicación o un moderador."""
    comentario = get_object_or_404(Comentario.objects.select_related('publicacion'), id=comentario_id)
    if request.user not in (comentario.user, comentario.publicacion.user) and not request.user.is_staff:
        if _es_ajax(request):
            return JsonResponse({'ok': False}, status=403)
        raise Http404
    publicacion = comentario.publicacion
    comentario.delete()
    if _es_ajax(request):
        return JsonResponse({'ok': True, 'num_comentarios': publicacion.comentarios.count()})
    messages.success(request, 'Comentario eliminado.')
    return _volver(request, reverse('actividad_comentarios'))


# ======================= CONFIGURACIÓN =======================

@never_cache
@login_required
def configuracion(request):
    perfil, _ = Perfil.objects.get_or_create(user=request.user)
    if request.method == 'POST' and request.POST.get('accion') == 'tema':
        tema = request.POST.get('tema')
        if tema in dict(Perfil.TEMAS):
            perfil.tema = tema
            perfil.save(update_fields=['tema'])
            if _es_ajax(request):
                return JsonResponse({'ok': True, 'tema': tema})
            messages.success(request, 'Apariencia actualizada.')
        return redirect('configuracion')
    if request.method == 'POST' and request.POST.get('accion') == 'color':
        color = request.POST.get('color')
        if color in dict(Perfil.COLORES):
            perfil.color = color
            perfil.save(update_fields=['color'])
            if _es_ajax(request):
                return JsonResponse({'ok': True, 'color': color})
            messages.success(request, 'Color actualizado.')
        return redirect('configuracion')
    silenciados = User.objects.filter(silenciado_por__user=request.user).select_related('perfil').order_by('username')
    return render(request, 'cuentas/configuracion.html', {
        'perfil': perfil,
        'silenciados': silenciados,
        'bloqueados': User.objects.filter(bloqueos_recibidos__bloqueador=request.user).select_related('perfil').order_by('username'),
        'num_guardados': request.user.guardados.count(),
        'num_mejores_amigos': request.user.mejores_amigos.count(),
    })


class CambiarContrasenaView(auth_views.PasswordChangeView):
    template_name = 'cuentas/cambiar_contrasena.html'
    success_url = reverse_lazy('configuracion')

    def form_valid(self, form):
        respuesta = super().form_valid(form)   # mantiene la sesión abierta
        messages.success(self.request, '¡Contraseña cambiada!')
        return respuesta



# ======================= REELS =======================

@never_cache
@login_required
def reels(request):
    """Videos verticales a pantalla completa, uno debajo de otro."""
    lista = (Publicacion.objects.filter(es_reel=True, oculta=False)
             .exclude(video='').exclude(video__isnull=True)
             .exclude(user__silenciado_por__user=request.user)
             .exclude(user_id__in=ids_bloqueados(request.user))
             .select_related('user', 'user__perfil')
             .annotate(num_likes=Count('likes', distinct=True), num_comentarios=Count('comentarios', distinct=True))
             .order_by('-id')[:50])
    return render(request, 'cuentas/reels.html', {
        'reels': lista,
        'mis_likes': set(request.user.likes_publicaciones.values_list('id', flat=True)),
        'mis_guardados': set(request.user.guardados.values_list('publicacion_id', flat=True)),
    })



# ======================= HISTORIAS =======================

def _barra_historias(yo):
    """
    Círculos de la parte de arriba del inicio: yo primero, luego la gente que sigo
    con historias sin ver, luego las ya vistas, y al final quienes solo tienen nota.
    """
    seguidos = list(User.objects.filter(seguidores__seguidor=yo).select_related('perfil'))
    personas = [yo] + seguidos
    historias = (Historia.objects.activas().visibles_para(yo)
                 .filter(user__in=personas).values('id', 'user_id', 'solo_mejores_amigos'))
    vistas = set(HistoriaVista.objects.filter(user=yo, historia__in=[h['id'] for h in historias])
                 .values_list('historia_id', flat=True))
    notas = {n.user_id: n.texto for n in Nota.objects.activas().filter(user__in=personas).order_by('creado_el')}

    datos = {}
    for h in historias:
        d = datos.setdefault(h['user_id'], {'total': 0, 'sin_ver': 0, 'mejores': False})
        d['total'] += 1
        if h['id'] not in vistas:
            d['sin_ver'] += 1
        if h['solo_mejores_amigos']:
            d['mejores'] = True

    barra = []
    for persona in personas:
        d = datos.get(persona.id, {'total': 0, 'sin_ver': 0, 'mejores': False})
        nota = notas.get(persona.id)
        if persona != yo and not d['total'] and not nota:
            continue
        barra.append({
            'usuario': persona,
            'es_yo': persona == yo,
            'tiene_historias': d['total'] > 0,
            'sin_ver': d['sin_ver'] > 0,
            'mejores': d['mejores'],
            'nota': nota,
        })
    yo_item, resto = barra[0], barra[1:]
    resto.sort(key=lambda x: (not x['tiene_historias'], not x['sin_ver'], x['usuario'].username.lower()))
    return [yo_item] + resto


@never_cache
@login_required
def crear_historia(request):
    error = ''
    if request.method == 'POST':
        archivo = request.FILES.get('archivo')
        texto = (request.POST.get('texto') or '').strip()[:120]
        if not archivo:
            error = 'Selecciona una foto o un video.'
        else:
            try:
                historia = Historia(user=request.user, texto=texto,
                                    solo_mejores_amigos=bool(request.POST.get('solo_mejores_amigos')))
                if es_video(archivo):
                    historia.video = validar_video(archivo)
                else:
                    historia.imagen = procesar_imagen(archivo, max_lado=1080)
                historia.save()
                messages.success(request, '¡Tu historia ya está publicada! Dura 24 horas.')
                return redirect('inicio')
            except forms.ValidationError as e:
                error = ' '.join(e.messages)
    return render(request, 'cuentas/crear_historia.html', {
        'error': error,
        'num_mejores_amigos': request.user.mejores_amigos.count(),
    })


@never_cache
@login_required
def ver_historias(request, username):
    """Visor a pantalla completa de las historias de una persona."""
    usuario = get_object_or_404(User, username=username)
    if hay_bloqueo(request.user, usuario):
        raise Http404
    historias = list(Historia.objects.activas().visibles_para(request.user).filter(user=usuario))
    if not historias:
        messages.error(request, 'Esta persona no tiene historias activas.')
        return redirect('inicio')

    vistas = set(HistoriaVista.objects.filter(user=request.user, historia__in=historias).values_list('historia_id', flat=True))
    # Empezar por la primera que no he visto (como Instagram)
    inicio = next((i for i, h in enumerate(historias) if h.id not in vistas), 0)

    # Siguiente persona de la barra (para pasar a sus historias al terminar)
    orden = [x['usuario'].username for x in _barra_historias(request.user) if x['tiene_historias']]
    siguiente = None
    if username in orden and orden.index(username) + 1 < len(orden):
        siguiente = orden[orden.index(username) + 1]

    vistas_por_historia = {}
    if usuario == request.user:
        for v in HistoriaVista.objects.filter(historia__in=historias).exclude(user=request.user).select_related('user'):
            vistas_por_historia.setdefault(v.historia_id, []).append(v.user.username)
    for h in historias:
        h.lista_vistas = vistas_por_historia.get(h.id, [])

    return render(request, 'cuentas/historias.html', {
        'usuario_historia': usuario,
        'historias': historias,
        'inicio': inicio,
        'siguiente': siguiente,
        'es_mia': usuario == request.user,
    })


@login_required
@require_POST
def marcar_historia_vista(request, historia_id):
    historia = get_object_or_404(Historia, id=historia_id)
    if historia.user != request.user:
        HistoriaVista.objects.get_or_create(historia=historia, user=request.user)
    return JsonResponse({'ok': True})


@login_required
@require_POST
def eliminar_historia(request, historia_id):
    historia = get_object_or_404(Historia, id=historia_id, user=request.user)
    historia.borrar_archivos()
    historia.delete()
    messages.success(request, 'Historia eliminada.')
    return redirect('inicio')


# ======================= NOTAS =======================

@login_required
@require_POST
def guardar_nota(request):
    """Publica (o reemplaza) mi nota de 24 horas. Si el texto está vacío, la borra."""
    texto = (request.POST.get('texto') or '').strip()[:60]
    Nota.objects.filter(user=request.user).delete()   # solo una nota a la vez
    if texto:
        Nota.objects.create(user=request.user, texto=texto)
        messages.success(request, '📝 Nota publicada. Dura 24 horas.')
    else:
        messages.success(request, 'Nota eliminada.')
    return _volver(request, reverse('inicio'))



# ======================= VERIFICACIÓN DEL CORREO =======================

@never_cache
@login_required
def verificar_correo(request):
    perfil, _ = Perfil.objects.get_or_create(user=request.user)
    if perfil.correo_verificado:
        return redirect('inicio')
    error = ''
    if request.method == 'POST':
        accion = request.POST.get('accion')
        if accion == 'verificar':
            ok, error = correo.comprobar_codigo(request.user, request.POST.get('codigo', ''))
            if ok:
                messages.success(request, '✅ ¡Correo verificado! Bienvenida/o a Fotitos 📸')
                return redirect('inicio')
        elif accion in ('reenviar', 'cambiar'):
            se_puede, espera = correo.puede_reenviar(request.user)
            if accion == 'cambiar':
                nuevo = (request.POST.get('email') or '').strip().lower()
                if not nuevo or '@' not in nuevo:
                    error = 'Escribe un correo válido.'
                elif User.objects.filter(email__iexact=nuevo).exclude(pk=request.user.pk).exists():
                    error = 'Ese correo ya está registrado en otra cuenta.'
                else:
                    request.user.email = nuevo
                    request.user.save(update_fields=['email'])
                    se_puede = True
            if not error:
                if not se_puede:
                    error = f'Espera {espera} segundos para pedir otro código.'
                else:
                    resultado = correo.generar_y_enviar_codigo(request.user)
                    if resultado == 'error':
                        error = 'No pudimos enviar el correo. Intenta de nuevo en un momento.'
                    else:
                        messages.success(request, f'Te enviamos un código nuevo a {request.user.email}.')
                        return redirect('verificar_correo')
    _, espera = correo.puede_reenviar(request.user)
    return render(request, 'cuentas/verificar_correo.html', {
        'error': error,
        'espera': espera,
        'modo_consola': not os.environ.get('BREVO_API_KEY'),
    })


# ======================= BLOQUEAR =======================

@login_required
@require_POST
def bloquear_usuario(request, username):
    """Bloquea o desbloquea a una persona. Al bloquear se rompen los seguimientos en ambos sentidos."""
    usuario = get_object_or_404(User, username=username)
    if usuario == request.user:
        return redirect('perfil', username=username)
    bloqueo = Bloqueo.objects.filter(bloqueador=request.user, bloqueado=usuario)
    if bloqueo.exists():
        bloqueo.delete()
        messages.success(request, f'Desbloqueaste a {usuario.username}.')
    else:
        Bloqueo.objects.create(bloqueador=request.user, bloqueado=usuario)
        Seguimiento.objects.filter(Q(seguidor=request.user, seguido=usuario) | Q(seguidor=usuario, seguido=request.user)).delete()
        MejorAmigo.objects.filter(Q(user=request.user, amigo=usuario) | Q(user=usuario, amigo=request.user)).delete()
        Notificacion.objects.filter(Q(user=request.user, actor=usuario) | Q(user=usuario, actor=request.user)).delete()
        messages.success(request, f'Bloqueaste a {usuario.username}. No podrá ver tu perfil, ni escribirte, ni encontrarte.')
    return _volver(request, reverse('perfil', args=[usuario.username]))


# ======================= MENSAJES DIRECTOS =======================

def _mensajes_no_leidos(usuario):
    """Cuántas conversaciones tienen mensajes que todavía no he leído."""
    return (Mensaje.objects.filter(Q(conversacion__usuario1=usuario) | Q(conversacion__usuario2=usuario),
                                   leido=False)
            .exclude(autor=usuario).exclude(autor_id__in=ids_bloqueados(usuario))
            .values('conversacion').distinct().count())


def _mensaje_json(m, yo):
    from django.utils.timesince import timesince
    datos = {
        'id': m.id,
        'mio': m.autor_id == yo.id,
        'texto': m.texto,
        'hora': timezone.localtime(m.creado_el).strftime('%H:%M'),
        'hace': timesince(m.creado_el).split(',')[0],
        'url_borrar': reverse('eliminar_mensaje', args=[m.id]) if m.autor_id == yo.id else '',
        'publicacion': None,
    }
    p = m.publicacion
    if p is not None:
        disponible = not p.oculta and p.user_id not in ids_bloqueados(yo)
        datos['publicacion'] = {
            'disponible': disponible,
            'url': reverse('publicacion', args=[p.id]) if disponible else '',
            'autor': p.user.username if disponible else '',
            'imagen': (p.miniatura_url or '') if disponible else '',
            'es_video': p.es_video,
            'video': (p.video_url or '') if disponible and p.es_video and not p.miniatura_url else '',
            'descripcion': (p.descripcion or '')[:80] if disponible else '',
        }
    return datos


def _lista_conversaciones(yo):
    bloqueados = ids_bloqueados(yo)
    convs = (Conversacion.objects.filter(Q(usuario1=yo) | Q(usuario2=yo))
             .filter(mensajes__isnull=False).distinct()
             .select_related('usuario1__perfil', 'usuario2__perfil')
             .order_by('-actualizado_el'))
    lista = []
    for c in convs:
        otro = c.otro(yo)
        if otro.id in bloqueados:
            continue
        ultimo = c.mensajes.order_by('-creado_el').first()
        if ultimo is None:
            continue
        if ultimo.publicacion_id and not ultimo.texto:
            vista_previa = 'Envió una publicación'
        else:
            vista_previa = ultimo.texto
        if ultimo.autor_id == yo.id:
            vista_previa = 'Tú: ' + vista_previa
        lista.append({
            'conversacion': c,
            'otro': otro,
            'ultimo': ultimo,
            'vista_previa': vista_previa,
            'sin_leer': c.mensajes.filter(leido=False).exclude(autor=yo).exists(),
        })
    return lista


@never_cache
@login_required
def mensajes(request):
    """Bandeja de entrada: todas mis conversaciones."""
    return render(request, 'cuentas/mensajes.html', {
        'conversaciones': _lista_conversaciones(request.user),
        'chat_activo': None,
    })


@never_cache
@login_required
def chat(request, username):
    otro = get_object_or_404(User.objects.select_related('perfil'), username=username)
    if otro == request.user:
        return redirect('mensajes')
    if hay_bloqueo(request.user, otro):
        messages.error(request, 'No puedes enviar mensajes a esta cuenta.')
        return redirect('mensajes')
    conversacion = Conversacion.entre(request.user, otro, crear=False)
    lista = []
    if conversacion:
        conversacion.mensajes.filter(leido=False).exclude(autor=request.user).update(leido=True)
        lista = [_mensaje_json(m, request.user) for m in
                 conversacion.mensajes.select_related('publicacion', 'publicacion__user').order_by('creado_el')[:300]]
    ultimo_mio = next((m for m in reversed(lista) if m['mio']), None)
    visto = False
    if ultimo_mio and conversacion:
        visto = conversacion.mensajes.filter(id=ultimo_mio['id'], leido=True).exists()
    return render(request, 'cuentas/mensajes.html', {
        'conversaciones': _lista_conversaciones(request.user),
        'chat_activo': otro,
        'mensajes_json': lista,
        'visto': visto,
        'lo_sigo': Seguimiento.objects.filter(seguidor=request.user, seguido=otro).exists(),
    })


@login_required
@require_POST
def enviar_mensaje(request, username):
    otro = get_object_or_404(User, username=username)
    if otro == request.user or hay_bloqueo(request.user, otro):
        return JsonResponse({'ok': False, 'error': 'No puedes enviar mensajes a esta cuenta.'}, status=403)
    texto = (request.POST.get('texto') or '').strip()[:1000]
    publicacion = None
    if request.POST.get('publicacion'):
        publicacion = Publicacion.objects.filter(id=request.POST.get('publicacion'), oculta=False).first()
    if not texto and not publicacion:
        return JsonResponse({'ok': False, 'error': 'Escribe un mensaje.'}, status=400)
    conversacion = Conversacion.entre(request.user, otro)
    m = Mensaje.objects.create(conversacion=conversacion, autor=request.user, texto=texto, publicacion=publicacion)
    Conversacion.objects.filter(id=conversacion.id).update(actualizado_el=timezone.now())
    if _es_ajax(request):
        return JsonResponse({'ok': True, 'mensaje': _mensaje_json(m, request.user)})
    return redirect('chat', username=otro.username)


@login_required
def estado_chat(request, username):
    """El chat la consulta cada pocos segundos: mensajes nuevos, borrados y si vio mi último mensaje."""
    otro = get_object_or_404(User, username=username)
    if hay_bloqueo(request.user, otro):
        return JsonResponse({'bloqueado': True, 'nuevos': [], 'ids': [], 'visto': False})
    conversacion = Conversacion.entre(request.user, otro, crear=False)
    if not conversacion:
        return JsonResponse({'nuevos': [], 'ids': [], 'visto': False})
    try:
        desde = int(request.GET.get('desde', 0))
    except ValueError:
        desde = 0
    conversacion.mensajes.filter(leido=False).exclude(autor=request.user).update(leido=True)
    nuevos = [_mensaje_json(m, request.user) for m in
              conversacion.mensajes.filter(id__gt=desde).select_related('publicacion', 'publicacion__user')]
    ids = list(conversacion.mensajes.values_list('id', flat=True))
    ultimo_mio = conversacion.mensajes.filter(autor=request.user).order_by('-id').first()
    return JsonResponse({
        'nuevos': nuevos,
        'ids': ids,       # para quitar de la pantalla los mensajes que se anularon
        'visto': bool(ultimo_mio and ultimo_mio.leido),
        'mensajes_no_leidos': _mensajes_no_leidos(request.user),
    })


@login_required
@require_POST
def eliminar_mensaje(request, mensaje_id):
    """Anular el envío: solo quien lo mandó."""
    m = get_object_or_404(Mensaje, id=mensaje_id, autor=request.user)
    otro = m.conversacion.otro(request.user)
    m.delete()
    if _es_ajax(request):
        return JsonResponse({'ok': True})
    return redirect('chat', username=otro.username)


@login_required
def buscar_para_mensaje(request):
    """Buscador del botón 'Nuevo mensaje' y de 'Enviar publicación'. Sin texto: la gente que sigo."""
    consulta = request.GET.get('q', '').strip().lstrip('@')
    personas = User.objects.exclude(pk=request.user.pk).exclude(pk__in=ids_bloqueados(request.user))
    if consulta:
        personas = personas.filter(Q(username__icontains=consulta) | Q(first_name__icontains=consulta) | Q(last_name__icontains=consulta))
    else:
        personas = personas.filter(seguidores__seguidor=request.user)
    resultado = []
    for u in personas.select_related('perfil').order_by('username')[:20]:
        perfil = getattr(u, 'perfil', None)
        resultado.append({
            'username': u.username,
            'nombre': f'{u.first_name} {u.last_name}'.strip(),
            'foto': perfil.foto.url if perfil and perfil.foto else '',
            'url_chat': reverse('chat', args=[u.username]),
            'url_enviar': reverse('enviar_mensaje', args=[u.username]),
        })
    return JsonResponse({'personas': resultado})
