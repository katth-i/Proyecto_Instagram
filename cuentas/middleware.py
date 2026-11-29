"""Obliga a verificar el correo antes de usar Fotitos."""
from django.shortcuts import redirect
from django.urls import reverse

RUTAS_LIBRES = ('/verificar/', '/logout/', '/static/', '/media/', '/admin/', '/login/', '/registro/')


class VerificacionCorreoMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        usuario = getattr(request, 'user', None)
        if usuario is not None and usuario.is_authenticated and not usuario.is_staff:
            perfil = getattr(usuario, 'perfil', None)
            sin_verificar = perfil is not None and not perfil.correo_verificado
            if sin_verificar and not request.path.startswith(RUTAS_LIBRES):
                return redirect(reverse('verificar_correo'))
        return self.get_response(request)
