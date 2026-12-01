# Cambios principales

## 6.1.5 (estable)

- Usuario local de configuración `adm`: entra sin Oracle (sirve justo cuando la cuenta de servicio de Oracle aún no funciona) y solo puede ver y guardar la Configuración (Oracle, PAT de Tableau, servidores, roles). No accede a migraciones, permisos ni administración de usuarios. La clave se guarda como hash, nunca en texto plano; las claves que se ingresan van al almacén seguro del sistema.
- El aviso «Oracle rechazó el usuario o la clave del servicio» indica que se puede corregir ingresando con `adm`.

## 6.1.4

- Corrige «Failed to resolve Python.Runtime.Loader.Initialize» en Windows (la app no abría): .NET se negaba a cargar los componentes de la ventana. El instalador incluye `python.exe.config` y `pythonw.exe.config` con `loadFromRemoteSources`, `Instalar.cmd` desbloquea los archivos y la app quita la marca «descargado de internet» de esos componentes al iniciar.
- Si aun así el equipo no permite la ventana propia, la app se abre en el navegador en vez de fallar, avisa al usuario y se cierra sola 20 minutos después de cerrar la pestaña. Volver a abrir el acceso directo reabre la pestaña.

## 6.1.3

- Reabrir la app ya no choca con una ejecución anterior: si la anterior aún se está cerrando, espera hasta 15 segundos; si quedó colgada sin ventana ni respuesta, la cierra sola y abre normalmente. Si la otra ventana sí está abierta, avisa «ya está abierto» sin mostrar puertos.
- Al cerrar la ventana, el cierre de sesiones (Tableau, Oracle, Microsoft) tiene un límite de 10 segundos y el proceso siempre termina, aunque la red o la VPN no respondan.
- `FLOW_PORT` inválido o fuera de rango ya no impide abrir la app: se usa un puerto libre y se anota en la bitácora.
- Los errores de arranque dicen la causa real o dónde está la bitácora, en vez del genérico «Revisa el puerto».

## 6.1.2

- Puerto ocupado: si el puerto configurado (`FLOW_PORT`, por ejemplo el 55480 que trae la 5.1.1) o el de `--port` está en uso, la app prueba los 9 siguientes y, si tampoco están libres, usa uno libre que asigna el sistema. Lo anota en la bitácora.
- En Windows el puerto se reserva en modo exclusivo: antes Waitress podía compartir un puerto ya ocupado por otro programa en vez de avisar.

## 6.1.1

- Corrige el instalador de Windows: no incluía `static/vue/.vite/manifest.json` y, después de iniciar sesión, la app mostraba «La interfaz no está compilada. Ejecuta npm run build». El armado ahora verifica que la interfaz esté completa antes de generar el instalador.
- Todos los instaladores traen la configuración de empresa sin claves (`packaging/empresa.env`): servidores de Tableau, conexión y usuario de Oracle y roles. Solo completan valores vacíos; nunca reemplazan lo que se cambió en el equipo.
- Instalador especial con claves (`--con-claves`): lo arma el usuario con las claves del almacén seguro de su equipo, nunca se publica, y en el primer arranque la app mueve las claves al Administrador de credenciales y borra el archivo.

## 6.1.0

- Paquetes grandes: los extractos (.hyper) se copian por bloques de 1 MB, sin cargarlos completos en memoria y sin volver a comprimirlos. La lectura sigue validando el CRC.
- La revisión de dependencias de un libro descarga sólo el XML (`includeExtract=false`); antes Tableau enviaba el extracto completo.
- PAT rechazado: mensaje claro que indica qué servidor (Origen o Destino) y qué hacer. El mismo PAT no se reintenta durante 30 segundos.
- Después de publicar una fuente o un libro se revisan sus conexiones en Producción y se avisa si alguna quedó sin contraseña incrustada o apuntando al servidor de origen.
- Si falla la publicación de una fuente, se devuelve un error claro junto con la ruta del respaldo (igual que en los libros).
- Al reescribir el XML de un libro se conserva el prefijo `user:` de Tableau.
- Se quitaron los permisos por filtro (metadata informativa sin efecto en Tableau).
- Importar la 5.1.1 funciona aunque la app ya se haya abierto antes sin configuración: la casilla del instalador y `--importar` completan lo que falta sin reemplazar nada, y la pantalla de ingreso ofrece «Importar configuración de la versión 5.1.1» cuando falta Oracle.
- Textos revisados en todas las pantallas: pasos numerados en orden, sin códigos técnicos en los mensajes, «Publicar en Producción», configuración con nombres claros y mensajes de error que dicen qué hacer.

## 6.0.0

- Aplicación de escritorio para Windows 11 y macOS, con modo navegador para desarrollo.
- Sesiones Tableau coordinadas por generación, recuperación del pool Oracle, confianza TLS del sistema y errores de fondo visibles.
- Configuración y archivos por cuenta del sistema, credenciales en el almacén seguro e importación de datos de 5.1.1.
- Blueprints por dominio y verificación local de migraciones simuladas.

## 5.1.1

- Interfaz Vue, login Oracle, roles, copia de permisos y migraciones de Tableau con simulación obligatoria y respaldo previo.
- Actualización de TSC a 0.40 con soporte de CA PEM y detección de dependencias de libros y flujos.
- Preferencia de tema persistente por usuario.

Las instrucciones operativas están en el [README](../README.md). Las correcciones y verificaciones de 6.0.0 se detallan en [REVIEW.md](../REVIEW.md).
