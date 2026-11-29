# Migrador de Flujos 6.0 — Estabilidad, limpieza y app de escritorio (Windows 11 + macOS)

Base: la versión 5.1.1 de esta carpeta (Flask + Waitress + Vue compilado en `static/vue`, login Oracle con roles, migración de flujos/fuentes/libros, permisos, OneDrive/Graph, scheduler, respaldos). **Funciona en producción**: no se pierde funcionalidad. Objetivos, en orden: 1) que no se caiga, 2) borrar lo que sobra y ordenar el código, 3) app de escritorio para Windows 11 y macOS.

---

## 1. Estabilidad (prioridad máxima; test para cada punto)

Problemas detectados en el código y en el log real de producción:

1. **ORA-01745 al guardar roles** (`/api/admin/user/roles`, `migration_routes.py` ~l.190-205): la variable de enlace `:by` es palabra reservada de Oracle. Renombrar a `:modified_by`/`:created_by` en todas las sentencias. Revisa **todas** las sentencias SQL del proyecto buscando nombres de bind reservados (`by`, `uid`, `level`, `date`, `user`, `size`, `mode`, `order`, `group`, `comment`…) y renómbralos. Test que recorra los SQL del código y falle si un bind usa una palabra reservada de Oracle.
2. **Sesión Tableau compartida entre hilos** (`tableau.py`: `_TB_POOL`, `_server_conn`, `_tb_reset`, `tb_call`). Un PAT admite una sola sesión: si dos hilos reciben 401 a la vez, ambos hacen `_tb_reset` + `sign_in` y cada inicio de sesión invalida al otro → cascada de errores ("a veces se cae / no carga"). Implementar:
   - Re-autenticación **single-flight** por servidor: un `Lock` por servidor + contador de generación. Si un hilo recibe 401 con la generación N y otro ya reconectó (generación N+1), sólo reintenta con la nueva sesión sin volver a firmar.
   - Ningún código fuera de `tableau.py` llama `sign_in`/`sign_out` ni usa `_TB_POOL` directamente; todo pasa por `tb_call` (hoy `_dest_ds_full` y otros usan `_server_conn` sin reintento → corregir todos los usos).
   - Keep-alive opcional: si la sesión no se usa en X minutos, verificar con una llamada barata autenticada antes de usarla.
   - Tests con un servidor TSC simulado y varios hilos: N hilos con 401 simultáneo → exactamente 1 `sign_in`.
3. **Estado global `state` (dict) mutado desde 16 hilos sin protección**: encapsular en un objeto con lock (o lock por clave) y caché con TTL; nunca cachear resultados fallidos; invalidar cachés al reconectar.
4. **TLS corporativo**: el log muestra `CERTIFICATE_VERIFY_FAILED: unable to get local issuer certificate` y el uso de `iniciar_sin_validar_certificado.bat`. Usar `truststore` (instalado) para que Python confíe en el **almacén de certificados del sistema** (Windows/macOS, donde está la CA corporativa): `truststore.inject_into_ssl()` al arranque, antes de crear sesiones. Mantener `TABLEAU_CA_BUNDLE` como opción. **Eliminar** el modo inseguro (`FLOW_TABLEAU_INSECURE_ONCE` y el .bat): si falla la verificación, mensaje claro en español con la solución. Aplica igual a Oracle no (thin usa TCP), y a Graph/MSAL sí.
5. **Hilos de fondo** (`threading.Thread` en `migration_routes.py` y scheduler): toda excepción se captura, se registra y se refleja en el estado de la operación; ningún hilo muere en silencio dejando la UI esperando. Timeouts en todas las llamadas de red (ya hay `(15, 300)` en Tableau; revisa Graph, Oracle pool `getmode`/`wait_timeout`, descargas).
6. **Pool Oracle**: si la BD se reinicia o la conexión queda muerta, `ora_query`/`ora_transaction` deben recuperarse (ping/validación del pool, `pool.acquire()` con timeout, recrear el pool ante `DPY-4011`/`ORA-03113`/`ORA-03114`/`DPY-1001`) en lugar de fallar para siempre hasta reiniciar.
7. **Errores no controlados**: handler global de Flask que registre la traza en el log y devuelva JSON en español sin trazas ni secretos. Revisa los `except Exception: pass` que ocultan fallos reales y deja los que de verdad son "best effort" comentados.
8. **Una sola instancia**: hoy dos instancias pelean por el puerto y por la sesión PAT. Bloqueo de instancia en el directorio de datos (archivo lock con PID/puerto); al abrir otra, enfocar/avisar.
9. Log: rotación ya existe; añade un identificador de operación por migración para seguir una ejecución completa en el log. La redacción de secretos (`SecretFormatter`) debe cubrir también secretos del almacén seguro, tokens de Graph y el `X-Tableau-Auth`.
10. Lee el resto del código (`flows.py`, `workbooks.py`, `permissions.py`, `scheduler.py`, `graph.py`, `auth.py`, `safety.py`) buscando otras causas de caída o bloqueo y corrígelas. Documenta todo en `REVIEW.md`.

## 2. Limpieza: borrar lo que sobra

Eliminar (con `git rm`), verificando antes con `grep` que nada en ejecución lo usa:
- `actualizacion/` (copia del parche de interfaz), `respaldos_interfaz/`, `instalar_interfaz.py`, `test_installer.py`, `Actualizar_Temas_PF.bat`, `Reparar_Temas_PF.bat`, `iniciar_sin_validar_certificado.bat`.
- Notas de parches: `LEEME_CORRECCION_TLS.md`, `LEEME_REPARACION_TEMAS.md`, `LEEME_TEMAS_PF.md`, `LEEME_CONFIGURADO_PRIVADO.md`, `PRUEBAS_TLS.txt`. Lo que siga siendo útil se integra al README.
- Manifiestos de entrega: `MANIFEST_SHA256.txt`, `SHA256.txt`, `archivos.json`.
- Evidencias y capturas de entrega: `docs/evidencias/`, `vistas_previas/`, `pruebas/*.txt` y `pruebas/*.json`. `pruebas/test_preferences.py` se mueve a `tests/`. `docs/INFORME_VALIDACION.md` y `docs/ACEPTACION_PRODUCCION.md` se resumen en un `docs/CAMBIOS.md` actualizado o se eliminan si quedan obsoletos.
- Archivos duplicados (`static/vue/.vite/manifest 2.json`) y la salida compilada se regenera con `npm run build`.
- La ruta `/legacy` y su plantilla si ya no las usa la interfaz Vue. Las comprobaciones de `flow_app.py` sobre "actualización de temas incompleta / Reparar_Temas_PF.bat" (artefacto del parche).
- `iniciar.bat` / `iniciar.command` se reemplazan por la app de escritorio (§4) y un modo desarrollo documentado.
- Código muerto: funciones/rutas sin uso, imports no usados, compatibilidad con TSC 0.28 si ya no aplica (se usa 0.40).

## 3. Estructura

- Partir `migrador/migration_routes.py` (1648 líneas, 118 funciones) en **Blueprints** de Flask por dominio: `routes/auth.py` (login/logout/me), `routes/admin.py` (usuarios, roles, configuración), `routes/flows.py` (inspect, migrate, compare, display settings), `routes/datasources.py`, `routes/workbooks.py`, `routes/permissions.py`, `routes/onedrive.py`, `routes/scheduler.py`, `routes/system.py`. La lógica de negocio sale de las rutas hacia los módulos de dominio existentes (`flows.py`, `workbooks.py`, `permissions.py`…). Ningún archivo > ~400 líneas, ninguna función > ~80.
- Mantén **exactamente** las mismas URLs y contratos JSON que usa el frontend (o actualiza ambos y los tests).
- `core.py`: separar configuración (`config.py`), logging (`logging_setup.py`), rutas de datos (`paths.py`) y app factory (`create_app()`), sin efectos secundarios al importar (hoy importar `migrador` carga `.env`, crea `logs/` y escribe en el log — eso rompe tests y el empaquetado).
- `migrador/__main__.py` como punto de entrada único: `python -m migrador` (escritorio), `--browser` (modo navegador actual, para desarrollo), `--smoke-test`, `--port`.

## 4. App de escritorio (Windows 11 + macOS) con pywebview

- `migrador/desktop.py`: arranca Waitress en un hilo en `127.0.0.1` con puerto libre (o `FLOW_PORT`), espera a que responda y abre `webview.create_window("Migrador de Flujos", url, width=1360, height=860, min_size=(1100, 700))`; en Windows `gui="edgechromium"` (WebView2, incluido en Windows 11). Al cerrar la ventana: detiene Waitress, cierra sesiones Tableau (sign_out), cierra el pool Oracle y sale. Import diferido de `webview`.
- La sesión Flask (cookie HttpOnly, SameSite Strict) funciona igual dentro de la ventana. Login Oracle y roles **se mantienen**.
- Puente nativo mínimo (`js_api`): `pick_folder()`, `save_file(nombre)`, `open_path(ruta)` limitado a `data/backups` y descargas generadas. El frontend lo usa si `window.pywebview` existe; si no, sigue como hoy.
- **Datos por usuario del sistema** (la app empaquetada no puede escribir junto al ejecutable, sobre todo en macOS): `paths.py` define el directorio de datos — Windows `%APPDATA%\Migrador de Flujos\`, macOS `~/Library/Application Support/Migrador de Flujos/` — con `data/` (sqlite, secret.key, backups), `logs/` y `.env`. **Migración automática**: si existe `.env`, `data/` o `logs/` junto al ejecutable/proyecto (instalación 5.1.1) y no en el nuevo directorio, copiarlos una vez y dejar constancia en el log. Variable `FLOW_DATA_DIR` para forzar otra carpeta.
- **Secretos fuera de `.env`**: `SOURCE_PAT_VALUE`, `DEST_PAT_VALUE`, `ORA_PASSWORD`/`ORACLE_PASSWORD` se guardan en el almacén seguro del sistema con `keyring` (macOS `keyring.backends.macOS.Keyring`, Windows `keyring.backends.Windows.WinVaultKeyring`; nunca backends en texto plano). Al arrancar, si el `.env` trae esos valores, moverlos al almacén y vaciarlos en el `.env` (escritura atómica), registrando sólo "secreto migrado". El editor de configuración de administración escribe secretos al almacén y **no los devuelve al navegador** (sólo "configurado: sí/no" y un campo para reemplazar). Si no hay almacén seguro: seguir leyendo de `.env` con aviso.
- Rutas con `pathlib`; nombres de archivo de respaldos/descargas válidos en Windows.
- Empaquetado: `packaging/migrador.spec` (PyInstaller, `windowed`) que incluye `templates/`, `static/` y `static/vue`; `scripts/build_windows.ps1` (genera `Migrador de Flujos.exe`) y `scripts/build_mac.sh` (genera `Migrador de Flujos.app`), cada uno compila el frontend y corre PyInstaller. Icono a partir de `static/pf-icon.svg` (conversión a .ico/.icns si las herramientas existen). `resource_path` con `sys._MEIPASS` ya existe: verifícalo para todos los recursos. No ejecutes PyInstaller aquí; valida que el `.spec` compile como Python.
- `requirements.txt`/`requirements.lock`: añadir `pywebview`, `truststore`, `keyring`; `pyinstaller` como dependencia de desarrollo (`requirements-dev.txt`).

## 5. Tests y verificación
- Los 73 tests actuales siguen pasando (ajusta imports por la reestructura, no debilites asserts).
- Nuevos: binds Oracle reservados; re-auth single-flight con hilos; recuperación del pool Oracle; excepciones en hilos de fondo reflejadas en el estado; handler global sin trazas; truststore inyectado y modo inseguro eliminado; instancia única; `paths.py` y migración de datos (simulando Windows/macOS con `platform.system()` parcheado); migración de secretos de `.env` al almacén (almacén en memoria); el editor de configuración no devuelve secretos; `desktop.py` con `webview` simulado (URL, puente limitado, cierre ordenado); importar `migrador` no tiene efectos secundarios.
- `python -m migrador --smoke-test`: crea la app con Oracle y Tableau simulados, inicia sesión con un usuario de prueba con roles, lista contenido, inspecciona y **simula** una migración de flujo, fuente y libro, y sale con código 0. Sin red.
- `cd frontend && npm run build && npm test` sin errores.

## 6. Documentación
- `README.md` reescrito en español: qué es, instalación en Windows 11 y macOS (Python 3.12+, `pip install -r requirements.txt`), ejecución (`python -m migrador`), modo navegador, empaquetado con los scripts, dónde quedan datos/logs/secretos en cada sistema, cómo se migra una instalación 5.1.1, TLS corporativo con truststore, roles.
- `REVIEW.md`: cada problema encontrado (archivo, causa, corrección, test), lo eliminado y por qué, riesgos que quedan.
- Versión `6.0.0` en `core.__version__`/`package.json`.
