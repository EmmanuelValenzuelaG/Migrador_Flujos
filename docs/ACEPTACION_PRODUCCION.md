# Aceptación requerida en el equipo corporativo

No ejecutada desde el equipo personal. Este documento es una guía operativa, no evidencia de aprobación.

## Antes de abrir producción

- Instalar en una carpeta nueva conservando la versión anterior. No sobreescribir su entorno Python ni su `.env`.
- Configurar el `.env` autorizado y la CA corporativa. Revisar PAT y credenciales del ZIP original según la política interna; no reutilizar su `secret.key`.
- Ejecutar `scripts/preflight.py --config`. Debe terminar con código 0, `ok: true` y `network_attempted: false`. Esta herramienta comprueba configuración local; no verifica conectividad ni permisos reales.
- Registrar versiones de sistema operativo, Python, Oracle y ambos Tableau. La aceptación de esta entrega se ejecutó con Python 3.14.6 en macOS arm64; Windows no está certificado por esas pruebas.
- Confirmar que la cuenta Oracle tiene solo los permisos necesarios sobre `WEB_NODE.USERS` y `WEB_NODE.USER_ROLES`, y que las columnas/estados corresponden al esquema esperado. Revisar bcrypt con una cuenta de prueba corporativa.
- Confirmar proyectos, sitios, capacidades de PAT, API mínima 3.25 y disponibilidad de Prep Conductor/schedules si se usan. Revisar políticas de permisos bloqueados/heredados de cada proyecto.

## Recorrido de aceptación

Trabajar primero con contenido de prueba aprobado en proyectos aislados. Registrar evidencia de cada paso (fecha, usuario, contenido, proyecto, resultado y log).

1. Login correcto/incorrecto/inactivo; usuario sin roles; cada rol 225/226/227; administrador y administrador extra. Verificar que una revocación se refleja en un máximo de 45 segundos y que una sesión cerrada pierde acceso.
2. Catálogos de flujos/fuentes/libros y proyectos, incluidos proyectos anidados, nombres repetidos y caracteres acentuados. Un origen con flujos de igual nombre requiere nombres únicos; la migración por nombre bloquea la ambigüedad.
3. Simular un flujo representativo; comprobar que no cambió contenido en Producción. Cambiar una nota/carpeta y confirmar que se exige simular de nuevo. Esperar diez minutos y comprobar expiración de la simulación.
4. Publicar un contenido nuevo de prueba y luego reemplazarlo. Verificar físicamente el respaldo, la suma SHA-256, descripción previa, nota nueva, propietario, reglas Allow/Deny y herencia del proyecto. Verificar miembros de grupos con un usuario sin privilegios administrativos.
5. Ejecutar el flujo en Tableau y validar salidas, conteos, hojas Excel, OAuth y conexiones a bases. Una publicación aceptada por REST no garantiza una ejecución correcta del flujo.
6. Migrar una fuente y un libro dependiente. Validar todos los `contentUrl`, conexiones, filtros y datos con un usuario final. Confirmar que una fuente faltante bloquea el libro; migrarla explícitamente y repetir.
7. Revisar seguridad de datos real en Tableau. La metadata de filtros de esta herramienta no implementa restricciones de filas.
8. Copiar permisos/grupos entre cuentas de prueba. Verificar reglas existentes, exclusión del origen como destino, acceso efectivo, resultado parcial e informe de recursos que no pudieron escanearse. Reintentar solo fallidos.
9. Cambiar roles desde Administración y verificar transacción/auditoría de Oracle. Probar actualización de configuración con claves que contengan espacios, comillas y `#`; reiniciar el proceso y confirmar persistencia. No usar cuentas personales para estas pruebas.
10. Probar CA corporativa, PAT vencido, DNS/VPN caído, timeout de descarga y permiso denegado. Verificar mensaje, ausencia de publicación si falló la prevalidación/respaldo y ausencia de secretos en bitácoras. Si hubo timeout durante publicación, comprobar el estado real antes de repetir.
11. Si se usan, verificar los endpoints de schedules y Graph con cuentas/proyectos de prueba y autorización corporativa. No cuentan con pruebas de integración reales en esta entrega.
12. Confirmar una única instancia Waitress, permisos del directorio `data/`, espacio libre, retención de respaldos y estrategia de respaldo del equipo servidor.

## Recuperación

No hay rollback automático: Tableau no ofrece aquí una transacción que englobe publicación, descripción y permisos.

- Ante un resultado incierto, primero localizar el `published_id`/nombre/proyecto en Tableau y revisar la bitácora. No repetir a ciegas.
- Identificar en `data/backups/<fecha>-<id>/metadata.json` el contenido anterior, proyecto, reglas y SHA-256. Confirmar la suma del archivo antes de usarlo.
- Un operador autorizado debe volver a publicar el paquete anterior en el proyecto correcto y restaurar su descripción y reglas explícitas usando los identificadores de metadata. Comprobar las políticas heredadas/bloqueadas del proyecto y las credenciales de conexiones por separado.
- Ejecutar y validar el contenido restaurado con una cuenta final. Conservar ambas versiones y la evidencia del incidente.
- Para revertir la aplicación, detener Waitress e iniciar la instalación anterior conservada. No mezclar `static/vue` ni dependencias de versiones distintas.

Aprobar el paso a producción solo después de estas comprobaciones. La aprobación y las evidencias deben producirse en el entorno de red al que este equipo no tuvo acceso.
