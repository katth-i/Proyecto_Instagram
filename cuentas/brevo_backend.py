"""
Envía los correos de Django (por ejemplo "¿Olvidaste tu contraseña?") con la API de Brevo.
Render bloquea el SMTP, por eso se usa HTTPS. Sin BREVO_API_KEY, el correo se muestra en la terminal.
"""
import json
import logging
import os
import urllib.request

from django.core.mail.backends.base import BaseEmailBackend
from django.core.mail.backends.console import EmailBackend as ConsolaBackend

logger = logging.getLogger(__name__)


class BrevoEmailBackend(BaseEmailBackend):
    def send_messages(self, mensajes):
        clave = os.environ.get('BREVO_API_KEY')
        remitente = os.environ.get('BREVO_REMITENTE')
        if not clave or not remitente:
            return ConsolaBackend(fail_silently=self.fail_silently).send_messages(mensajes)

        enviados = 0
        for m in mensajes:
            html = next((contenido for contenido, tipo in getattr(m, 'alternatives', []) if tipo == 'text/html'), None)
            datos = {
                'sender': {'name': 'Fotitos', 'email': remitente},
                'to': [{'email': correo} for correo in m.to],
                'subject': m.subject,
                'textContent': m.body,
            }
            if html:
                datos['htmlContent'] = html
            peticion = urllib.request.Request(
                'https://api.brevo.com/v3/smtp/email', data=json.dumps(datos).encode('utf-8'), method='POST',
                headers={'api-key': clave, 'content-type': 'application/json', 'accept': 'application/json'},
            )
            try:
                with urllib.request.urlopen(peticion, timeout=15) as respuesta:
                    if respuesta.status in (200, 201, 202):
                        enviados += 1
            except Exception as error:
                logger.error('No se pudo enviar el correo con Brevo: %s', error)
                if not self.fail_silently:
                    raise
        return enviados
