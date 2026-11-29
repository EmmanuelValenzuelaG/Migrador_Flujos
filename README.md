# Migrador de Flujos 5.1.1 — candidato a producción

Entrega corregida y validada localmente el 19 de octubre de 2026. El backend usa Flask/Waitress y la interfaz Vue viene compilada. No se necesita Node.js para ejecutar la aplicación.

**Estado: candidato para aceptación en la red corporativa.** Las pruebas locales no certifican la conexión real a Oracle/Tableau/Graph, la ejecución de flujos, las credenciales embebidas ni la compatibilidad de todos los paquetes de la empresa. No se ha publicado contenido ni modificado la red interna durante la revisión.

## Instalación en Windows

Usar Python 3.14 de 64 bits para reproducir la versión del runtime probado. El código admite 3.11–3.14, pero otras versiones y Windows requieren su propia aceptación; no se han ejecutado en este equipo macOS.

```bat
py -3.14 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.lock
# Este paquete privado ya incluye .env; no reemplazarlo.
```

Configurar `.env` con los valores del equipo autorizado, o copiar su `.env` existente tras revisarlo. No usar la llave de sesión que venía en el ZIP original: se genera una nueva por instalación. No instalar ni copiar un `.venv` de otro sistema.

```bat
.venv\Scripts\python.exe scripts\preflight.py --config
iniciar.bat
```

## Instalación en macOS o Linux

```sh
python3.14 -m venv .venv
.venv/bin/python -m pip install -r requirements.lock
# Este paquete privado ya incluye .env; no reemplazarlo.
# Completar .env en el equipo autorizado.
.venv/bin/python scripts/preflight.py --config
.venv/bin/python flow_app.py
```

En macOS, `iniciar.command` permite iniciar después de instalar y configurar. No usar el Python 3.9 de sistema de macOS: el paquete entregado exige una versión moderna con OpenSSL.

La URL predeterminada es `http://127.0.0.1:55480`. `FLOW_PORT` permite cambiarla y `FLOW_OPEN_BROWSER=0` evita abrir el navegador. Se escucha únicamente en loopback. Usar una sola instancia del proceso; la aplicación contiene estado compartido en memoria. Esta entrega no configura un servicio de Windows, un proxy inverso ni exposición a otros equipos.

## Configuración

Ver `.env.example`. Las claves `SOURCE_*` corresponden a Test/PreProd y `DEST_*` a Producción. `SOURCE_SITE` y `DEST_SITE` pueden quedar vacíos para el sitio predeterminado. Oracle acepta `ORA_USER`, `ORA_PASSWORD`, `ORA_TNS_ALIAS`, o los alias previos `ORACLE_USER`, `ORACLE_PASSWORD`, `ORACLE_DSN`.

La validación TLS está habilitada. Para certificados internos, configurar `TABLEAU_CA_BUNDLE` con una ruta absoluta a un PEM de la CA corporativa. No existe una opción de producción que desactive la validación. Los clientes directos de descargas y del scheduler usan la sesión configurada con esa CA.

Roles predeterminados: 224 administración, 225 flujos, 226 fuentes y 227 libros. `ORACLE_ADMIN_ROLE_IDS` también concede administración. Los cambios de roles se almacenan en una transacción Oracle. Un usuario sin roles no recibe módulos de migración.

La sesión de la aplicación dura hasta ocho horas y puede invalidarse por roles/estado Oracle, con caché de usuario de hasta 45 segundos. Las cookies son HttpOnly/SameSite Strict. `SESSION_COOKIE_SECURE=0` corresponde a HTTP local; usar 1 si se configura HTTPS. Un PAT de Tableau vencido ya no se interpreta como cierre de la sesión Oracle.

El editor de configuración está reservado a administradores y entrega secretos al navegador del administrador para poder editarlos. No debe utilizarse en equipos compartidos sin cerrar sesión. Las escrituras de `.env` son atómicas. No cambiar configuración mientras haya migraciones activas: la aplicación rechaza ese conflicto.

## Migrar contenido

1. Seleccionar contenido y carpetas destino. Esperar una inspección correcta.
2. Revisar conexiones, permisos existentes y dependencias. Las reglas existentes se conservarán; el selector de usuarios añade accesos directos nuevos, no elimina reglas anteriores ni promueve miembros de grupos automáticamente.
3. En libros, migrar primero las fuentes faltantes usando el módulo de fuentes, y seleccionar sus equivalentes en Producción. Los nombres ambiguos no se resuelven arbitrariamente. La migración de libros ya no publica fuentes adicionales de forma implícita.
4. Simular. Ahora se descarga y valida el paquete, se procesa su transformación, se comprueban los proyectos y se leen los permisos previos. La simulación no publica ni escribe un respaldo de producción.
5. Publicar después de revisar el resultado. La autorización de simulación dura diez minutos y está ligada a usuario, ruta, parámetros y configuración. Se consume una sola vez; si el resultado es incierto, verificar en Tableau antes de volver a simular/publicar.

El proceso comprueba de nuevo el contenido al publicar. Un cambio externo del paquete o de los permisos entre simulación y publicación sigue siendo posible: no hay transacción distribuida con Tableau ni bloqueo de cambios hechos por otras herramientas.

Antes de reemplazar contenido existente se descarga un respaldo a `data/backups/`, junto a descripción, reglas explícitas, proyecto y SHA-256 del contenido. Si falla la lectura previa o el respaldo, no se publica. Los respaldos no tienen borrado automático: establecer retención corporativa y controlar el espacio disponible. No son una copia completa de la configuración del servidor, credenciales externas, schedules ni políticas de proyecto.

Si Tableau ya publicó y falla la restauración de metadata/permisos, el resultado aparece con advertencias. No se realiza rollback automático. Una desconexión durante un POST puede dejar un resultado incierto; no se reintentan automáticamente las escrituras.

**Los “permisos por filtro” son metadata informativa de esta aplicación. No son seguridad por fila ni cambian las reglas de filtrado de Tableau.** Tampoco conceden acceso adicional al libro.

Las rutas de Excel/OneDrive no se inventan ni precargan con un destino supuesto. Un campo vacío conserva la conexión existente. Las rutas y OAuth deben comprobarse en la red real; cambiar una ruta no aprovisiona una credencial OAuth en Tableau.

## Otros módulos

- Copia de permisos: previsualización de reglas y grupos, aplicación con resultado parcial y reintento de recursos fallidos. Un fallo de escaneo se informa; no equivale a un inventario completo.
- Administración: lectura de usuarios Oracle y asignación/revocación de roles gestionados por la aplicación.
- Configuración: edición restringida de las variables soportadas y reinicio de conexiones/cachés.
- Actividad: filtrado, copia, descarga y limpieza de mensajes de la interfaz.
- Scheduler y Microsoft Graph: conservan endpoints de backend, pero no tienen un panel dedicado en la interfaz Vue entregada. Sus contratos están sujetos a aceptación con los servicios reales.
- `patch_display_settings`: la operación sobre un flujo utiliza el mismo camino protegido de simulación, respaldo y publicación que la migración. La corrección de un JSON directo no publica.

## Repetir pruebas

```sh
python -m compileall -q migrador scripts flow_app.py
python -m unittest discover -s tests -v
python scripts/preflight.py
```

Para modificar/reconstruir la interfaz, instalar Node.js con npm y ejecutar:

```sh
cd frontend
npm ci
npm run build
npm test
npx playwright install chromium
npm run test:e2e
```

Playwright inicia un servidor local de recursos en 127.0.0.1:55481 y simula APIs de la interfaz. Elegir el ejecutable Python con `TEST_PYTHON` si `python` no apunta al entorno instalado. Los tests de navegador no validan Oracle ni Tableau reales. El servidor de pruebas no incorpora bypass de autenticación al producto.

Para medir cobertura (herramienta solo de desarrollo):

```sh
python -m pip install coverage==7.16.2
python -m coverage run --source=migrador -m unittest discover -s tests -v
python -m coverage report
```

Consultar `docs/ACEPTACION_PRODUCCION.md`, `docs/CAMBIOS.md` y las evidencias adjuntas al paquete de entrega.
