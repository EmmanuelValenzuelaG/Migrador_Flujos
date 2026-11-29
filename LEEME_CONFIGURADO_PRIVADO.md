# Entrega configurada privada

Este paquete contiene el `.env` de tu ZIP original, con credenciales. Es exclusivamente para tu equipo autorizado. No compartir, subir a repositorios ni adjuntar a tickets.

La configuración pasa el verificador local sin conexiones de red. No se modificaron los servidores ni se comprobaron la vigencia de los PAT, la contraseña Oracle, la conectividad o la CA interna.

Si ya instalaste las dependencias y obtuviste la comprobación enviada en el chat, basta con copiar el archivo `.env` de este paquete junto a `flow_app.py` en tu instalación existente y ejecutar `iniciar.bat`. Conserva tu entorno `.venv`. Para una instalación nueva, sigue el README; este paquete ya incluye `.env`, por lo que no debes reemplazarlo por `.env.example`.

Python 3.12.10 y las dependencias del reporte que enviaste superaron la comprobación local. No necesitas cambiar Python para corregir este error.

Después de iniciar, cualquier fallo de certificados, conectividad o autenticación debe revisarse contra la infraestructura real. Puedes compartir el mensaje de error ocultando contraseñas, tokens y cadenas sensibles; no envíes el contenido de `.env`.
