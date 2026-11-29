# Cambios 5.1.1 respecto del ZIP recibido

- Se elimina el entorno Windows `.venv` del artefacto portable y se agregan dependencias reproducibles: `requirements.lock` y `frontend/package-lock.json`.
- Actualización de TSC a 0.40, Requests a 2.34.2, urllib3 a 2.8.0 y python-dotenv a 1.2.4. Se incorpora MSAL 1.39.0, que faltaba para Graph. Vite se resuelve a 6.4.3. El contrato básico y los dobles de TSC se probaron; falta compatibilidad de integración con Tableau corporativo.
- TLS habilitado y CA PEM configurable; solicitudes directas reutilizan la configuración. Se quita la supresión global de advertencias TLS.
- Reintentos HTTP solo para lecturas GET/HEAD/OPTIONS. No se repite automáticamente una publicación tras un error de respuesta.
- Validación del cuerpo JSON, tipos básicos y origen web de las escrituras. Respuestas API sensibles sin caché.
- Simulación real de paquete/carpeta/metadata; token firmado por usuario, endpoint, parámetros y configuración, válido diez minutos y de un uso persistido en SQLite.
- Guardas de concurrencia contra publicaciones duplicadas y contra cambios de configuración durante una migración.
- Snapshot estrictamente por proyecto; un fallo al leer permisos impide sobrescribir. Respaldo del contenido previo y metadata con SHA-256 antes de reemplazar.
- Comprobación de longitud de descargas, nombres de archivo de Windows saneados y eliminación de descargas parciales. Paquetes de fuente/libro validan XML y rechazan entidades. Los `.tflx` transformados deben incluir un flow JSON válido.
- Transformación de hosts limitada a documentos de definición; los archivos de datos empaquetados se conservan. Dependencias ambiguas/faltantes bloquean publicación; un libro no migra fuentes implícitamente.
- Reglas anteriores conservadas; los miembros de grupos no se convierten en grants directos precargados. La metadata de filtros no concede acceso al libro.
- Escaneos fallidos y fallos de verificación posteriores a publicar generan advertencias visibles. Corrección del doble conteo de errores de permisos.
- Roles admin adicionales reconocidos; recarga de configuración actualiza roles inversos, Graph, pools y cachés. `.env` se escribe atómicamente y sin interpolación accidental.
- Inicio obligatorio por Waitress, puerto configurable, escucha en loopback y sin fallback silencioso a Flask dev.
- Login sin dependencias de CDN ni formulario de cambio de contraseña inexistente; recupera errores de red sin dejar bloqueado el botón.
- Cancelación/timeout HTTP corregidos. Un 401 de Tableau no redirige al login de Oracle.
- Interfaz bloquea publicación durante inspección fallida, descarta respuestas antiguas, invalida simulación tras editar parámetros y distingue advertencias.
- Correcciones en copia de grupos sin reglas nuevas, reintentos con contexto conservado, consultas de administración y usuarios sin módulos.
- Corrección de parámetros de schedules semanales y ajuste de espacio de la consola para no tapar acciones.
- Secretos ocultos también en el formato de logs generales, llave nueva por instalación y ausencia de credenciales/logs en la distribución.

Se conserva el código de funciones históricas no expuestas por la SPA. No se implementó un panel nuevo para Scheduler/Graph ni seguridad por filas. No hay garantía de ausencia total de defectos: consultar el informe de cobertura y el plan de aceptación.

## Referencias técnicas consultadas

- [Tableau: autenticación y certificados](https://tableau.github.io/server-client-python/docs/sign-in-out) — CA corporativa y verificación TLS.
- [urllib3: Retry](https://urllib3.readthedocs.io/en/stable/reference/urllib3.util.html) — control por método de los reintentos.

Las evidencias de npm/pip-audit son fotografías de las bases consultadas durante la revisión; cero hallazgos conocidos no equivale a una garantía de seguridad futura.
