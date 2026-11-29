# Revisión y validación — Migrador de Flujos 5.1.1

**Resultado:** se entrega un candidato corregido, compilado y probado localmente. No se certifica todavía como producción aceptada ni como aplicación libre de fallas. La aceptación final depende de Oracle, Tableau, OAuth, los datos reales y el sistema del equipo corporativo, a los que este equipo personal no tiene acceso.

Revisión realizada el **19 de octubre de 2026**. Entrada: `Migrador_Flujos_Vue_v5.1.0 1.zip`. El ZIP original se conserva sin modificación. El contenido de sus documentos se consideró material del proyecto, no una autorización para publicar, usar credenciales o modificar servicios.

## Entrega

- `Migrador_Flujos_v5.1.1_RC1.zip`: distribución portable del candidato.
- `Migrador_Flujos_v5.1.1/`: el mismo proyecto descomprimido, editable y con el build de Vue.
- `EVIDENCIAS/`: salidas de pruebas, auditorías, cobertura, comprobación HTTP y capturas con servicios simulados.
- El proyecto incluye `.env.example`, versiones fijadas, arranque para Windows/macOS, verificador local, pruebas, cambios y guía de aceptación/recuperación.

No incluye `.env`, credenciales, llave de sesión del ZIP, logs de la empresa, auditorías originales ni el entorno virtual de Windows recibido. Los secretos no se han usado para intentar acceder a servicios. La distribución requiere la configuración autorizada del equipo donde se instalará.

## Verificación ejecutada

| Verificación | Resultado | Alcance |
|---|---:|---|
| Tests Python | **65/65 aprobados** | Contratos Flask, autorización, transformaciones y dobles de Oracle/Tableau |
| Tests cliente HTTP JavaScript | **6/6 aprobados** | Dedupe, 401, cancelación, timeout y error HTTP |
| Tests de navegador Chromium | **8/8 aprobados** | UI con APIs simuladas; escritorio y móvil |
| Requests HTTP sobre Waitress real | **8/8 correctos** | Arranque, login, recursos estáticos, errores y protección anónima |
| Instalación limpia desde `requirements.lock` | **Correcta** | Entorno nuevo, separado del de desarrollo |
| Repetición de Python desde la copia de entrega | **65/65 aprobados** | Verifica que el paquete no depende de archivos del directorio de trabajo |
| `pip check` | **Sin conflictos** | Runtime productivo limpio |
| `pip-audit -r requirements.lock` | **0 vulnerabilidades conocidas reportadas** | Estado de la base consultada durante la revisión |
| `npm audit` | **0 vulnerabilidades reportadas** | Árbol instalado del frontend, incluido desarrollo |
| Build Vue/Vite | **Correcto** | Artefactos productivos y manifest incluidos |
| Compilación Python | **Correcta** | Backend, arranque y scripts |
| Preflight de distribución | **Correcto** | Versiones, OpenSSL y recursos locales; no abre red |
| Cobertura de líneas Python | **38%** | 3618 sentencias; 2232 no ejecutadas por la suite local |

Entorno observado: macOS arm64, Python **3.14.6**, OpenSSL y Chromium instalado por Playwright. El build usa Vite **6.4.3** y TSC **0.40**. El proyecto se distribuye con dependencias fijadas. Windows, otras versiones Python y navegadores adicionales **no se probaron**.

Las 79 pruebas automatizadas y las 8 comprobaciones HTTP cubren escenarios definidos; no son una prueba de ausencia de defectos. La cobertura global del 38% hace explícito que buena parte de los caminos históricos y de integración sigue sin recorrer automáticamente. Los módulos nuevos de protección y respaldo tienen respectivamente 97% y 96% de cobertura local; no equivalen a cobertura funcional completa del producto.

## Problemas relevantes corregidos

**Publicación y recuperación.** Antes, la simulación de flujos devolvía un resumen sin descargar ni transformar el paquete. Ahora procesa el contenido y comprueba destino/permisos. La publicación exige una simulación de los mismos parámetros, válida diez minutos, ligada a usuario/configuración y de un solo uso. Los tokens consumidos se registran en SQLite. Antes de reemplazar contenido se conserva el paquete previo y su metadata con SHA-256; si ese respaldo o la lectura de permisos falla, se bloquea la publicación. La corrección de displaySettings sobre un flujo se canaliza por el mismo camino protegido.

**Permisos.** El snapshot podía terminar seleccionando un contenido homónimo de otra carpeta, o continuar después de no poder leer las reglas. Se exige coincidencia del proyecto y se propaga el fallo. Los miembros de grupos que se mostraban en la interfaz ya no se convierten automáticamente en permisos directos. Los usuarios asociados a filtros tampoco reciben acceso adicional por esa metadata. Se informa un escaneo incompleto y se corrigieron la copia de solo grupos, el contexto de reintento y el doble conteo de errores.

**Dependencias y paquetes.** Los libros bloquean fuentes faltantes o ambiguas y no publican fuentes adicionales de forma implícita. Las transformaciones de hosts no alteran los archivos de datos embebidos. Se valida estructura ZIP/XML/JSON relevante, longitud de descargas y nombres de archivo. Se usa parser protegido contra entidades XML en lecturas XML del backend.

**Conexiones y seguridad.** Se habilita validación TLS y CA corporativa configurable. Se eliminan reintentos automáticos de operaciones de escritura. Se actualizan dependencias con hallazgos conocidos y se incorpora MSAL, que faltaba para Graph. Las solicitudes de escritura comprueban JSON, tipos básicos y origen web. Las respuestas API no se cachean y se sanea el formato de logs para secretos configurados.

**Configuración y roles.** Se reconocen roles adicionales de administrador y se recargan roles inversos, Graph, pools y cachés. `.env` se escribe de forma atómica y sin interpolación de valores. Los cambios de configuración entran en conflicto con migraciones activas. Se genera una llave de sesión propia por instalación.

**Interfaz y operación.** El login funciona con recursos locales y recupera errores de red. Un PAT vencido no cierra por error la sesión Oracle. Se bloquea migrar si falla la inspección, se descartan respuestas antiguas y se invalida una simulación al editar parámetros. Se muestran publicaciones con advertencias. Se corrigió el solapamiento de la consola con los botones de publicación. El arranque usa Waitress de forma obligatoria y permanece en loopback.

Los detalles por cambio están en `docs/CAMBIOS.md`. Se incluye un diff de las fuentes para facilitar revisión; los archivos compilados se verifican mediante sus hashes.

## Qué falta comprobar en la empresa

1. Credenciales, esquema Oracle, bcrypt corporativo y privilegios SQL. Las transacciones y respuestas se probaron con dobles, no contra su base.
2. Conexión a ambos Tableau, certificados internos, sitios, API y políticas de permisos. Los mocks no certifican compatibilidad de servidor ni de todos los paquetes corporativos.
3. Ejecución real de los flujos, consultas de las fuentes, datos de los libros, credenciales embebidas, OAuth, Excel/SharePoint y rutas corporativas. Publicar con éxito no garantiza que el contenido se ejecute correctamente.
4. Acceso efectivo con usuarios finales: grupos, Deny, herencia y permisos bloqueados del proyecto deben validarse en Tableau. La UI muestra reglas y usuarios detectados, no una certificación completa del acceso efectivo.
5. Scheduler y Graph con servicios reales. Conservan endpoints, pero no tienen un panel dedicado en esta SPA. La metadata de filtros no implementa seguridad por filas.
6. Instalación y pruebas en Windows, si ese es el sistema productivo, con sus ACL, certificados y runtime Python.
7. Respaldo/restauración real, espacio y retención. No se realiza rollback automático ni se captura toda la configuración externa del servidor.

La aplicación usa estado compartido en memoria: ejecutar **una sola instancia**. El respaldo, la publicación, la restauración de permisos y la nota no constituyen una transacción distribuida. Si el servidor publica y luego falla una etapa posterior, se informa una advertencia y debe revisarse el contenido. Si se agota la espera durante una publicación, comprobar su estado en Tableau antes de repetir.

## Puesta en marcha

El `README.md` de la entrega tiene los comandos exactos para Windows y macOS. Instalar en una carpeta nueva, crear su entorno, instalar `requirements.lock`, configurar `.env` y ejecutar `scripts/preflight.py --config`. Luego iniciar con `iniciar.bat`, `iniciar.command` o `python flow_app.py` usando el Python del entorno.

El frontend ya está compilado; **no es necesario instalar Node.js para ejecutar**. La URL predeterminada es `http://127.0.0.1:55480`.

`docs/ACEPTACION_PRODUCCION.md` contiene el recorrido de aceptación con contenido de prueba, criterios de revisión y recuperación. Ese recorrido es la condición pendiente para aprobar el candidato en producción. El verificador local detecta la ausencia de configuración y se detiene; no inventa una conexión o un login para simular que el sistema corporativo está funcionando.
