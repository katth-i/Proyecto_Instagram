# Configuración de Gunicorn (Render lo lee solo al ejecutar "gunicorn config.wsgi")
# Subir un video a Cloudinary puede tardar más de 30 s (el límite por defecto).
timeout = 120
