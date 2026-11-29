"""
Envío del código de verificación por correo usando la API de Brevo (por HTTPS).

Render gratis bloquea el envío de correos por SMTP, por eso se usa la API web.
Variables de entorno (en Render):
    BREVO_API_KEY     -> la clave de API de Brevo (empieza con xkeysib-)
    BREVO_REMITENTE   -> el correo remitente verificado en Brevo (por ejemplo tu Gmail)

Si no hay BREVO_API_KEY (por ejemplo en tu computadora), el código se muestra en la terminal.
"""
import json
import logging
import os
import secrets
import urllib.request

from django.contrib.auth.hashers import check_password, make_password
from django.utils import timezone

logger = logging.getLogger(__name__)

MINUTOS_VALIDEZ = 15
MAX_INTENTOS = 5
SEGUNDOS_ENTRE_REENVIOS = 60


def generar_y_enviar_codigo(usuario):
    """Crea un código nuevo de 6 dígitos, lo guarda cifrado y lo envía al correo del usuario."""
    perfil = usuario.perfil
    codigo = f"{secrets.randbelow(1_000_000):06d}"
    perfil.codigo_hash = make_password(codigo)          # nunca se guarda el código en texto plano
    perfil.codigo_creado_el = timezone.now()
    perfil.codigo_intentos = 0
    perfil.save(update_fields=['codigo_hash', 'codigo_creado_el', 'codigo_intentos'])
    return _enviar(usuario, codigo)


def comprobar_codigo(usuario, codigo):
    """Devuelve (True, '') si el código es correcto; si no, (False, motivo)."""
    perfil = usuario.perfil
    if not perfil.codigo_hash or not perfil.codigo_creado_el:
        return False, 'Pide un código nuevo.'
    if (timezone.now() - perfil.codigo_creado_el).total_seconds() > MINUTOS_VALIDEZ * 60:
        return False, 'El código venció. Pide uno nuevo.'
    if perfil.codigo_intentos >= MAX_INTENTOS:
        return False, 'Demasiados intentos. Pide un código nuevo.'
    if not check_password((codigo or '').strip(), perfil.codigo_hash):
        perfil.codigo_intentos += 1
        perfil.save(update_fields=['codigo_intentos'])
        quedan = MAX_INTENTOS - perfil.codigo_intentos
        return False, f'Código incorrecto. Te quedan {quedan} intento{"s" if quedan != 1 else ""}.'
    perfil.correo_verificado = True
    perfil.codigo_hash = ''
    perfil.save(update_fields=['correo_verificado', 'codigo_hash'])
    return True, ''


def puede_reenviar(usuario):
    perfil = usuario.perfil
    if not perfil.codigo_creado_el:
        return True, 0
    pasaron = (timezone.now() - perfil.codigo_creado_el).total_seconds()
    espera = int(SEGUNDOS_ENTRE_REENVIOS - pasaron)
    return espera <= 0, max(espera, 0)


def _enviar(usuario, codigo):
    clave = os.environ.get('BREVO_API_KEY')
    remitente = os.environ.get('BREVO_REMITENTE')
    if not clave or not remitente:
        # Modo desarrollo: no hay servicio de correo configurado
        print(f"\n===== [Fotitos] Código de verificación para {usuario.email}: {codigo} =====\n", flush=True)
        return 'consola'

    nombre = usuario.first_name or usuario.username
    html = f"""
    <div style="font-family: Arial, sans-serif; max-width: 420px; margin: auto; padding: 24px; border: 1px solid #f6cfdd; border-radius: 16px;">
      <h1 style="color: #e75480; text-align: center; margin: 0 0 10px;">Fotitos</h1>
      <p>Hola {nombre} 👋</p>
      <p>Tu código para verificar tu cuenta es:</p>
      <p style="font-size: 34px; font-weight: bold; letter-spacing: 8px; text-align: center; color: #4a2b3a;
                background: #fff0f5; padding: 14px; border-radius: 12px;">{codigo}</p>
      <p style="color: #a07a8b; font-size: 13px;">Vence en {MINUTOS_VALIDEZ} minutos. Si no creaste una cuenta en Fotitos, ignora este correo.</p>
    </div>"""
    datos = json.dumps({
        'sender': {'name': 'Fotitos', 'email': remitente},
        'to': [{'email': usuario.email, 'name': nombre}],
        'subject': f'{codigo} es tu código de Fotitos',
        'htmlContent': html,
    }).encode('utf-8')
    peticion = urllib.request.Request(
        'https://api.brevo.com/v3/smtp/email', data=datos, method='POST',
        headers={'api-key': clave, 'content-type': 'application/json', 'accept': 'application/json'},
    )
    try:
        with urllib.request.urlopen(peticion, timeout=15) as respuesta:
            return 'enviado' if respuesta.status in (200, 201, 202) else 'error'
    except Exception as error:
        logger.error('No se pudo enviar el correo con Brevo: %s', error)
        return 'error'
