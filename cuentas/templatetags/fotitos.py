"""Filtros propios para las plantillas: {% load fotitos %}"""
import re

from django import template
from django.contrib.auth.models import User
from django.urls import reverse
from django.utils.html import escape
from django.utils.safestring import mark_safe

register = template.Library()

PATRON_MENCION = re.compile(r'@([A-Za-z0-9._]+)')


@register.filter
def menciones(texto):
    """Convierte @usuario en un enlace a su perfil (solo si la cuenta existe). Seguro contra HTML."""
    if not texto:
        return ''
    texto = escape(texto)
    nombres = {n.lower() for n in PATRON_MENCION.findall(texto)}
    existentes = {u.lower(): u for u in User.objects.filter(username__in=_variantes(nombres)).values_list('username', flat=True)} if nombres else {}
    if nombres and len(existentes) < len(nombres):   # por si escribieron con otras mayúsculas
        for n in nombres - set(existentes):
            u = User.objects.filter(username__iexact=n).values_list('username', flat=True).first()
            if u:
                existentes[n] = u

    def reemplazar(m):
        real = existentes.get(m.group(1).lower())
        if not real:
            return m.group(0)
        return f'<a href="{reverse("perfil", args=[real])}" class="mencion">@{real}</a>'

    return mark_safe(PATRON_MENCION.sub(reemplazar, texto))


def _variantes(nombres):
    return list(nombres)
