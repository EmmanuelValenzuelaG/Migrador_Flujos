# PF — Temas claro y oscuro por usuario

## Instalación

1. Cierra el migrador.
2. Extrae todo el ZIP en una carpeta aparte.
3. Ejecuta `Actualizar_Temas_PF.bat`.
4. Pega la carpeta donde está `flow_app.py`, por ejemplo `C:\Users\evalenzuelag\Documents\Migrador_Flujos_v5.1.1`.
5. Inicia el migrador con el mismo archivo que ya te funciona. Actualiza el navegador con **Ctrl+F5**.

La actualización ya incluye compilada la interfaz PF anterior; puede instalarse tanto sobre la versión original 5.1.1 como sobre la actualización visual UI1. No necesitas Node.js, dependencias nuevas ni cambios en Oracle.

## Uso

Después de iniciar sesión, en la barra superior aparecen **Claro** (sol) y **Oscuro** (luna). En móvil se muestran los iconos con sus nombres accesibles. Al cambiar el tema se aplica y guarda para la cuenta autenticada; un aviso accesible confirma el resultado.

La preferencia vuelve a cargarse al recargar, cerrar/reabrir el navegador o iniciar otra sesión. Un usuario nuevo empieza en claro. Otra cuenta puede elegir su propio tema. El cambio no afecta a los demás usuarios.

La pantalla de ingreso permanece en claro antes de identificar al usuario; una vez autenticado se aplica su preferencia. La página principal autenticada recibe el tema desde el servidor al renderizarse, antes de cargar JavaScript.

## Almacenamiento

Las preferencias se guardan localmente en `data/user_preferences.sqlite3`, asociadas al identificador Oracle del usuario autenticado. El endpoint no acepta un identificador arbitrario de cuenta para leer o escribir preferencias ajenas.

La preferencia se comparte entre navegadores que accedan a **la misma instalación**. Instalaciones en equipos diferentes tienen archivos de datos independientes; no se sincroniza esta configuración con Oracle ni entre equipos. Conservar la carpeta `data/` al mover o actualizar la instalación y asegurar permisos de escritura. No borrar `user_preferences.sqlite3` si se quieren mantener las elecciones.

Si falla el guardado, la interfaz recupera el tema anterior y muestra un error. No informa que se guardó si la escritura falló.

## Alcance y respaldo

El instalador actualiza `static/`, `templates/`, `frontend/` y únicamente dos archivos del backend: `migrador/preferences.py` (nuevo) y `migrador/__init__.py` (registro del módulo). Conserva `.env`, `.venv`, `data/`, autenticación, conexiones, migraciones, certificados y archivos de arranque.

Guarda un respaldo previo en `respaldos_interfaz/<fecha-id>/` y muestra la ruta al terminar. Para restaurar, con el migrador cerrado:

```bat
"C:\ruta\del\migrador\.venv\Scripts\python.exe" "C:\ruta\de\la\actualizacion\instalar_interfaz.py" "C:\ruta\del\migrador" --restaurar "C:\ruta\del\migrador\respaldos_interfaz\FECHA-ID"
```

La recuperación repone los archivos anteriores sin eliminar la base de preferencias ni otros datos de ejecución. Los recursos nuevos que dejan de referenciarse pueden permanecer en disco.

## Pruebas

- 88 pruebas backend aprobadas, incluidas 15 nuevas de preferencias: persistencia, cuentas independientes, autorización, JSON inválido, fallo de almacenamiento, renderizado inicial y escrituras concurrentes.
- 13 pruebas de navegador aprobadas, incluidas cambio de tema, recarga, usuario distinto, fallo de guardado y móvil.
- 6 pruebas del cliente HTTP aprobadas.
- 6 pruebas del instalador y recuperación aprobadas.
- Build productivo Vue correcto. Capturas con datos simulados incluidas.

El tema oscuro cubre navegación, formularios, selectores, descripciones, tablas, administración, configuración, alertas y consola. El logotipo oficial mantiene sus colores sobre una base blanca para conservar su legibilidad.
