# Reparación del 404 de temas por usuario

El mensaje 404 confirma que el frontend solicita `/api/preferences`, pero el servidor que atiende la petición no tiene esa ruta. Puede ser una actualización parcial, otra carpeta de instalación o un proceso anterior que sigue ejecutándose. Los registros disponibles no permiten distinguir cuál de esos casos ocurrió en tu equipo.

## Aplicación en Windows

1. En la ventana donde está ejecutándose el migrador, presiona **Ctrl+C** y cierra esa consola. Cerrar la pestaña del navegador no detiene Waitress. Si hay varias consolas del migrador, cierra las instancias anteriores.
2. Extrae completamente este ZIP en una carpeta aparte.
3. Ejecuta `Reparar_Temas_PF.bat`.
4. Indica la carpeta de la aplicación que usas para iniciar, donde está `flow_app.py`. En el registro era `C:\Users\evalenzuelag\Documents\Migrador_Flujos_v5.1.1`.
5. El reparador comprueba que el puerto esté libre, respalda archivos, instala la actualización completa y verifica en un proceso Python nuevo que las rutas GET/POST existen y están protegidas. No conecta a Oracle ni a Tableau para esa comprobación.
6. Inicia con **el mismo BAT que ya te funciona**, incluido el arranque TLS alternativo si ese es el que utilizas. La consola nueva debe indicar **“Temas por usuario: rutas GET/POST activas.”**
7. Actualiza el navegador con **Ctrl+F5**, inicia sesión y elige Claro u Oscuro. Recarga para verificar que se conserve.

Si el reparador dice que el puerto sigue ocupado, no modificará los archivos. Cierra la consola anterior que lo está utilizando y repite el paso 3. No ejecutes varias instalaciones simultáneamente en el mismo puerto. El reparador no mata procesos automáticamente, para no interrumpir una migración en curso.

## Correcciones incluidas

- Registro explícito de preferencias en el arranque, además del registro normal del paquete.
- Comprobación de GET/POST `/api/preferences` después de instalar.
- Nuevo arranque que enlaza el puerto antes de abrir el navegador: si otra instancia lo ocupa, informa el problema sin abrir accidentalmente el servidor anterior.
- Mensaje claro en la interfaz si la ruta está ausente, sin imprimir HTML. Los botones se deshabilitan en ese caso para evitar intentos repetidos.
- Interfaz PF y temas por usuario incluidos de forma acumulativa; no requiere aplicar paquetes anteriores de interfaz.

La preferencia sigue guardándose por usuario autenticado en `data/user_preferences.sqlite3`. No se reemplaza por una preferencia global del navegador. Esta reparación conserva `.env`, `.venv`, `data/` y los archivos de certificados/conexiones/autenticación. No necesita dependencias nuevas ni cambios en Oracle.

Se actualizan `static/`, `templates/`, `frontend/`, `migrador/__init__.py`, `migrador/preferences.py`, `flow_app.py` y `scripts/check_preferences.py`. Se crea respaldo de los archivos anteriores en `respaldos_interfaz/<fecha-id>/`. Si falla la verificación de rutas, se restauran los archivos que existían antes.

## Verificación manual opcional, sin red corporativa

Desde la carpeta instalada:

```bat
.venv\Scripts\python.exe scripts\check_preferences.py
```

Debe devolver `ok: true`, `preferences_registered: true`, ambos códigos sin sesión en **401** y `network_attempted: false`. Esos 401 son esperados: prueban que la ruta existe y exige sesión. Un 404 sería una ruta ausente.

## Recuperación

Con la aplicación cerrada:

```bat
"C:\ruta\del\migrador\.venv\Scripts\python.exe" "C:\ruta\de\esta\reparacion\instalar_interfaz.py" "C:\ruta\del\migrador" --restaurar "C:\ruta\del\migrador\respaldos_interfaz\FECHA-ID"
```

La recuperación conserva la base de preferencias. Los archivos nuevos que dejan de ser referenciados pueden permanecer en disco sin alterar la interfaz anterior.
