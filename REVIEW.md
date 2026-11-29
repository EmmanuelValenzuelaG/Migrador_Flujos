# Revisión de la versión 6.0.0

## Estabilidad

| Área | Causa | Corrección y prueba |
| --- | --- | --- |
| Roles Oracle | `:by` es un bind reservado y puede producir ORA-01745. | `routes/admin.py` usa `:modified_by` y `:created_by`. `test_oracle_bind_names_are_valid` inspecciona las cadenas SQL del backend. |
| Sesión Tableau | Dos 401 concurrentes podían cerrar la sesión recién renovada. | `tableau.py` coordina la renovación por servidor y generación. Las lecturas pueden repetirse tras un 401. Los endpoints, las descargas directas y las consultas diferidas de TSC pasan por el cliente compartido. `test_simultaneous_401s_reauthenticate_once` fuerza ocho 401 simultáneos. |
| Estado y caché | Lecturas en varios pasos y resultados vencidos podían quedar inconsistentes. | `cache.py` protege operaciones y aplica TTL. La invalidación por reconexión cubre inventarios, análisis de flujos y cachés de permisos. `test_cache_entries_expire_and_reconnect_invalidates_them` comprueba ambos comportamientos. |
| TLS | La CA corporativa instalada en el sistema quedaba fuera de la confianza HTTP. | `tls.py` inyecta `truststore` y conserva la CA PEM explícita de Tableau. Se eliminó el bypass. `test_tls.py` comprueba con un handshake real en memoria que una CA desconocida se rechaza y que el PEM válido se acepta. |
| Fallos de hilos | OneDrive podía dejar el estado desactualizado o devolver detalles de MSAL. | `graph.py` registra y refleja los fallos del hilo, evita autorizaciones simultáneas y acota timeouts. Las lecturas en paralelo de permisos capturan fallos por recurso. `test_background_failure_reaches_operation_state` comprueba la propagación del fallo. |
| Pool Oracle | Un pool con una conexión muerta seguía devolviendo errores a solicitudes posteriores. | `auth.py` usa ping, adquisición con tiempo máximo, timeout de llamada y recreación coordinada ante desconexiones conocidas. Se evita repetir un commit cuyo resultado es incierto. La suite cubre renovación del pool, rollback y liberación. |
| Excepciones HTTP | Algunos errores se devolvían como texto técnico o quedaban ocultos. | La fábrica registra un handler general y aplica redacción a las respuestas JSON. `test_unhandled_error_returns_generic_json` comprueba la traza en la bitácora y el mensaje en español. Scheduler informa errores de lectura de tareas. |
| Instancia única | Dos procesos podían competir por el puerto y el PAT. | `instance.py` toma un bloqueo del sistema y publica PID y puerto. `test_instance_lock_reports_current_port` comprueba la exclusión y la reapertura. |
| Trazabilidad | Era difícil asociar mensajes de migración y vincularlos con la interfaz. | `logging_setup.py` usa un identificador por operación y redacción de PAT, clave Oracle, tokens Graph y `X-Tableau-Auth`. `test_formatter_redacts_keyring_and_token_headers` verifica la redacción. |
| Validaciones adicionales | Permisos parciales podían parecer completos, el análisis de flujos podía omitir un JSON inválido y Graph podía recibir una URL no permitida. | Se conservan fallos por recurso, se valida el flujo antes de publicar y se restringen las solicitudes Graph al host HTTPS esperado. Lo cubren las pruebas de permisos, paquetes y destinos Graph. |

## Estructura y escritorio

- Los Blueprints conservan las rutas de la SPA y los endpoints de Graph, Scheduler, administración y permisos. La fábrica Flask registra middleware y rutas sin abrir servicios ni consultar archivos de configuración.
- Las operaciones de Prep, fuentes, libros y permisos viven en módulos de dominio. La validación de simulación, la comprobación de permisos previos y el respaldo preceden a la publicación.
- `paths.py`, `config.py` y `runtime.py` preparan los datos del usuario y la migración de 5.1.1. `test_desktop_v6.py` verifica rutas Windows/macOS simuladas, importación, almacén en memoria, configuración administrativa, límites del puente nativo y cierre ordenado.
- PyInstaller incluye plantillas y recursos Vue. Se valida la sintaxis del archivo `.spec` en la suite. Los scripts de Windows y macOS producen artefactos separados.
- El smoke test ejerce las rutas de inicio de sesión, listado, inspección y simulación con un catálogo y paquetes de prueba. Cualquier llamada a publicación en el servidor simulado falla.

## Limpieza

Se retiraron las copias de interfaz, los instaladores de parches y sus pruebas, las notas temporales, los checksums, las capturas y las evidencias históricas de entrega. Se eliminó el manifiesto Vue duplicado y se regeneró la distribución. Las pruebas de preferencias pasan a `tests/`. Los lanzadores anteriores, la ruta de marcadores `/legacy` y el bypass TLS se reemplazaron por el punto de entrada de escritorio y desarrollo. Los pasos operativos vigentes están en el README.

## Riesgos y validación pendiente

- Queda la aceptación con Oracle, Tableau y Graph corporativos, incluidos el certificado del sistema y las políticas de roles y proyectos. Queda probar la ventana real, WebView2, el Llavero y el Administrador de credenciales en equipos de destino.
- Falta generar, firmar y ejecutar el `.app` y el `.exe` en sus respectivas plataformas. La verificación local simula pywebview y comprueba el `.spec` como Python.
- Los respaldos y la restauración de permisos no son transacciones distribuidas. Otro cliente puede modificar el contenido entre simulación y publicación. Si falla una escritura después de enviarla, la aceptación debe comprobar el estado en el servicio.
- La caché antigua de tokens Graph en texto plano se omite en la importación. OneDrive solicita autorización nueva al actualizar desde 5.1.1.
